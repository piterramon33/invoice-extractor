"""SQLite storage: invoices, the file they came from, and everything done to them."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .document import Document
from .models import Invoice
from .validate import Issue

_SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    content BLOB NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('approved', 'needs_review', 'rejected')),
    decided_by TEXT NOT NULL,
    extractor TEXT NOT NULL,
    data TEXT NOT NULL,
    extracted TEXT NOT NULL,
    issues TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS invoices_status ON invoices (status);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    at TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""


class Conflict(Exception):
    """Someone else changed the invoice since it was read."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row(row: sqlite3.Row) -> dict[str, Any]:
    out = {key: row[key] for key in row.keys() if key not in ("data", "extracted", "issues")}
    out["data"] = Invoice.model_validate_json(row["data"])
    out["extracted"] = Invoice.model_validate_json(row["extracted"])
    out["issues"] = [Issue(**issue) for issue in json.loads(row["issues"])]
    return out


_COLUMNS = ("id, sha256, filename, media_type, status, decided_by, extractor, data, extracted, "
            "issues, version, created_at")


class Store:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._lock = threading.RLock()

    def close(self) -> None:
        self._db.close()

    def add(self, doc: Document, filename: str, invoice: Invoice, issues: list[Issue], *,
            status: str, extractor: str) -> int:
        data = invoice.model_dump_json()
        with self._lock, self._db:
            cursor = self._db.execute(
                "INSERT INTO invoices (sha256, filename, media_type, content, status, decided_by, extractor,"
                " data, extracted, issues, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (doc.sha256, filename, doc.media_type, doc.data, status, "rules", extractor, data, data,
                 json.dumps([issue.model_dump() for issue in issues]), _now()),
            )
            self._event(cursor.lastrowid, "received", {"status": status, "issues": [i.code for i in issues]})
            return cursor.lastrowid

    def _event(self, invoice_id: int, action: str, detail: dict[str, Any]) -> None:
        self._db.execute("INSERT INTO events (invoice_id, at, action, detail) VALUES (?,?,?,?)",
                         (invoice_id, _now(), action, json.dumps(detail)))

    def update(self, invoice_id: int, version: int, *, action: str, detail: dict[str, Any], status: str,
               invoice: Invoice, issues: list[Issue]) -> None:
        with self._lock, self._db:
            changed = self._db.execute(
                "UPDATE invoices SET data=?, issues=?, status=?, decided_by='person', version=version+1"
                " WHERE id=? AND version=?",
                (invoice.model_dump_json(), json.dumps([i.model_dump() for i in issues]), status,
                 invoice_id, version),
            ).rowcount
            if not changed:
                raise Conflict
            self._event(invoice_id, action, detail)

    def get(self, invoice_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(f"SELECT {_COLUMNS} FROM invoices WHERE id=?", (invoice_id,)).fetchone()
        return _row(row) if row else None

    def by_hash(self, sha256: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(f"SELECT {_COLUMNS} FROM invoices WHERE sha256=?", (sha256,)).fetchone()
        return _row(row) if row else None

    def list(self, status: str | None = None) -> list[dict[str, Any]]:
        where, args = ("WHERE status=?", (status,)) if status else ("", ())
        with self._lock:
            rows = self._db.execute(f"SELECT {_COLUMNS} FROM invoices {where} ORDER BY id DESC", args).fetchall()
        return [_row(row) for row in rows]

    def content(self, invoice_id: int) -> tuple[bytes, str] | None:
        with self._lock:
            row = self._db.execute("SELECT content, media_type FROM invoices WHERE id=?", (invoice_id,)).fetchone()
        return (row["content"], row["media_type"]) if row else None

    def events(self, invoice_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT at, action, detail FROM events WHERE invoice_id=? ORDER BY id",
                                    (invoice_id,)).fetchall()
        return [{"at": r["at"], "action": r["action"], "detail": json.loads(r["detail"])} for r in rows]

    def twin(self, invoice: Invoice, *, exclude: int | None = None) -> int | None:
        """Another live invoice with the same number from the same vendor."""
        if not invoice.invoice_number:
            return None

        def key(item: Invoice) -> tuple[str, str]:
            vendor = item.vendor_tax_id or item.vendor_name or ""
            return vendor.casefold().strip(), (item.invoice_number or "").casefold().strip()

        wanted = key(invoice)
        for row in self.list():
            if row["id"] != exclude and row["status"] != "rejected" and key(row["data"]) == wanted:
                return row["id"]
        return None
