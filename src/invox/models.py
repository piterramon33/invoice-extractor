"""The data an invoice is reduced to. Money is always Decimal, never float."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class LineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class Invoice(BaseModel):
    """Every field is optional: None means "not found", which is never the same as zero."""

    model_config = ConfigDict(extra="forbid")

    vendor_name: str | None = None
    vendor_tax_id: str | None = None
    customer_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    discount: Decimal | None = None
    tax_amount: Decimal | None = None
    total: Decimal | None = None
    lines: list[LineItem] = Field(default_factory=list)


HEADER_FIELDS = [name for name in Invoice.model_fields if name != "lines"]
