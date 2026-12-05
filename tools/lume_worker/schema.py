"""Schema definitions and AGENTS.md / EDITORIAL_SPEC validators for outbox JSONL.

Hard invariants enforced on every record:
  - No scores, stars, Référence flags, Morningstar matrices, or editorial prose.
  - Every MBID is a canonical lowercase UUID and grounded in MusicBrainz results.
  - Citation proposals are strictly marked `unverified: true` (never `cited`).
  - Harvest triage records carry facts only.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any, Iterable

from . import OUTBOX_SCHEMA

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
URL_RE = re.compile(r"^https?://\S+$", re.I)

VALID_JOBS = frozenset({"identity", "citations", "triage"})
IDENTITY_DECISIONS = frozenset({"accept", "reject", "unsure"})
TRIAGE_STATUSES = frozenset({"ready", "needs_disambiguation", "incomplete_seed", "unsure"})

# Forbidden keys anywhere in an outbox record: agents never author verdicts,
# scores, stars, Référence flags, matrices, or editorial prose.
FORBIDDEN_KEYS = frozenset({
    "stars",
    "star",
    "reference",
    "référence",
    "score",
    "scores",
    "rating",
    "ratings",
    "verdict",
    "matrix",
    "overall",
    "text",
    "prose",
    "editorial",
    "review",
    "review_text",
    "characterisation",
    "characterization",
    "assessment",
    "interpretation_score",
    "sound_score",
})

MAX_SNIPPET_CHARS = 300
MAX_EVIDENCE_ITEM_CHARS = 300


def is_valid_mbid(value: Any) -> bool:
    """True iff value is a canonical lowercase MusicBrainz UUID."""
    return isinstance(value, str) and bool(UUID_RE.match(value))


def is_valid_url(value: Any) -> bool:
    return isinstance(value, str) and bool(URL_RE.match(value.strip()))


def find_forbidden_keys(obj: Any, path: str = "$") -> Iterable[str]:
    """Yield dotted paths for any forbidden verdict/prose key in obj."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            here = f"{path}.{key}"
            if str(key).strip().lower() in FORBIDDEN_KEYS:
                yield here
            yield from find_forbidden_keys(value, here)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            yield from find_forbidden_keys(item, f"{path}[{idx}]")


def strip_forbidden_keys(obj: Any) -> Any:
    """Recursively drop forbidden verdict/prose keys from untrusted LLM JSON."""
    if isinstance(obj, dict):
        return {
            k: strip_forbidden_keys(v)
            for k, v in obj.items()
            if str(k).strip().lower() not in FORBIDDEN_KEYS
        }
    if isinstance(obj, list):
        return [strip_forbidden_keys(v) for v in obj]
    return obj


def _validate_evidence(evidence: Any, prefix: str) -> list[str]:
    errs: list[str] = []
    if not isinstance(evidence, list) or not evidence:
        return [f"{prefix}: `evidence` must be a non-empty list"]
    for idx, item in enumerate(evidence):
        if isinstance(item, str):
            if not item.strip():
                errs.append(f"{prefix}: evidence[{idx}] is empty")
            elif len(item) > MAX_EVIDENCE_ITEM_CHARS:
                errs.append(
                    f"{prefix}: evidence[{idx}] exceeds {MAX_EVIDENCE_ITEM_CHARS} chars"
                )
        elif isinstance(item, dict):
            if not item:
                errs.append(f"{prefix}: evidence[{idx}] is empty object")
        else:
            errs.append(f"{prefix}: evidence[{idx}] must be string or object")
    return errs


