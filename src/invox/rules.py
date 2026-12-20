"""Read invoices with a text layer, using labels and columns. No model, no network.

Text arrives with its columns kept apart by runs of spaces, so a line is a list
of cells with positions. A value is the rest of its label's cell, the next cell,
or the cell underneath.

What cannot be placed is reported, not dropped: an unclaimed date, tax id or
amount becomes a doubt, because a field that was silently missed looks exactly
like a field the invoice does not have.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from .document import Document
from .models import Invoice, LineItem
from .validate import Issue
from .values import decimal_comma_used, parse_amount, parse_date

_N = r"(?:n\.?\s?[º°o]\.?:?|num(?:ber|ero)?\.?|número|no\.|#)"
LABELS = {
    "invoice_number": rf"(?:invoice\s*{_N}|factura\s*{_N}|{_N}\s*(?:de\s+)?factura)",
    "due_date": r"(?:due(?:\s+date)?|payment\s+due|vencimiento|fecha\s+de\s+vencimiento)",
    "invoice_date": r"(?:(?:invoice\s+)?date|date\s+of\s+issue|issue\s+date|fecha(?:\s+de\s+(?:la\s+)?(?:factura|emisi[oó]n))?)",
    "vendor_tax_id": r"(?:tax\s+id|vat\s+(?:no\.?|number|id)|cif|nif|ruc|cuit|rfc)",
    "customer_name": r"(?:bill(?:ed)?\s+to|customer|client|sold\s+to|cliente|facturar\s+a)",
}
_LABEL = {name: re.compile(rf"{pattern}(?![\w])\s*:?\s*", re.I) if not pattern.endswith("#)")
          else re.compile(rf"{pattern}\s*:?\s*", re.I) for name, pattern in LABELS.items()}
_LABEL["invoice_number"] = re.compile(LABELS["invoice_number"] + r"\s*:?\s*", re.I)

COLUMNS = {
    "description": r"descri(?:ption|pci[oó]n)|item|concepto|details|product[o]?|service",
    "quantity": r"qty\.?|quantity|units|cant(?:idad|\.)?|uds\.?|unidades|hours",
    "unit_price": r"(?:unit\s+)?price|rate|unit\s+cost|precio(?:\s+(?:unitario|unit\.))?",
    "amount": r"amount|line\s+total|importe|total",
}
_COLUMN = {name: re.compile(pattern, re.I) for name, pattern in COLUMNS.items()}

TOTALS = {
    "subtotal": r"sub-?\s?total|base\s+imponible|net\s+(?:amount|total)|total\s+net",
    "discount": r"discount|descuento|dto\.?",
    "tax": r"(?:sales\s+)?tax|vat|iva|igv|impuestos?",
    "total": r"(?:grand\s+)?total(?:\s+(?:a\s+pagar|due))?|amount\s+due|balance\s+due|importe\s+total",
}
_PERCENT = r"(?:\s*@?\s*\(?\s*\d+(?:[.,]\d+)?\s*%\s*\)?)?"
_TOTAL = {name: re.compile(rf"(?:{pattern}){_PERCENT}(?:\s*\([A-Z]{{3}}\))?\s*:?", re.I)
          for name, pattern in TOTALS.items()}

_TITLE = re.compile(r"(?:tax\s+)?invoice|factura", re.I)
_DATE_LIKE = re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{2,4}|[A-Za-z]{3,10}\.? \d{1,2},? \d{4}|\d{1,2} [A-Za-z]{3,10}\.? \d{4}")
_TAX_ID_LIKE = re.compile(r"\b[A-Z]{2}[A-Z0-9-]*\d{6,}\b")


@dataclass(frozen=True)
class Cell:
    start: int
    text: str


def cells(line: str) -> list[Cell]:
    return [Cell(m.start(), m.group()) for m in re.finditer(r"\S+(?: \S+)*", line)]


def _currency(text: str) -> str | None:
    codes = set(re.findall(r"\b(EUR|USD|GBP|MXN|ARS|PEN|COP|CLP)\b", text))
    if not codes:  # "$" alone is read as US dollars; several countries share the sign
        codes = {code for sign, code in (("€", "EUR"), ("£", "GBP"), ("$", "USD")) if sign in text}
    return codes.pop() if len(codes) == 1 else None


class RuleExtractor:
    name = "rules"

    def extract(self, doc: Document):
        from .service import Extraction

        rows = [row for line in doc.text.splitlines() if (row := cells(line))]
        comma = decimal_comma_used(doc.text)
        issues: list[Issue] = []
        table = next((i for i, row in enumerate(rows) if self._heading(row)), len(rows))
        header, body = rows[:table], rows[table:]

        found: dict[str, object] = {}
        claimed: set[str] = set()
        for field in LABELS:
            value = self._labelled(header, field)
            if value:
                found[field] = value
                claimed.add(value)
        for field in ("invoice_date", "due_date"):
            if raw := found.pop(field, None):
                parsed = parse_date(raw, day_first=True if comma else None)
                if parsed is None:
                    issues.append(Issue(code="ambiguous_date", field=field, message=f"could not read the date {raw!r}"))
                else:
                    found[field] = parsed
        if header:
            first = header[0][0].text
            if not _TITLE.fullmatch(first) and not self._label_of(first):
                found["vendor_name"] = first

        everything = "\n".join(cell.text for row in header for cell in row)
        for pattern, what, field in ((_DATE_LIKE, "date", "due_date"), (_TAX_ID_LIKE, "tax id", "vendor_tax_id")):
            for value in pattern.findall(everything):
                if not any(value in used for used in claimed):
                    issues.append(Issue(code="unplaced", field=field, message=f"the {what} {value} has no known label"))

        lines, rest = self._table(body, comma)
        found.update(self._totals(rest, comma, issues))
        return Extraction(Invoice(currency=_currency(doc.text), lines=lines, **found), issues)

    # -- header -----------------------------------------------------------

    @staticmethod
    def _label_of(text: str) -> str | None:
        return next((name for name, pattern in _LABEL.items() if pattern.match(text)), None)

    def _labelled(self, header: list[list[Cell]], field: str) -> str | None:
        for index, row in enumerate(header):
            for position, cell in enumerate(row):
                match = _LABEL[field].match(cell.text)
                if not match or self._label_of(cell.text) != field:
                    continue
                if inline := cell.text[match.end():].strip():
                    return inline
                if position + 1 < len(row) and not self._label_of(row[position + 1].text):
                    return row[position + 1].text
                if index + 1 < len(header):
                    below = min(header[index + 1], key=lambda c: abs(c.start - cell.start))
                    if abs(below.start - cell.start) <= 8 and not self._label_of(below.text):
                        return below.text
        return None

    # -- line items ---------------------------------------------------------

    @staticmethod
    def _heading(row: list[Cell]) -> list[str] | None:
        names = [next((n for n, p in _COLUMN.items() if p.fullmatch(cell.text)), None) for cell in row]
        known = [name for name in names if name]
        return names if len(known) >= 3 and len(set(known)) == len(known) and "amount" in known else None

    def _table(self, body: list[list[Cell]], comma: bool | None) -> tuple[list[LineItem], list[list[Cell]]]:
        if not body:
            return [], []
        columns = self._heading(body[0])
        lines: list[LineItem] = []
        for index, row in enumerate(body[1:], start=1):
            if self._heading(row):  # the heading repeats on every page
                continue
            if self._is_totals(row) or len(row) == 1:
                return lines, body[index:]
            if len(row) != len(columns):
                lines.append(LineItem(description=row[0].text))  # incomplete: validation will flag it
                continue
            values = {name: cell.text for name, cell in zip(columns, row) if name}
            lines.append(LineItem(
                description=values.get("description", ""),
                **{key: parse_amount(values[key], comma) for key in ("quantity", "unit_price", "amount") if key in values},
            ))
        return lines, []

    # -- totals -------------------------------------------------------------

    @staticmethod
    def _is_totals(row: list[Cell]) -> bool:
        return len(row) == 2 and any(p.fullmatch(row[0].text) for p in _TOTAL.values())

    @staticmethod
    def _totals(rows: list[list[Cell]], comma: bool | None, issues: list[Issue]) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for row in rows:
            if len(row) != 2:
                continue
            amount = parse_amount(row[1].text, comma)
            if amount is None:
                continue
            kind = next((name for name, p in _TOTAL.items() if p.fullmatch(row[0].text)), None)
            if kind is None:
                issues.append(Issue(code="unplaced", field="total",
                                    message=f"the amount {row[1].text} ({row[0].text[:40]}) has no known label"))
            elif kind == "tax":  # several rates are printed as several rows
                out["tax_amount"] = out.get("tax_amount", Decimal(0)) + amount
            elif kind in out:
                issues.append(Issue(code="unplaced", field=kind, message=f"{kind} appears more than once"))
            else:
                out[kind] = abs(amount) if kind == "discount" else amount
        return out
