"""Open an uploaded file safely and get its text, if it has any.

The type comes from the first bytes, never from the file name or the header the
client sent. A file with no text layer is reported as such: an empty string must
not be mistaken for an invoice with no data.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MIN_TEXT_CHARS = 40

_SIGNATURES = ((b"%PDF-", "application/pdf"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


class RejectedFile(ValueError):
    """The upload cannot be processed. The message is safe to show."""


@dataclass(frozen=True)
class Document:
    data: bytes
    media_type: str
    sha256: str
    pages: int
    text: str  # columns kept apart by runs of spaces; "" when there is no text layer

    @property
    def has_text(self) -> bool:
        return bool(self.text)


def load(data: bytes) -> Document:
    if not data:
        raise RejectedFile("The file is empty.")
    if len(data) > MAX_BYTES:
        raise RejectedFile(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    media_type = next((kind for magic, kind in _SIGNATURES if data.startswith(magic)), None)
    if media_type is None:
        raise RejectedFile("Only PDF, PNG and JPEG files are accepted.")
    digest = hashlib.sha256(data).hexdigest()
    if media_type != "application/pdf":
        return Document(data, media_type, digest, 1, "")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise RejectedFile("The PDF is password protected.")
        pages = len(reader.pages)
        if pages == 0:
            raise RejectedFile("The PDF has no pages.")
        if pages > MAX_PAGES:
            raise RejectedFile(f"The PDF has more than {MAX_PAGES} pages.")
        text = "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)
    except RejectedFile:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError) as exc:
        raise RejectedFile("The PDF could not be read.") from exc
    if len("".join(text.split())) < MIN_TEXT_CHARS:
        text = ""
    return Document(data, media_type, digest, pages, text)