def validate_record(record: Any, prefix: str = "record") -> list[str]:
    """Validate one outbox JSONL object. Returns a list of error messages."""
    errs: list[str] = []
    if not isinstance(record, dict):
        return [f"{prefix}: record must be a JSON object"]

    for hit in find_forbidden_keys(record):
        errs.append(f"{prefix}: forbidden verdict/prose key `{hit}`")

    if record.get("schema") != OUTBOX_SCHEMA:
        errs.append(f"{prefix}: `schema` must be `{OUTBOX_SCHEMA}`")

    job = record.get("job")
    if job not in VALID_JOBS:
        errs.append(f"{prefix}: `job` must be one of {sorted(VALID_JOBS)}")
        return errs

    target = record.get("target")
    if not isinstance(target, str) or not target.strip():
        errs.append(f"{prefix}: missing non-empty `target`")

    if not isinstance(record.get("created"), str) or not record["created"].strip():
        errs.append(f"{prefix}: missing `created` timestamp")

    if not isinstance(record.get("model"), str) or not record["model"].strip():
        errs.append(f"{prefix}: missing `model`")

    if job == "identity":
        decision = record.get("decision")
        if decision not in IDENTITY_DECISIONS:
            errs.append(
                f"{prefix}: identity `decision` must be one of {sorted(IDENTITY_DECISIONS)}"
            )
        mbid = record.get("mbid")
        if mbid is not None and not is_valid_mbid(mbid):
            errs.append(f"{prefix}: invalid MBID format `{mbid}`")
        if decision == "accept" and not is_valid_mbid(mbid):
            errs.append(f"{prefix}: identity `accept` requires a valid MBID")

        cand_mbids = record.get("candidate_mbids")
        if cand_mbids is not None:
            if not isinstance(cand_mbids, list):
                errs.append(f"{prefix}: `candidate_mbids` must be a list")
            else:
                for cm in cand_mbids:
                    if not is_valid_mbid(cm):
                        errs.append(f"{prefix}: invalid MBID in candidate_mbids `{cm}`")
                if mbid is not None and is_valid_mbid(mbid) and mbid not in cand_mbids:
                    errs.append(
                        f"{prefix}: `mbid` {mbid} is not grounded in `candidate_mbids`"
                    )

        errs.extend(_validate_evidence(record.get("evidence"), prefix))

    elif job == "citations":
        if record.get("unverified") is not True:
            errs.append(f"{prefix}: citations record must set `unverified: true`")
        if record.get("status") != "unverified":
            errs.append(f"{prefix}: citations record must set `status: 'unverified'`")
        stmt_ref = record.get("statement_ref")
        if not isinstance(stmt_ref, dict) or not stmt_ref.get("recording"):
            errs.append(f"{prefix}: missing `statement_ref.recording`")
        cands = record.get("candidates")
        if not isinstance(cands, list):
            errs.append(f"{prefix}: citations `candidates` must be a list")
        else:
            for idx, item in enumerate(cands):
                cpath = f"{prefix}.candidates[{idx}]"
                if not isinstance(item, dict):
                    errs.append(f"{cpath}: must be an object")
                    continue
                if item.get("unverified") is not True:
                    errs.append(f"{cpath}: must set `unverified: true`")
                if not is_valid_url(item.get("url")):
                    errs.append(f"{cpath}: `url` must be a valid http(s) URL")
                snippet = item.get("quoted_snippet")
                if not isinstance(snippet, str) or not snippet.strip():
                    errs.append(f"{cpath}: missing non-empty `quoted_snippet`")
                elif len(snippet) > MAX_SNIPPET_CHARS:
                    errs.append(
                        f"{cpath}: `quoted_snippet` exceeds {MAX_SNIPPET_CHARS} chars"
                    )
                if not isinstance(item.get("source"), str) or not item["source"].strip():
                    errs.append(f"{cpath}: missing `source`")

    elif job == "triage":
        status = record.get("triage_status")
        if status not in TRIAGE_STATUSES:
            errs.append(
                f"{prefix}: `triage_status` must be one of {sorted(TRIAGE_STATUSES)}"
            )
        facts = record.get("facts")
        if not isinstance(facts, dict):
            errs.append(f"{prefix}: triage `facts` must be an object")
        else:
            suggested = facts.get("suggested_mbid")
            if suggested is not None and not is_valid_mbid(suggested):
                errs.append(f"{prefix}: invalid `facts.suggested_mbid` `{suggested}`")
            cand_mbids = record.get("candidate_mbids")
            if (
                suggested is not None
                and isinstance(cand_mbids, list)
                and suggested not in cand_mbids
            ):
                errs.append(
                    f"{prefix}: `facts.suggested_mbid` {suggested} not in `candidate_mbids`"
                )
        errs.extend(_validate_evidence(record.get("evidence"), prefix))

    return errs


def iter_outbox_jsonl(
    outbox_dir: pathlib.Path,
    date_str: str | None = None,
) -> list[pathlib.Path]:
    """Return sorted JSONL files in outbox_dir (optionally scoped to YYYY-MM-DD)."""
    if date_str:
        target = outbox_dir / date_str
        if not target.is_dir():
            return []
        return sorted(p for p in target.glob("*.jsonl") if p.is_file())
    if not outbox_dir.is_dir():
        return []
    files: list[pathlib.Path] = []
    # Support both <outbox>/YYYY-MM-DD/*.jsonl and direct <outbox>/*.jsonl.
    for path in sorted(outbox_dir.rglob("*.jsonl")):
        if path.is_file() and "cache" not in path.parts:
            files.append(path)
    return files


def validate_outbox(
    outbox_dir: pathlib.Path,
    date_str: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate all JSONL records in an outbox directory.

    Returns (records, errors).
    """
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    files = iter_outbox_jsonl(outbox_dir, date_str=date_str)
    for path in files:
        rel = path.relative_to(outbox_dir).as_posix()
        with open(path, encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, 1):
                line = raw.strip()
                if not line:
                    continue
                prefix = f"{rel}:{lineno}"
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    errors.append(f"{prefix}: invalid JSON ({exc})")
                    continue
                rec_errs = validate_record(obj, prefix=prefix)
                if rec_errs:
                    errors.extend(rec_errs)
                else:
                    records.append(obj)
    return records, errors
