"""Checks that decide whether an invoice can skip a person.

They know nothing about how the data was extracted and take no confidence score
from it. They only ask whether the invoice agrees with itself, so they catch a
misread digit and an invoice that was wrong on paper alike.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from pydantic import BaseModel

from .models import Invoice

CENT = Decimal("0.01")
REQUIRED = ("vendor_name", "customer_name", "invoice_number", "invoice_date", "currency", "subtotal", "total")


class Issue(BaseModel):
    code: str
    field: str
    message: str


def validate(invoice: Invoice, *, today: date | None = None) -> list[Issue]:
    issues: list[Issue] = []

    def add(code: str, field: str, message: str) -> None:
        issues.append(Issue(code=code, field=field, message=message))

    for field in REQUIRED:
        if getattr(invoice, field) in (None, ""):
            add("missing", field, f"{field.replace('_', ' ')} was not found")
    if not invoice.lines:
        add("missing", "lines", "no line items were found")

    for number, line in enumerate(invoice.lines, start=1):
        if None in (line.quantity, line.unit_price, line.amount) or not line.description:
            add("line_incomplete", "lines", f"line {number} is missing a value")
        # Unit prices are often rounded, so allow half a cent per unit.
        elif abs(line.quantity * line.unit_price - line.amount) > max(CENT, abs(line.quantity) * CENT / 2):
            add("line_math", "lines",
                f"line {number}: {line.quantity} x {line.unit_price} is not {line.amount}")

    amounts = [line.amount for line in invoice.lines]
    if amounts and None not in amounts and invoice.subtotal is not None:
        if abs(sum(amounts) - invoice.subtotal) > CENT:
            add("lines_sum", "subtotal", f"lines add up to {sum(amounts)}, not {invoice.subtotal}")

    if invoice.subtotal is not None and invoice.total is not None:
        expected = invoice.subtotal - (invoice.discount or 0) + (invoice.tax_amount or 0)
        if abs(expected - invoice.total) > CENT:
            add("total_math", "total", f"subtotal, discount and tax give {expected}, not {invoice.total}")

    if invoice.discount is not None and invoice.discount < 0:
        add("negative", "discount", "discount should be given as a positive amount")
    if invoice.total is not None and invoice.total <= 0:
        add("negative", "total", "total is not positive")
    if invoice.invoice_date and invoice.due_date and invoice.due_date < invoice.invoice_date:
        add("date_order", "due_date", "due date is before the invoice date")
    if invoice.invoice_date and invoice.invoice_date > (today or date.today()) + timedelta(days=1):
        add("future_date", "invoice_date", "invoice date is in the future")
    return issues
