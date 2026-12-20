"""The review queue through the HTTP API."""

from __future__ import annotations

import csv
import io

from conftest import sample


def test_a_sound_invoice_is_approved_without_a_person(upload, client):
    item = sample()
    response = upload(item)
    row = response.json()
    assert response.status_code == 201 and row["status"] == "approved" and row["decided_by"] == "rules"
    assert row["data"] == item.truth.model_dump(mode="json")
    assert client.get("/invoices").json()[0]["total"] == str(item.truth.total)  # text, never a float
    original = client.get(f"/invoices/{row['id']}/file")
    assert original.content == item.pdf and original.headers["content-type"] == "application/pdf"
    assert original.headers["x-content-type-options"] == "nosniff"


def test_the_same_file_twice_is_stored_once(upload, client):
    first, second = upload(sample()), upload(sample(), "copy.pdf")
    assert second.status_code == 200 and second.json()["id"] == first.json()["id"]
    assert len(client.get("/invoices").json()) == 1


def test_a_different_file_with_the_same_number_is_a_duplicate(upload):
    """Same vendor and number, other bytes: the classic way to be paid twice."""
    first = upload(sample()).json()
    again = upload(sample().pdf + b"\n% resent").json()
    assert again["status"] == "needs_review"
    assert [i["code"] for i in again["issues"]] == ["duplicate"] and f"#{first['id']}" in again["issues"][0]["message"]


def test_correct_then_approve(upload, client):
    row = upload(sample(kind="missing_number")).json()
    url = f"/invoices/{row['id']}"
    assert row["status"] == "needs_review" and [i["field"] for i in row["issues"]] == ["invoice_number"]

    blocked = client.post(f"{url}/approve", json={"version": row["version"]})
    assert blocked.status_code == 409 and blocked.json()["issues"]

    fixed = client.patch(url, json={"version": 1, "changes": {"invoice_number": "INV-7"}}).json()
    assert fixed["issues"] == [] and fixed["status"] == "needs_review"  # correcting is not approving
    done = client.post(f"{url}/approve", json={"version": fixed["version"]}).json()
    assert done["status"] == "approved" and done["decided_by"] == "person"
    assert done["extracted"]["invoice_number"] is None  # what was read first is kept

    events = client.get(url).json()["events"]
    assert [e["action"] for e in events] == ["received", "corrected", "approved"]
    assert events[1]["detail"] == {"invoice_number": {"before": None, "after": "INV-7"}}


def test_a_correction_is_checked_like_any_other_reading(upload, client):
    row = upload(sample()).json()
    url = f"/invoices/{row['id']}"
    worse = client.patch(url, json={"version": 1, "changes": {"total": "1.00"}}).json()
    assert worse["status"] == "needs_review" and [i["code"] for i in worse["issues"]] == ["total_math"]
    for changes in ({"total": "lots"}, {"status": "approved"}, {"invoice_date": "2026-02-31"}):
        assert client.patch(url, json={"version": 2, "changes": changes}).status_code == 422


def test_approving_with_open_issues_needs_a_reason_and_keeps_it(upload, client):
    row = upload(sample(kind="wrong_total")).json()
    url = f"/invoices/{row['id']}"
    assert client.post(f"{url}/approve", json={"version": 1, "reason": "  "}).status_code == 409
    done = client.post(f"{url}/approve", json={"version": 1, "reason": "agreed by phone"}).json()
    assert done["status"] == "approved"
    assert client.get(url).json()["events"][-1]["detail"] == {"reason": "agreed by phone", "open_issues": ["total_math"]}


def test_two_people_cannot_overwrite_each_other(upload, client):
    row = upload(sample(kind="missing_number")).json()
    url = f"/invoices/{row['id']}"
    assert client.patch(url, json={"version": 1, "changes": {"invoice_number": "A"}}).status_code == 200
    assert client.patch(url, json={"version": 1, "changes": {"invoice_number": "B"}}).status_code == 409
    assert client.get(url).json()["data"]["invoice_number"] == "A"


def test_a_rejected_invoice_no_longer_counts_as_a_duplicate(upload, client):
    row = upload(sample()).json()
    assert client.post(f"/invoices/{row['id']}/reject", json={"version": 1}).json()["status"] == "rejected"
    assert upload(sample().pdf + b"\n% resent").json()["status"] == "approved"


def test_export_has_only_approved_invoices_and_no_live_formulas(upload, client):
    upload(sample())
    upload(sample(kind="wrong_total", seed=2))
    row = upload(sample(kind="missing_number", seed=3)).json()
    changes = {"invoice_number": "X-1", "vendor_name": "=HYPERLINK(1)"}
    client.patch(f"/invoices/{row['id']}", json={"version": 1, "changes": changes})
    client.post(f"/invoices/{row['id']}/approve", json={"version": 2})
    rows = list(csv.DictReader(io.StringIO(client.get("/export.csv").text)))
    assert len(rows) == 2 and {r["decided_by"] for r in rows} == {"rules", "person"}
    assert "'=HYPERLINK(1)" in {r["vendor_name"] for r in rows}


def test_bad_uploads_and_unknown_ids(upload, client):
    assert upload(b"hello").status_code == 422
    for path in ("/invoices/99", "/invoices/99/file"):
        assert client.get(path).status_code == 404
    assert client.get("/").status_code == 200 and client.get("/health").json() == {"status": "ok"}
