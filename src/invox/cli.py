"""invox serve | extract FILE | eval | samples FOLDER"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path


def _serve(port: int, demo: bool) -> None:
    import uvicorn

    from .api import build_service, create_app

    if not demo:
        uvicorn.run(create_app(), host="127.0.0.1", port=port)
        return
    from .samples import demo as demo_samples

    with tempfile.TemporaryDirectory(prefix="invox-demo-", ignore_cleanup_errors=True) as folder:
        os.environ["INVOX_DB"] = str(Path(folder) / "demo.db")
        service = build_service()
        for sample in demo_samples():
            service.receive(sample.pdf, f"{sample.name}.pdf")
        uvicorn.run(create_app(service), host="127.0.0.1", port=port)
        service.store.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="invox", description="Invoice data extraction")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the API and the review page")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--demo", action="store_true", help="throwaway database with fictional invoices")
    extract = sub.add_parser("extract", help="print the data of one invoice as JSON")
    extract.add_argument("file", type=Path)
    evaluate = sub.add_parser("eval", help="measure accuracy on fictional invoices")
    evaluate.add_argument("--out", default="reports")
    samples = sub.add_parser("samples", help="write fictional invoices to a folder")
    samples.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    if args.command == "serve":
        _serve(args.port, args.demo)
        return 0

    if args.command == "eval":
        from .evaluate import main as run_eval

        report = run_eval(args.out)
        return 1 if any(g["approved_with_an_error"] for g in report["groups"].values()) else 0

    if args.command == "samples":
        from .samples import corpus

        args.folder.mkdir(parents=True, exist_ok=True)
        for sample in corpus(clean=2):
            (args.folder / f"{sample.name}.pdf").write_bytes(sample.pdf)
        print(f"Written to {args.folder}")
        return 0

    from .document import RejectedFile, load
    from .gemini import from_environment
    from .service import InvoiceService
    from .store import Store

    try:
        doc = load(args.file.read_bytes())
    except (OSError, RejectedFile) as exc:
        print(exc, file=sys.stderr)
        return 2
    result, issues, name = InvoiceService(Store(), model=from_environment()).read(doc)
    print(json.dumps({"extractor": name, "needs_review": bool(issues), "issues": [i.model_dump() for i in issues],
                      "invoice": result.invoice.model_dump(mode="json")}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
