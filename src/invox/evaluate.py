"""Measure extraction against the answer key, and the checks against planted errors."""

from __future__ import annotations

import json
import random
import statistics
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from .document import load
from .models import HEADER_FIELDS, Invoice
from .samples import corpus
from .service import InvoiceService
from .store import Store
from .validate import validate

CORRUPTIONS = ["digit in a line amount", "digit in a quantity", "digit in the total", "line dropped", "tax missed",
               "thousands read as decimals", "digit in the invoice number", "digit in the invoice date"]


def corrupt(invoice: Invoice, how: str, rng: random.Random) -> Invoice:
    """A copy with one realistic reading error in it."""
    bad = invoice.model_copy(deep=True)
    if how == "digit in a line amount":
        rng.choice(bad.lines).amount += rng.choice([-1, 1]) * Decimal(10) ** rng.randint(-1, 2)
    elif how == "digit in a quantity":
        rng.choice(bad.lines).quantity += rng.choice([1, 2, 10])
    elif how == "digit in the total":
        bad.total += rng.choice([-1, 1]) * Decimal(10) ** rng.randint(-1, 2)
    elif how == "line dropped":
        bad.lines.pop(rng.randrange(len(bad.lines)))
    elif how == "tax missed":
        bad.tax_amount = None
    elif how == "thousands read as decimals":
        bad.total = (bad.total / 1000).quantize(Decimal("0.01"))
    elif how == "digit in the invoice number":
        bad.invoice_number = bad.invoice_number[:-1] + str((int(bad.invoice_number[-1]) + 1) % 10)
    elif how == "digit in the invoice date":
        bad.invoice_date = bad.invoice_date.replace(day=bad.invoice_date.day % 28 + 1)
    else:
        raise ValueError(how)
    return bad


def run(seed: int = 2026, clean: int = 10) -> dict[str, Any]:
    samples = corpus(seed, clean)
    service = InvoiceService(Store())  # rules only: no network, same result every time
    groups: dict[str, dict[str, Any]] = {
        name: {"invoices": 0, "fields": defaultdict(lambda: [0, 0]), "lines_ok": 0, "readable": 0,
               "should_pass": 0, "auto": 0, "auto_wrong": [], "must_review": 0, "caught": 0}
        for name in ("development layouts", "held-out layouts")
    }
    times = []
    for sample in samples:
        g = groups["held-out layouts" if sample.heldout else "development layouts"]
        started = time.perf_counter()
        result, issues, _ = service.read(load(sample.pdf))
        times.append((time.perf_counter() - started) * 1000)
        got, truth = result.invoice, sample.truth
        g["invoices"] += 1
        g["must_review"] += sample.must_review
        g["caught"] += sample.must_review and bool(issues)
        g["should_pass"] += not sample.must_review
        if sample.kind != "scan":
            g["readable"] += 1
            g["lines_ok"] += got.lines == truth.lines
            for name in HEADER_FIELDS:
                g["fields"][name][0] += getattr(got, name) == getattr(truth, name)
                g["fields"][name][1] += 1
        if not issues:
            g["auto"] += 1
            if got != truth:
                g["auto_wrong"].append(sample.name)

    rng = random.Random(seed)
    sound = [s.truth for s in samples if s.kind in ("clean", "multipage")]
    planted = {}
    for how in CORRUPTIONS:
        cases = [corrupt(truth, how, rng) for truth in sound]
        planted[how] = {"planted": len(cases), "caught": sum(bool(validate(case)) for case in cases)}

    report: dict[str, Any] = {"seed": seed, "groups": {}, "planted_errors": planted,
                              "false_alarms_on_sound_data": sum(bool(validate(t)) for t in sound),
                              "ms_per_invoice": {"p50": round(statistics.median(times), 1), "max": round(max(times), 1)}}
    for name, g in groups.items():
        report["groups"][name] = {
            "invoices": g["invoices"],
            "readable": g["readable"],
            "field_accuracy": {f: round(ok / n, 3) for f, (ok, n) in g["fields"].items()},
            "line_items_exact": round(g["lines_ok"] / g["readable"], 3),
            "approved_without_a_person": g["auto"],
            "could_have_been_approved": g["should_pass"],
            "approved_with_an_error": g["auto_wrong"],
            "bad_invoices_sent_to_review": f'{g["caught"]} of {g["must_review"]}',
        }
    return report


def render(r: dict[str, Any]) -> str:
    dev, held = r["groups"]["development layouts"], r["groups"]["held-out layouts"]

    def pct(value: float) -> str:
        return f"{value:.0%}"

    out = ["# Evaluation", "", f"Fictional invoices, seed {r['seed']}, rules only (no model).", "",
           "| | Development layouts | Held-out layouts |", "|---|---:|---:|",
           f"| Invoices | {dev['invoices']} | {held['invoices']} |"]
    for label, key in (("Could be approved without a person", "could_have_been_approved"),
                       ("Were approved without a person", "approved_without_a_person")):
        out.append(f"| {label} | {dev[key]} | {held[key]} |")
    out.append(f"| **Approved with an error in them** | **{len(dev['approved_with_an_error'])}** | "
               f"**{len(held['approved_with_an_error'])}** |")
    out.append(f"| Wrong or unreadable invoices sent to review | {dev['bad_invoices_sent_to_review']} | "
               f"{held['bad_invoices_sent_to_review']} |")
    out += ["", "## Accuracy per field (invoices with a text layer)", "",
            "| Field | Development | Held-out |", "|---|---:|---:|"]
    for field in HEADER_FIELDS:
        out.append(f"| {field} | {pct(dev['field_accuracy'][field])} | {pct(held['field_accuracy'][field])} |")
    out.append(f"| line items, all exact | {pct(dev['line_items_exact'])} | {pct(held['line_items_exact'])} |")
    out += ["", "## Planted reading errors", "",
            "One error put into correct data, to see whether the checks notice.", "",
            "| Error | Caught |", "|---|---:|"]
    out += [f"| {how} | {v['caught']} of {v['planted']} |" for how, v in r["planted_errors"].items()]
    out += ["", f"False alarms on the same data without errors: {r['false_alarms_on_sound_data']}.",
            f"Time per invoice: {r['ms_per_invoice']['p50']} ms median, {r['ms_per_invoice']['max']} ms worst.", ""]
    return "\n".join(out)


def main(out_dir: str = "reports", clean: int = 10) -> dict[str, Any]:
    report = run(clean=clean)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (out / "metrics.md").write_text(render(report), encoding="utf-8")
    print(render(report))
    return report
