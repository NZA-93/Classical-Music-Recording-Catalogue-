#!/usr/bin/env python3
"""build_catalogue.py — deterministic catalogue builder from data/ JSON only.

Reads data/seed.json and data/editorial/*.json (never hardcoded Python works),
computes Option 4A Source Verification Scores via verify_sources.py, builds the
barcode index, and writes build/catalogue.json.
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Any

_HERE = pathlib.Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from verify_sources import check_digit_ok, score_sources  # noqa: E402

SCHEMA_VERSION = "3.0"


def load_editorial(data_dir: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Load signed/researched Guide des disques entries keyed by recording id."""
    out: dict[str, dict[str, Any]] = {}
    ed_dir = data_dir / "editorial"
    if not ed_dir.is_dir():
        return out
    for path in sorted(ed_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        for ent in doc.get("entries") or []:
            if not (ent.get("author") and ent.get("date") and ent.get("revision")):
                continue
            rid = ent.get("recording")
            if rid:
                out[rid] = ent
    return out


def _published_line(candidate: dict[str, Any]) -> str:
    label = str(candidate.get("label") or "").strip()
    year = str(candidate.get("year") or "").strip()
    if label and year:
        return f"{label}, {year}"
    return label or year


def _fact_strip(candidate: dict[str, Any]) -> dict[str, Any] | None:
    raw = candidate.get("fact_strip")
    if not isinstance(raw, dict) or not raw:
        return None
    skip = {"seed_year_note", "cover_face"}
    out = {k: v for k, v in raw.items() if k not in skip and v not in (None, "")}
    return out or None


def build_catalogue(
    root: pathlib.Path = _ROOT,
) -> dict[str, Any]:
    """Assemble build/catalogue.json purely from data/seed.json and data/editorial/."""
    data_dir = root / "data"
    seed = json.loads((data_dir / "seed.json").read_text(encoding="utf-8"))
    editorial = load_editorial(data_dir)

    works_out: list[dict[str, Any]] = []
    barcodes: dict[str, dict[str, str]] = {}
    composer_stats: dict[str, dict[str, Any]] = {}

    for work in seed.get("works") or []:
        wid = work.get("id") or ""
        cid = work.get("composer_id") or (wid.split("/", 1)[0] if "/" in wid else "")
        cname = work.get("composer") or ""
        cdates = work.get("composer_dates") or ""

        cstat = composer_stats.setdefault(
            cid,
            {
                "id": cid,
                "composer": cname,
                "dates": cdates,
                "works_total": 0,
                "works_reviewed": 0,
                "recordings_reviewed": 0,
                "verification_scores": [],
            },
        )
        cstat["works_total"] += 1

        by_id = {c["id"]: c for c in work.get("candidates") or [] if isinstance(c, dict) and c.get("id")}
        assessed_ids = list(work.get("assessed") or [])
        for rid, cand in by_id.items():
            if rid in editorial and rid not in assessed_ids:
                assessed_ids.append(rid)

        if not assessed_ids:
            continue

        recs_out: list[dict[str, Any]] = []
        for rid in assessed_ids:
            cand = by_id.get(rid)
            if not cand:
                continue
            ed_entry = editorial.get(rid)
            editions = [
                dict(e) for e in (cand.get("editions") or []) if isinstance(e, dict)
            ]
            for e in editions:
                bc = e.get("barcode")
                if bc and check_digit_ok(str(bc)):
                    barcodes[str(bc)] = {
                        "recording": rid,
                        "edition": str(e.get("id") or ""),
                    }
            sv = score_sources(cand, ed_entry)
            cstat["verification_scores"].append(sv["score"])
            recs_out.append({
                "id": rid,
                "work": wid,
                "card": "identity",
                "soloists": cand.get("soloists") or "",
                "director": cand.get("director") or "",
                "ensemble": cand.get("ensemble") or "",
                "published": _published_line(cand),
                "editions": editions,
                "fact_strip": _fact_strip(cand),
                "anchors": [],
                "reception": [],
                "sources": [],
                "editorial": ed_entry,
                "source_verification": sv,
                "divergence": None,
            })

        if not recs_out:
            continue

        cstat["works_reviewed"] += 1
        cstat["recordings_reviewed"] += len(recs_out)
        cat_line = " · ".join(
            p for p in (work.get("catalogue") or "", work.get("year") or "") if p
        )
        works_out.append({
            "id": wid,
            "composer_id": cid,
            "composer": cname,
            "dates": cdates,
            "title": work.get("title") or "",
            "cat": cat_line,
            "standfirst": work.get("note") or "",
            "recordings": recs_out,
        })

    composers_out: list[dict[str, Any]] = []
    for cid in sorted(composer_stats):
        st = composer_stats[cid]
        scores = st.pop("verification_scores")
        st["avg_source_verification"] = (
            round(sum(scores) / len(scores), 1) if scores else None
        )
        composers_out.append(st)

    return {
        "schema_version": SCHEMA_VERSION,
        "built": datetime.now(timezone.utc).date().isoformat(),
        "works": works_out,
        "composers": composers_out,
        "barcode_index": barcodes,
    }


def main() -> None:
    cat = build_catalogue(_ROOT)
    out_path = _ROOT / "build" / "catalogue.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(cat, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    recs = sum(len(w["recordings"]) for w in cat["works"])
    verified = sum(
        1
        for w in cat["works"]
        for r in w["recordings"]
        if (r.get("source_verification") or {}).get("tier") == "Verified"
    )
    print(
        f"catalogue v{SCHEMA_VERSION} · {len(cat['works'])} works · "
        f"{recs} recordings ({verified} Verified) · {len(cat['barcode_index'])} barcodes"
    )


if __name__ == "__main__":
    main()
