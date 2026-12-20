"""HTTP API and the review page."""

import csv
import io
import os
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .document import MAX_BYTES, RejectedFile
from .models import HEADER_FIELDS
from .service import BadCorrection, InvoiceService, NotFound, StillInvalid
from .store import Conflict, Store


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    changes: dict[str, Any] = Field(min_length=1)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    reason: str = Field(default="", max_length=500)


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    data = row["data"].model_dump(mode="json")  # FastAPI would turn a bare Decimal into a float
    return {"id": row["id"], "filename": row["filename"], "status": row["status"], "decided_by": row["decided_by"],
            "vendor_name": data["vendor_name"], "invoice_number": data["invoice_number"], "total": data["total"],
            "currency": data["currency"], "issues": len(row["issues"])}


def csv_cell(value: Any) -> str:
    """Spreadsheets run cells that start with these characters as formulas."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def build_service() -> InvoiceService:
    from .gemini import from_environment

    path = os.environ.get("INVOX_DB") or Path.home() / ".invox" / "invox.db"
    return InvoiceService(Store(path), model=from_environment())


def create_app(service: InvoiceService | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.service = service or build_service()
        yield

    app = FastAPI(title="Invoice Extractor", version="0.1.0", lifespan=lifespan)

    def svc(request: Request) -> InvoiceService:
        return request.app.state.service

    @app.exception_handler(NotFound)
    async def _not_found(request: Request, exc: NotFound):
        return JSONResponse({"detail": "Not found"}, status_code=404)

    @app.exception_handler(Conflict)
    async def _conflict(request: Request, exc: Conflict):
        return JSONResponse({"detail": "The invoice changed since you opened it. Reload it."}, status_code=409)

    @app.exception_handler(BadCorrection)
    async def _bad_correction(request: Request, exc: BadCorrection):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(StillInvalid)
    async def _still_invalid(request: Request, exc: StillInvalid):
        return JSONResponse({"detail": "Open issues remain. Fix them, or give a reason to approve anyway.",
                             "issues": [issue.model_dump() for issue in exc.issues]}, status_code=409)

    @app.post("/invoices")
    def upload(request: Request, file: UploadFile, response: Response):
        data = file.file.read(MAX_BYTES + 1)
        try:
            row, new = svc(request).receive(data, file.filename or "invoice")
        except RejectedFile as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        response.status_code = 201 if new else 200
        return row

    @app.get("/invoices")
    def list_invoices(request: Request, status: str | None = None):
        return [_summary(row) for row in svc(request).store.list(status)]

    @app.get("/invoices/{invoice_id}")
    def get_invoice(request: Request, invoice_id: int):
        row = svc(request).get(invoice_id)
        return {**row, "events": svc(request).store.events(invoice_id)}

    @app.get("/invoices/{invoice_id}/file")
    def get_file(request: Request, invoice_id: int):
        found = svc(request).store.content(invoice_id)
        if found is None:
            raise NotFound
        return Response(found[0], media_type=found[1], headers={"X-Content-Type-Options": "nosniff"})

    @app.patch("/invoices/{invoice_id}")
    def correct(request: Request, invoice_id: int, body: Correction):
        return svc(request).correct(invoice_id, body.version, body.changes)

    @app.post("/invoices/{invoice_id}/approve")
    def approve(request: Request, invoice_id: int, body: Decision):
        return svc(request).approve(invoice_id, body.version, reason=body.reason)

    @app.post("/invoices/{invoice_id}/reject")
    def reject(request: Request, invoice_id: int, body: Decision):
        return svc(request).reject(invoice_id, body.version, reason=body.reason)

    @app.get("/export.csv")
    def export(request: Request):
        """Approved invoices only: nothing unreviewed reaches the accounts."""
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["id", *HEADER_FIELDS, "decided_by"])
        for row in svc(request).store.list("approved"):
            values = [getattr(row["data"], name) for name in HEADER_FIELDS]
            writer.writerow([row["id"], *(csv_cell(value) for value in values), row["decided_by"]])
        return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="invoices.csv"'})

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index():
        return resources.files("invox").joinpath("static/index.html").read_text(encoding="utf-8")

    return app
