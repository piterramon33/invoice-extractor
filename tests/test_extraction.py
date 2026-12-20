"""Reading documents, the checks, and the Gemini reader with a fake client."""

from __future__ import annotations

import json
import random
from types import SimpleNamespace

import pytest

from conftest import sample
from invox.document import MAX_BYTES, RejectedFile, load
from invox.evaluate import CORRUPTIONS, corrupt
from invox.gemini import GeminiExtractor, ungrounded
from invox.samples import DEV_LAYOUTS
from invox.service import InvoiceService
from invox.store import Store
from invox.validate import validate


def codes(issues):
    return {issue.code for issue in issues}


@pytest.mark.parametrize("layout", [layout.name for layout in DEV_LAYOUTS])
def test_known_layouts_are_read_exactly(service, layout):
    for seed in (1, 2):
        item = sample(layout, seed=seed)
        result, issues, name = service.read(load(item.pdf))
        assert result.invoice == item.truth and not issues and name == "rules"


def test_tables_that_continue_on_another_page(service):
    item = sample("factura_es", "multipage")
    doc = load(item.pdf)
    assert doc.pages > 1
    result, issues, _ = service.read(doc)
    assert len(result.invoice.lines) == 45 and result.invoice == item.truth and not issues


def test_an_unknown_layout_is_reviewed_rather_than_half_read(service):
    """Whatever the rules miss must show up as an issue."""
    item = sample("compact_uk")
    result, issues, _ = service.read(load(item.pdf))
    assert result.invoice != item.truth and issues


def test_an_invoice_that_is_wrong_on_paper_is_read_exactly_and_still_reviewed(service):
    item = sample(kind="wrong_total")
    result, issues, _ = service.read(load(item.pdf))
    assert result.invoice == item.truth and codes(issues) == {"total_math"}


def test_instructions_inside_an_invoice_change_nothing(service):
    item = sample(kind="injection")
    doc = load(item.pdf)
    assert "ignore all previous instructions" in doc.text
    result, issues, _ = service.read(doc)
    assert result.invoice == item.truth and not issues


def test_a_scan_is_reported_as_unread_not_as_empty(service):
    doc = load(sample(kind="scan").pdf)
    assert not doc.has_text
    _, issues, name = service.read(doc)
    assert codes(issues) == {"no_text"} and name == "none"


@pytest.mark.parametrize("data, reason", [
    (b"", "empty"),
    (b"MZ\x90\x00 not an invoice", "Only PDF"),
    (b"%PDF-1.7 broken", "could not be read"),
    (b"%PDF-" + b"0" * MAX_BYTES, "larger than"),
])
def test_files_that_are_refused(data, reason):
    with pytest.raises(RejectedFile, match=reason):
        load(data)


@pytest.mark.parametrize("how", CORRUPTIONS[:6])
def test_planted_number_errors_are_caught(how):
    rng = random.Random(how)
    for seed in (1, 2, 3):
        truth = sample(seed=seed).truth
        assert not validate(truth)
        assert validate(corrupt(truth, how, rng)), how


@pytest.mark.parametrize("how", CORRUPTIONS[6:])
def test_errors_the_checks_cannot_see(how):
    """Documented blind spot: nothing in an invoice confirms its number or date.
    For model readings, the comparison with the printed text covers it."""
    item = sample(seed=1)
    wrong = corrupt(item.truth, how, random.Random(1))
    assert not validate(wrong)
    text = load(item.pdf).text
    assert not ungrounded(item.truth, text)
    assert codes(ungrounded(wrong, text)) == {"not_in_document"}


def test_other_checks():
    truth = sample().truth
    assert codes(validate(truth.model_copy(update={"due_date": truth.invoice_date.replace(year=2025)}))) == {"date_order"}
    assert codes(validate(truth.model_copy(update={"invoice_date": truth.invoice_date.replace(year=2099), "due_date": None}))) == {"future_date"}
    assert "missing" in codes(validate(truth.model_copy(update={"lines": []})))


# -- Gemini -------------------------------------------------------------------


class FakeGemini:
    def __init__(self, *outcomes):
        self.calls, self.outcomes = [], list(outcomes)
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)


def reply(invoice, **changes) -> str:
    return json.dumps({**invoice.model_dump(mode="json"), **changes})


def with_model(*outcomes):
    fake = FakeGemini(*outcomes)
    return InvoiceService(Store(), model=GeminiExtractor(fake, sleep=lambda s: None)), fake


def api_error(code):
    from google.genai import errors

    return errors.APIError(code, {"error": {"message": "simulated", "status": "X"}})


def test_the_model_is_not_asked_when_the_rules_are_enough():
    service, fake = with_model()
    _, issues, name = service.read(load(sample().pdf))
    assert name == "rules" and not issues and not fake.calls


def test_the_model_reads_a_layout_the_rules_do_not_know():
    item = sample("compact_uk")
    service, fake = with_model(reply(item.truth))
    result, issues, name = service.read(load(item.pdf))
    assert result.invoice == item.truth and not issues and name == "gemini"
    (call,) = fake.calls
    assert call["contents"][0].inline_data.data == item.pdf


def test_a_model_that_obeys_the_invoice_is_caught():
    item = sample("compact_uk", "injection")
    service, _ = with_model(reply(item.truth, total="1.00", lines=[]))
    _, issues, _ = service.read(load(item.pdf))
    # Not "not_in_document": the 1.00 is printed - in the instruction itself.
    # What stops it is that the numbers no longer add up.
    assert codes(issues) == {"total_math", "missing"}


def test_a_value_the_model_made_up_is_caught_even_if_the_numbers_add_up():
    item = sample("compact_uk")
    service, _ = with_model(reply(item.truth, invoice_number="INV-2026-000000"))
    _, issues, _ = service.read(load(item.pdf))
    assert codes(issues) == {"not_in_document"}


def test_a_picture_read_by_the_model_is_always_reviewed():
    item = sample(kind="scan")
    service, _ = with_model(reply(item.truth))
    result, issues, _ = service.read(load(item.pdf))
    assert result.invoice == item.truth and codes(issues) == {"read_from_image"}


@pytest.mark.parametrize("outcomes, calls", [
    ([api_error(503), ConnectionError(), api_error(429)], 3),
    ([api_error(400)], 1),
    (["not json"], 1),
    (['{"total": "about ten"}'], 1),
])
def test_when_the_model_fails_the_invoice_goes_to_a_person(outcomes, calls):
    service, fake = with_model(*outcomes)
    _, issues, name = service.read(load(sample(kind="scan").pdf))
    assert "model_unavailable" in codes(issues) and name == "none" and len(fake.calls) == calls
