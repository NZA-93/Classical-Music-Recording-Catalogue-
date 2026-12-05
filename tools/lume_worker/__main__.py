"""CLI entrypoint: `python -m tools.lume_worker <run|review|export>`."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from typing import Optional

from . import DEFAULT_API_BASE, DEFAULT_CONTACT, DEFAULT_MODEL, DEFAULT_OUTBOX, VERSION
from .jobs import RunConfig, run_worker
from .llm import OpenAICompatClient
from .musicbrainz import MusicBrainzClient
from .review_export import export_outbox, review_outbox
from .schema import VALID_JOBS
from .state import parse_deadline


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m tools.lume_worker",
        description=(
            "Local background LLM worker for Critical Discography "
            "(stdlib-only, X-Priority: background, preemption-safe)."
        ),
    )
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Run background jobs into an append-only outbox")
    run_p.add_argument(
        "--until",
        default=None,
        help="Stop cleanly at deadline (HH:MM, HH:MM:SS, or ISO-8601, e.g. 07:00)",
    )
    run_p.add_argument(
        "--repo",
        type=pathlib.Path,
        default=pathlib.Path("."),
        help="Path to the Critical Discography repository checkout",
    )
    run_p.add_argument(
        "--outbox",
        type=pathlib.Path,
        default=pathlib.Path(DEFAULT_OUTBOX),
        help=f"Outbox directory (default: {DEFAULT_OUTBOX})",
    )
    run_p.add_argument(
        "--jobs",
        default="identity,citations,triage",
        help="Comma-separated jobs to run: identity,citations,triage",
    )
    run_p.add_argument(
        "--api-base",
        default=os.environ.get("LUME_API_BASE", DEFAULT_API_BASE),
        help=f"OpenAI-compatible base URL (default: {DEFAULT_API_BASE})",
    )
    run_p.add_argument(
        "--model",
        default=os.environ.get("LUME_MODEL", DEFAULT_MODEL),
        help=f"Model name (default: {DEFAULT_MODEL})",
    )
    run_p.add_argument(
        "--contact",
        default=os.environ.get("HARVEST_CONTACT", DEFAULT_CONTACT),
        help="Contact email for MusicBrainz User-Agent header",
    )
    run_p.add_argument(
        "--max-items",
        type=int,
        default=None,
        help="Optional cap on items processed in this invocation",
    )
    run_p.add_argument(
        "--base-backoff",
        type=float,
        default=5.0,
        help="Initial preemption backoff seconds when Retry-After is absent",
    )
    run_p.add_argument(
        "--max-backoff",
        type=float,
        default=60.0,
        help="Maximum preemption backoff seconds",
    )

    rev_p = sub.add_parser("review", help="Validate an outbox (schema, MBIDs, no prose)")
    rev_p.add_argument(
        "--outbox",
        type=pathlib.Path,
        default=pathlib.Path(DEFAULT_OUTBOX),
        help=f"Outbox directory (default: {DEFAULT_OUTBOX})",
    )
    rev_p.add_argument(
        "--date",
        default=None,
        help="Optional YYYY-MM-DD subdirectory to validate",
    )
    rev_p.add_argument("--json", action="store_true", help="Print JSON report")

    exp_p = sub.add_parser("export", help="Export approved outbox items into repo proposals format")
    exp_p.add_argument(
        "--outbox",
        type=pathlib.Path,
        default=pathlib.Path(DEFAULT_OUTBOX),
        help=f"Outbox directory (default: {DEFAULT_OUTBOX})",
    )
    exp_p.add_argument(
        "--repo",
        type=pathlib.Path,
        default=pathlib.Path("."),
        help="Path to the Critical Discography repository checkout",
    )
    exp_p.add_argument(
        "--approved",
        type=pathlib.Path,
        default=None,
        help="JSON file listing approved targets (list, {target: true}, or review-decisions format)",
    )
    exp_p.add_argument(
        "--date",
        default=None,
        help="Optional YYYY-MM-DD subdirectory to export",
    )
    exp_p.add_argument(
        "--out",
        type=pathlib.Path,
        default=None,
        help="Output proposals JSON path (default: <repo>/proposals/lume-proposals-YYYYMMDD.json)",
    )
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    if args.cmd == "run":
        jobs = tuple(j.strip() for j in args.jobs.split(",") if j.strip())
        invalid = [j for j in jobs if j not in VALID_JOBS]
        if not jobs or invalid:
            print(
                f"invalid --jobs {invalid}; expected subset of {sorted(VALID_JOBS)}",
                file=sys.stderr,
            )
            return 2
        try:
            deadline = parse_deadline(args.until)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

        outbox = args.outbox.expanduser()
        repo = args.repo.expanduser().resolve()
        llm = OpenAICompatClient(api_base=args.api_base, model=args.model)
        mb = MusicBrainzClient(
            cache_dir=outbox / "cache" / "musicbrainz",
            contact=args.contact,
        )
        cfg = RunConfig(
            repo=repo,
            outbox=outbox,
            jobs=jobs,
            deadline=deadline,
            max_items=args.max_items,
            base_backoff=args.base_backoff,
            max_backoff=args.max_backoff,
        )
        summary = run_worker(cfg, llm, mb)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "review":
        outbox = args.outbox.expanduser()
        report = review_outbox(outbox, date_str=args.date)
        printable = {k: v for k, v in report.items() if k != "records"}
        if args.json:
            print(json.dumps(printable, indent=2, ensure_ascii=False))
        else:
            status = "OK" if report["ok"] else "FAILED"
            print(
                f"Outbox review {status} · {report['valid_records']} valid · "
                f"{report['error_count']} errors"
            )
            if report["by_job"]:
                print(f"  by_job: {report['by_job']}")
            if report["identity_decisions"]:
                print(f"  identity_decisions: {report['identity_decisions']}")
            for err in report["errors"]:
                print(f"  ERROR  {err}")
        return 0 if report["ok"] else 1

    if args.cmd == "export":
        outbox = args.outbox.expanduser()
        repo = args.repo.expanduser().resolve()
        try:
            result = export_outbox(
                outbox,
                repo,
                approved_path=args.approved.expanduser() if args.approved else None,
                date_str=args.date,
                out_path=args.out.expanduser() if args.out else None,
            )
        except ValueError as exc:
            print(f"export refused: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
