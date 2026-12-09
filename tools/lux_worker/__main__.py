"""CLI entrypoint: `python -m tools.lux_worker <run|check|digest>`."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Optional

from . import (
    DEFAULT_API_BASE,
    DEFAULT_CONTACT,
    DEFAULT_FAST_MODEL,
    DEFAULT_SEARX_BASE,
    DEFAULT_STATE_DIR,
    DEFAULT_THINK_MODEL,
    VERSION,
)
from .llm import LuXClient
from .musicbrainz import MusicBrainzClient
from .pipeline import RunConfig, parse_deadline, run_nightly
from .search import SearchVerifier


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m tools.lux_worker",
        description="Nightly local LuX offload worker for Classical Music Recording Catalogue.",
    )
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Run nightly research, verification, drafting, and optional PR")
    run_p.add_argument("--repo", type=pathlib.Path, default=pathlib.Path("."))
    run_p.add_argument("--state-dir", type=pathlib.Path, default=pathlib.Path(DEFAULT_STATE_DIR))
    run_p.add_argument("--until", default=None, help="Stop cleanly at HH:MM or ISO-8601 (e.g. 06:45)")
    run_p.add_argument("--max-identities", type=int, default=40)
    run_p.add_argument("--max-works", type=int, default=4)
    run_p.add_argument("--api-base", default=os.environ.get("LUX_API_BASE", DEFAULT_API_BASE))
    run_p.add_argument("--searx-base", default=os.environ.get("LUX_SEARX_BASE", DEFAULT_SEARX_BASE))
    run_p.add_argument("--fast-model", default=os.environ.get("LUX_FAST_MODEL", DEFAULT_FAST_MODEL))
    run_p.add_argument("--think-model", default=os.environ.get("LUX_THINK_MODEL", DEFAULT_THINK_MODEL))
    run_p.add_argument("--contact", default=os.environ.get("HARVEST_CONTACT", DEFAULT_CONTACT))
    run_p.add_argument("--priority", choices=("background", "normal"), default="background")
    run_p.add_argument("--publish-pr", action="store_true", help="Commit to lux/nightly-YYYY-MM-DD and open/update PR")
    run_p.add_argument("--dry-run", action="store_true", help="Do not persist repo edits or push")

    chk_p = sub.add_parser("check", help="Verify LuX, SearXNG, gh auth, and repo validation")
    chk_p.add_argument("--repo", type=pathlib.Path, default=pathlib.Path("."))
    chk_p.add_argument("--api-base", default=os.environ.get("LUX_API_BASE", DEFAULT_API_BASE))
    chk_p.add_argument("--searx-base", default=os.environ.get("LUX_SEARX_BASE", DEFAULT_SEARX_BASE))

    dig_p = sub.add_parser("digest", help="Print the latest Morning Digest markdown")
    dig_p.add_argument("--state-dir", type=pathlib.Path, default=pathlib.Path(DEFAULT_STATE_DIR))

    tel_p = sub.add_parser("telemetry", help="Report recent LuX WP telemetry from telemetry.jsonl")
    tel_p.add_argument("--state-dir", type=pathlib.Path, default=pathlib.Path(DEFAULT_STATE_DIR))
    tel_p.add_argument("--limit", type=int, default=10)
    tel_p.add_argument("--json", action="store_true", help="Print raw JSON records")
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    if args.cmd == "check":
        repo = args.repo.expanduser().resolve()
        llm = LuXClient(api_base=args.api_base)
        sx = SearchVerifier(pathlib.Path("/tmp/lux-check-cache"), searx_base=args.searx_base)
        gh = shutil.which("gh") or "/Users/nicolo/.local/bin/gh"
        gh_ok = False
        if pathlib.Path(gh).exists():
            gh_ok = subprocess.run([gh, "auth", "status"], capture_output=True, check=False).returncode == 0
        val_rc = subprocess.run([sys.executable, "agents/validate.py"], cwd=str(repo), check=False).returncode
        report = {
            "lux_health": llm.health(),
            "searx_health": sx.health(),
            "gh_authenticated": gh_ok,
            "validate_ok": val_rc == 0,
        }
        print(json.dumps(report, indent=2))
        return 0 if (report["lux_health"] and report["searx_health"] and report["validate_ok"]) else 1

    if args.cmd == "digest":
        dig_dir = args.state_dir.expanduser() / "digests"
        files = sorted(dig_dir.glob("*.md")) if dig_dir.is_dir() else []
        if not files:
            print("No morning digests found.", file=sys.stderr)
            return 1
        print(files[-1].read_text(encoding="utf-8"))
        return 0

    if args.cmd == "telemetry":
        tel_path = args.state_dir.expanduser() / "telemetry.jsonl"
        if not tel_path.is_file():
            print("No telemetry records found.", file=sys.stderr)
            return 1
        rows = [json.loads(line) for line in tel_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        rows = rows[-max(1, args.limit) :]
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return 0
        print("| Date | Mode | Duration | MBIDs | Works | Calls (ok/tot) | Tokens | Avg tok/s | Preempt | Checks |")
        print("|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for r in rows:
            t = r.get("telemetry") or {}
            llm_s = t.get("llm") or {}
            chk = r.get("checks") or {}
            chk_str = f"V:{int(bool(chk.get('validate_ok')))}/T:{int(bool(chk.get('test_ok')))}/S:{int(bool(chk.get('site_ok')))}"
            mode = ("dry " if r.get("dry_run") else "") + str(t.get("priority", "?"))
            print(
                f"| {r.get('date', '?')} | {mode} | {t.get('duration_seconds', 0.0):.1f}s | "
                f"{r.get('identities_resolved', 0)} | {r.get('works_drafted', 0)} | "
                f"{llm_s.get('calls_ok', 0)}/{llm_s.get('calls_total', 0)} | "
                f"{llm_s.get('total_tokens', 0)} | {llm_s.get('avg_tok_per_sec', 0.0):.1f} | "
                f"{r.get('preemptions', 0)} | {chk_str} |"
            )
        return 0

    if args.cmd == "run":
        try:
            deadline = parse_deadline(args.until)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

        state_dir = args.state_dir.expanduser()
        llm = LuXClient(
            api_base=args.api_base,
            default_model=args.fast_model,
            priority=args.priority,
        )
        mb = MusicBrainzClient(cache_dir=state_dir / "cache" / "musicbrainz", contact=args.contact)
        verifier = SearchVerifier(cache_dir=state_dir / "cache" / "searxng", searx_base=args.searx_base)
        cfg = RunConfig(
            repo=args.repo.expanduser().resolve(),
            state_dir=state_dir,
            fast_model=args.fast_model,
            think_model=args.think_model,
            deadline=deadline,
            max_identities=args.max_identities,
            max_works=args.max_works,
            publish_pr=args.publish_pr,
            dry_run=args.dry_run,
        )
        summary = run_nightly(cfg, llm, mb, verifier)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
