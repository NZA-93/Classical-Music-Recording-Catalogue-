#!/usr/bin/env python3
"""Shared latest-file resolution for proposals/*.json. Stdlib only."""

from __future__ import annotations

import argparse
import pathlib
import re
from typing import Optional

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROPOSALS_DIR = ROOT / "proposals"

_PROPOSALS_RE = re.compile(r"^proposals-(\d{8})\.json$")
_AWARDS_RE = re.compile(r"^awards-(\d{8})\.json$")


def _latest_matching(
    directory: pathlib.Path,
    pattern: re.Pattern[str],
    glob_expr: str,
    fallback_name: str,
) -> pathlib.Path:
    if directory.is_dir():
        dated: list[tuple[str, pathlib.Path]] = []
        for path in directory.glob(glob_expr):
            if not path.is_file():
                continue
            match = pattern.match(path.name)
            if match:
                dated.append((match.group(1), path))
        if dated:
            dated.sort(key=lambda item: (item[0], item[1].name))
            return dated[-1][1]
    return directory / fallback_name


def latest_proposals(directory: Optional[pathlib.Path] = None) -> pathlib.Path:
    """Return the newest proposals-YYYYMMDD.json in directory."""
    return _latest_matching(
        directory if directory is not None else PROPOSALS_DIR,
        _PROPOSALS_RE,
        "proposals-*.json",
        "proposals-latest.json",
    )


def latest_awards(directory: Optional[pathlib.Path] = None) -> pathlib.Path:
    """Return the newest awards-YYYYMMDD.json in directory."""
    return _latest_matching(
        directory if directory is not None else PROPOSALS_DIR,
        _AWARDS_RE,
        "awards-*.json",
        "awards-latest.json",
    )


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dir",
        type=pathlib.Path,
        default=PROPOSALS_DIR,
        help="Proposals directory (default: proposals/)",
    )
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--latest-proposals",
        action="store_true",
        help="Print path to the newest proposals-YYYYMMDD.json",
    )
    group.add_argument(
        "--latest-awards",
        action="store_true",
        help="Print path to the newest awards-YYYYMMDD.json",
    )
    args = ap.parse_args(argv)

    target = (
        latest_proposals(args.dir)
        if args.latest_proposals
        else latest_awards(args.dir)
    )
    try:
        rel = target.resolve().relative_to(ROOT.resolve())
        print(rel.as_posix())
    except ValueError:
        print(target.as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
