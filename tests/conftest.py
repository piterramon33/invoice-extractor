from __future__ import annotations

import random

import pytest
from fastapi.testclient import TestClient

from invox.api import create_app
from invox.samples import DEV_LAYOUTS, HELDOUT_LAYOUTS, make_sample
from invox.service import InvoiceService
from invox.store import Store

LAYOUTS = {layout.name: layout for layout in DEV_LAYOUTS + HELDOUT_LAYOUTS}
_cache: dict = {}


def sample(layout: str = "classic_en", kind: str = "clean", seed: int = 1):
    """A fictional invoice. Cached: rendering a PDF is the slow part of the suite."""
    key = (layout, kind, seed)
    if key not in _cache:
        _cache[key] = make_sample(random.Random(f"test-{seed}"), LAYOUTS[layout], kind, seed)
    return _cache[key]


@pytest.fixture()
def service():
    store = Store()
    yield InvoiceService(store)
    store.close()


@pytest.fixture()
def client(service):
    with TestClient(create_app(service)) as test_client:
        yield test_client


@pytest.fixture()
def upload(client):
    def send(item, name: str = "invoice.pdf"):
        data = item if isinstance(item, bytes) else item.pdf
        return client.post("/invoices", files={"file": (name, data)})

    return send
