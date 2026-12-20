"""Receive a file, extract it, check it, and decide whether a person must look.

The cheap local rules go first. A model is asked only about the invoices the
rules could not settle, so most documents never leave the machine, and its
answer goes through the same checks as everything else.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from .document import Document, load
from .models import Invoice
from .rules import RuleExtractor
from .store import Store
from .validate import Issue, validate


@dataclass
class Extraction:
    invoice: Invoice
    issues: list[Issue] = field(default_factory=list)  # doubts only the extractor can know about


class Extractor(Protocol):
    name: str

    def extract(self, doc: Document) -> Extraction: ...


class ExtractorUnavailable(Exception):
    """The model could not be reached. The invoice goes to a person instead."""


class NotFound(Exception):
    pass


class BadCorrection(ValueError):
    pass


class StillInvalid(Exception):
    def __init__(self, issues: list[Issue]) -> None:
        super().__init__("the invoice still has open issues")
        self.issues = issues


class InvoiceService:
    def __init__(self, store: Store, *, rules: Extractor | None = None, model: Extractor | None = None) -> None:
        self.store = store
        self.rules = rules or RuleExtractor()
        self.model = model
        self._lock = threading.Lock()  # keeps the duplicate check and the insert together

    def read(self, doc: Document) -> tuple[Extraction, list[Issue], str]:
        """Extract and check, without storing anything."""
        if doc.has_text:
            result = self.rules.extract(doc)
            issues = result.issues + validate(result.invoice)
            name = self.rules.name
        else:
            result, name = Extraction(Invoice()), "none"
            issues = [Issue(code="no_text", field="document",
                            message="this is a scan or photo with no text in it")]
        if issues and self.model is not None:
            try:
                second = self.model.extract(doc)
            except ExtractorUnavailable as exc:
                issues.append(Issue(code="model_unavailable", field="document", message=str(exc)))
            else:
                return second, second.issues + validate(second.invoice), self.model.name
        return result, issues, name

    def receive(self, data: bytes, filename: str) -> tuple[dict[str, Any], bool]:
        """Returns the stored invoice, and whether it is new."""
        doc = load(data)
        if existing := self.store.by_hash(doc.sha256):
            return existing, False
        result, issues, name = self.read(doc)
        with self._lock:
            if existing := self.store.by_hash(doc.sha256):
                return existing, False
            issues = issues + self._duplicate(result.invoice)
            invoice_id = self.store.add(doc, filename[:200], result.invoice, issues, extractor=name,
                                        status="needs_review" if issues else "approved")
        return self.get(invoice_id), True

    def _duplicate(self, invoice: Invoice, *, exclude: int | None = None) -> list[Issue]:
        twin = self.store.twin(invoice, exclude=exclude)
        if twin is None:
            return []
        return [Issue(code="duplicate", field="invoice_number",
                      message=f"invoice #{twin} has the same vendor and number")]

    def get(self, invoice_id: int) -> dict[str, Any]:
        row = self.store.get(invoice_id)
        if row is None:
            raise NotFound
        return row

    def correct(self, invoice_id: int, version: int, changes: dict[str, Any]) -> dict[str, Any]:
        """Apply a person's corrections and run every check again."""
        row = self.get(invoice_id)
        before = row["data"].model_dump(mode="json")
        unknown = set(changes) - set(before)
        if unknown:
            raise BadCorrection(f"unknown field: {sorted(unknown)[0]}")
        try:
            invoice = Invoice.model_validate({**before, **changes})
        except ValidationError as exc:
            where = ".".join(str(part) for part in exc.errors()[0]["loc"])
            raise BadCorrection(f"{where}: {exc.errors()[0]['msg']}") from exc
        after = invoice.model_dump(mode="json")
        diff = {key: {"before": before[key], "after": after[key]} for key in changes if before[key] != after[key]}
        issues = validate(invoice) + self._duplicate(invoice, exclude=invoice_id)
        # Still in review: fixing the numbers is not the same as approving the invoice.
        self.store.update(invoice_id, version, action="corrected", detail=diff, status="needs_review",
                          invoice=invoice, issues=issues)
        return self.get(invoice_id)

    def approve(self, invoice_id: int, version: int, *, reason: str = "") -> dict[str, Any]:
        """Approving despite open issues needs a reason, which is kept."""
        row = self.get(invoice_id)
        # Doubts about how the text was read are settled by a person reading it;
        # only what the checks still find wrong with the data needs explaining.
        issues = validate(row["data"]) + self._duplicate(row["data"], exclude=invoice_id)
        if issues and not reason.strip():
            raise StillInvalid(issues)
        self.store.update(invoice_id, version, action="approved", status="approved", invoice=row["data"],
                          issues=issues, detail={"reason": reason.strip(), "open_issues": [i.code for i in issues]})
        return self.get(invoice_id)

    def reject(self, invoice_id: int, version: int, *, reason: str = "") -> dict[str, Any]:
        row = self.get(invoice_id)
        self.store.update(invoice_id, version, action="rejected", status="rejected", invoice=row["data"],
                          issues=row["issues"], detail={"reason": reason.strip()})
        return self.get(invoice_id)
