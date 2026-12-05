"""Outbox `review` validator and `export` converter to repository proposals format.

Hard boundaries:
  - `review` verifies JSONL schema, strict MBID UUID format & grounding,
    unverified citations, and zero forbidden prose/score/star/Référence keys.
  - `export` refuses invalid outboxes, exports only human-approved items into
    a proposals JSON array (`proposals/lume-proposals-YYYYMMDD.json`), never
    writes into `data/` (`data/seed.json`, `data/statements/`, `data/editorial/`),
    and never runs git.
"""

from __future__ import annotations

import json
import pathlib
from datetime import datetime, timezone
from typing import Any, Optional

from .schema import is_valid_mbid, validate_outbox


def review_outbox(
    outbox_dir: pathlib.Path,
    *,
    date_str: Optional[str] = None,
) -> dict[str, Any]:
    """Validate an outbox directory and return a structured report."""
    records, errors = validate_outbox(outbox_dir, date_str=date_str)
    by_job: dict[str, int] = {}
    by_decision: dict[str, int] = {}
    for rec in records:
        job = rec.get("job", "unknown")
        by_job[job] = by_job.get(job, 0) + 1
        if job == "identity":
            dec = rec.get("decision", "unsure")
            by_decision[dec] = by_decision.get(dec, 0) + 1
    return {
        "ok": len(errors) == 0,
        "valid_records": len(records),
        "error_count": len(errors),
        "by_job": by_job,
        "identity_decisions": by_decision,
        "errors": errors,
        "records": records,
    }


def load_approved_targets(path: pathlib.Path) -> set[str]:
    """Load human-approved target IDs from a JSON file.

    Supported formats:
      - list of target strings: ["bach/brandenburg/1", ...]
      - dict of {target: "approve"|"accept"|true}
      - review-decisions/1 style: {"decisions": [{"target": ..., "decision": "accept"|"approve"}]}
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    approved: set[str] = set()
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str) and item.strip():
                approved.add(item.strip())
            elif isinstance(item, dict) and item.get("target"):
                if item.get("approved") is True or str(item.get("decision", "")).lower() in ("accept", "approve"):
                    approved.add(str(item["target"]))
        return approved
    if isinstance(data, dict):
        if isinstance(data.get("decisions"), list):
            for row in data["decisions"]:
                if not isinstance(row, dict) or not row.get("target"):
                    continue
                if str(row.get("decision", "")).lower() in ("accept", "approve"):
                    approved.add(str(row["target"]))
            return approved
        for k, v in data.items():
            if v is True or str(v).lower() in ("accept", "approve"):
                approved.add(str(k))
        return approved
    raise ValueError("approved file must be a JSON list or object")


def _to_repo_proposal(rec: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Convert one validated, approved outbox record into repo proposals format."""
    job = rec.get("job")
    target = rec.get("target")
    created = rec.get("created") or datetime.now(timezone.utc).isoformat()

    if job == "identity":
        mbid = rec.get("mbid")
        if rec.get("decision") != "accept" or not is_valid_mbid(mbid):
            return None
        return {
            "target": target,
            "kind": "identity",
            "payload": {
                "mbid": mbid,
                "mb_title": rec.get("mb_title") or "",
                "mb_first_release": rec.get("mb_first_release"),
                "auto_accept_eligible": False,
                "needs_human_review": True,
                "uncertain": True,
                "review_flags": [],
                "mb_url": f"https://musicbrainz.org/release-group/{mbid}",
                "lume_evidence": list(rec.get("evidence") or []),
                "lume_model": rec.get("model"),
            },
            "source": "MusicBrainz + lume_worker",
            "provenance": "draft",
            "created": created,
        }

    if job == "citations":
        return {
            "target": target,
            "kind": "citation_candidate",
            "payload": {
                "statement_ref": rec.get("statement_ref"),
                "candidates": list(rec.get("candidates") or []),
                "unverified": True,
                "needs_human_verification": True,
                "lume_model": rec.get("model"),
            },
            "source": "lume_worker",
            "provenance": "draft",
            "created": created,
        }

    if job == "triage":
        return {
            "target": target,
            "kind": "triage",
            "payload": {
                "triage_status": rec.get("triage_status"),
                "facts": dict(rec.get("facts") or {}),
                "evidence": list(rec.get("evidence") or []),
                "needs_human_review": True,
                "lume_model": rec.get("model"),
            },
            "source": "MusicBrainz + lume_worker",
            "provenance": "draft",
            "created": created,
        }

    return None


def _ensure_not_under_data(out_path: pathlib.Path, repo: pathlib.Path) -> None:
    """Hard fence: export may write proposals only, never under data/."""
    resolved = out_path.resolve()
    data_dir = (repo / "data").resolve()
    try:
        resolved.relative_to(data_dir)
    except ValueError:
        return
    raise ValueError(f"refusing to export into data/ layer: {resolved}")


def export_outbox(
    outbox_dir: pathlib.Path,
    repo: pathlib.Path,
    *,
    approved_path: Optional[pathlib.Path] = None,
    date_str: Optional[str] = None,
    out_path: Optional[pathlib.Path] = None,
) -> dict[str, Any]:
    """Validate outbox and export approved items into repo proposals JSON.

    Items are selected if either:
      - their `target` is listed in `approved_path`, OR
      - `approved_path` is None and the record carries `"human_approved": true`.
    """
    report = review_outbox(outbox_dir, date_str=date_str)
    if not report["ok"]:
        raise ValueError(
            f"outbox failed review ({report['error_count']} error(s)): "
            + "; ".join(report["errors"][:5])
        )

    approved_set = load_approved_targets(approved_path) if approved_path else None

    exported: list[dict[str, Any]] = []
    skipped_unapproved = 0
    skipped_not_exportable = 0

    for rec in report["records"]:
        target = str(rec.get("target") or "")
        if approved_set is not None:
            is_approved = target in approved_set
        else:
            is_approved = rec.get("human_approved") is True
        if not is_approved:
            skipped_unapproved += 1
            continue
        prop = _to_repo_proposal(rec)
        if prop is None:
            skipped_not_exportable += 1
            continue
        exported.append(prop)

    stamp = date_str.replace("-", "") if date_str else datetime.now(timezone.utc).strftime("%Y%m%d")
    dest = out_path if out_path is not None else (repo / "proposals" / f"lume-proposals-{stamp}.json")
    _ensure_not_under_data(dest, repo)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(exported, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    return {
        "out_path": str(dest),
        "exported": len(exported),
        "skipped_unapproved": skipped_unapproved,
        "skipped_not_exportable": skipped_not_exportable,
    }
