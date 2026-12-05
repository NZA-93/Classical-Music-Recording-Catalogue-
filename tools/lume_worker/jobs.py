"""Job loaders, LLM prompts, AGENTS.md safety guards, and preemption-safe runner."""

from __future__ import annotations

import json
import pathlib
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from . import OUTBOX_SCHEMA, VERSION
from .llm import LLMError, OpenAICompatClient, PreemptedError
from .musicbrainz import MusicBrainzClient
from .schema import (
    IDENTITY_DECISIONS,
    MAX_EVIDENCE_ITEM_CHARS,
    MAX_SNIPPET_CHARS,
    TRIAGE_STATUSES,
    VALID_JOBS,
    is_valid_mbid,
    is_valid_url,
    strip_forbidden_keys,
)
from .state import OutboxWriter

_PROPOSALS_RE = re.compile(r"^proposals-(\d{8})\.json$")
WRONG_WORK_PREFIX = "wrong work:"


def _latest_proposals_in(repo: pathlib.Path) -> Optional[pathlib.Path]:
    pdir = repo / "proposals"
    if not pdir.is_dir():
        return None
    dated: list[tuple[str, pathlib.Path]] = []
    for path in pdir.glob("proposals-*.json"):
        m = _PROPOSALS_RE.match(path.name)
        if m and path.is_file():
            dated.append((m.group(1), path))
    if not dated:
        return None
    dated.sort(key=lambda item: (item[0], item[1].name))
    return dated[-1][1]


def _load_json(path: pathlib.Path, default: Any) -> Any:
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _index_seed(seed: dict[str, Any]) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    out: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for work in seed.get("works") or []:
        for cand in work.get("candidates") or []:
            cid = cand.get("id")
            if cid:
                out[cid] = (work, cand)
    return out


# ------------------------------------------------------------------ job loaders

def load_identity_items(repo: pathlib.Path) -> list[dict[str, Any]]:
    """Pending identity proposals joined with seed metadata."""
    seed = _load_json(repo / "data" / "seed.json", {"works": []})
    seed_idx = _index_seed(seed)
    prop_path = _latest_proposals_in(repo)
    proposals = _load_json(prop_path, []) if prop_path else []
    if not isinstance(proposals, list):
        proposals = []

    by_target: dict[str, dict[str, Any]] = {}
    for prop in proposals:
        if isinstance(prop, dict) and prop.get("kind") == "identity" and prop.get("target"):
            by_target[str(prop["target"])] = prop

    decisions_doc = _load_json(repo / "proposals" / "review-decisions.json", None)
    pending_targets: list[str] = []
    if isinstance(decisions_doc, dict) and isinstance(decisions_doc.get("decisions"), list):
        for row in decisions_doc["decisions"]:
            if not isinstance(row, dict):
                continue
            if (row.get("kind") or "identity") != "identity":
                continue
            if row.get("decision") == "pending" and row.get("target") in by_target:
                pending_targets.append(str(row["target"]))
    else:
        pending_targets = sorted(by_target.keys())

    items: list[dict[str, Any]] = []
    for target in pending_targets:
        prop = by_target[target]
        work, cand = seed_idx.get(target, ({}, {}))
        items.append({
            "item_id": target,
            "target": target,
            "proposal": prop,
            "work": work,
            "candidate": cand,
        })
    return items


def load_citation_items(repo: pathlib.Path) -> list[dict[str, Any]]:
    """Uncited statements (missing locator or provenance != 'cited')."""
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()

    def add_stmt(
        *,
        recording: str,
        axis: str,
        source: str,
        provenance: str,
        edition: Optional[str],
        work_title: str = "",
        recording_label: str = "",
    ) -> None:
        key = (recording, axis, edition or "", source)
        if key in seen:
            return
        seen.add(key)
        item_id = f"{recording}|{axis}|{edition or '-'}|{source}"
        items.append({
            "item_id": item_id,
            "target": recording,
            "statement_ref": {
                "recording": recording,
                "axis": axis,
                "edition": edition,
                "source": source,
                "existing_provenance": provenance,
            },
            "work_title": work_title,
            "recording_label": recording_label,
        })

    # 1) data/statements/**/*.json
    stmt_dir = repo / "data" / "statements"
    if stmt_dir.is_dir():
        for path in sorted(stmt_dir.rglob("*.json")):
            if path.name.startswith("_"):
                continue
            raw = _load_json(path, [])
            if not isinstance(raw, list):
                continue
            for st in raw:
                if not isinstance(st, dict):
                    continue
                locator = st.get("locator")
                prov = st.get("provenance") or ("cited" if locator else "attributed")
                if locator and prov == "cited":
                    continue
                rec = str(st.get("recording") or "").strip()
                if not rec:
                    continue
                add_stmt(
                    recording=rec,
                    axis=str(st.get("axis") or "interpretation"),
                    source=str(st.get("source") or ""),
                    provenance=str(prov),
                    edition=st.get("edition"),
                )

    # 2) build/catalogue.json uncited statements (covers recordings not yet migrated)
    cat = _load_json(repo / "build" / "catalogue.json", {"works": []})
    for work in cat.get("works") or []:
        wtitle = f"{work.get('composer', '')} — {work.get('title', '')}".strip(" —")
        for rec in work.get("recordings") or []:
            rid = str(rec.get("id") or "")
            if not rid:
                continue
            rlabel = " / ".join(
                p for p in (rec.get("director"), rec.get("ensemble"), rec.get("soloists"), rec.get("published"))
                if p
            )
            for st in rec.get("sources") or []:
                if not isinstance(st, dict):
                    continue
                if st.get("locator") and st.get("provenance") == "cited":
                    continue
                add_stmt(
                    recording=rid,
                    axis="interpretation",
                    source=str(st.get("source") or ""),
                    provenance=str(st.get("provenance") or "attributed"),
                    edition=None,
                    work_title=wtitle,
                    recording_label=rlabel,
                )
            for ed in rec.get("editions") or []:
                ed_id = ed.get("id")
                for st in ed.get("sources") or []:
                    if not isinstance(st, dict):
                        continue
                    if st.get("locator") and st.get("provenance") == "cited":
                        continue
                    add_stmt(
                        recording=rid,
                        axis="sound",
                        source=str(st.get("source") or ""),
                        provenance=str(st.get("provenance") or "attributed"),
                        edition=ed_id,
                        work_title=wtitle,
                        recording_label=rlabel,
                    )

    return items


def load_triage_items(repo: pathlib.Path) -> list[dict[str, Any]]:
    """New seed candidates without an MBID and without an existing identity proposal."""
    seed = _load_json(repo / "data" / "seed.json", {"works": []})
    prop_path = _latest_proposals_in(repo)
    proposals = _load_json(prop_path, []) if prop_path else []
    proposed_ids = {
        str(p.get("target"))
        for p in (proposals if isinstance(proposals, list) else [])
        if isinstance(p, dict) and p.get("kind") == "identity" and p.get("target")
    }

    items: list[dict[str, Any]] = []
    for work in seed.get("works") or []:
        for cand in work.get("candidates") or []:
            cid = cand.get("id")
            if not cid or cand.get("mbid") or cid in proposed_ids:
                continue
            items.append({
                "item_id": str(cid),
                "target": str(cid),
                "work": work,
                "candidate": cand,
            })
    return items


# ------------------------------------------------------------------ job runners

_IDENTITY_SYSTEM = (
    "You are a factual discographic identity checker for a classical music catalogue. "
    "You ONLY match MusicBrainz release-groups using supplied factual evidence "
    "(performers, work title, year, label, catalogue number). "
    "RULES: "
    "1. NEVER invent an MBID. Only pick an mbid verbatim from candidate_release_groups, or null. "
    "2. Default to decision='unsure' whenever evidence is incomplete, ambiguous, or conflicting. "
    "3. Return 'accept' ONLY when performers, work, year, and label/catno clearly match one candidate. "
    "4. Return 'reject' when the proposed release-group is clearly the wrong work, wrong performers, or a compilation/sampler. "
    "5. NEVER output scores, stars, Référence, ratings, verdicts, or review prose. "
    "Return strictly one JSON object: "
    '{"decision": "accept"|"reject"|"unsure", "mbid": "<uuid or null>", "evidence": ["short factual check", ...]}.'
)

_CITATIONS_SYSTEM = (
    "You are a factual bibliographic pointer assistant for a classical music catalogue. "
    "For an uncited statement, propose candidate public reference URLs and short quoted snippets "
    "that a human editor can verify. "
    "RULES: "
    "1. Mark every candidate unverified=true. "
    "2. Include ONLY real-looking http(s) URLs and short snippets (under 250 characters). "
    "3. If you do not know a concrete verifiable URL, return an empty candidates list []. "
    "4. NEVER output scores, stars, Référence, ratings, verdicts, or editorial prose. "
    "Return strictly one JSON object: "
    '{"candidates": [{"source": "<publication>", "url": "https://...", "quoted_snippet": "<short quote>", "unverified": true}]}.'
)

_TRIAGE_SYSTEM = (
    "You are a factual harvest-triage assistant for new classical recording seed candidates. "
    "Assess only factual completeness and MusicBrainz searchability (never musical or sonic quality). "
    "RULES: "
    "1. NEVER invent an MBID. suggested_mbid MUST come verbatim from mb_candidates or be null. "
    "2. Choose triage_status from: ready, needs_disambiguation, incomplete_seed, unsure. "
    "3. NEVER output scores, stars, Référence, ratings, verdicts, or review prose. "
    "Return strictly one JSON object: "
    '{"triage_status": "ready"|"needs_disambiguation"|"incomplete_seed"|"unsure", '
    '"suggested_mbid": "<uuid or null>", '
    '"search_query": "<recommended MusicBrainz query>", '
    '"evidence": ["short factual note", ...]}.'
)


def _clean_evidence(raw: Any, fallback: str) -> list[str]:
    out: list[str] = []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str) and entry.strip():
                out.append(entry.strip()[:MAX_EVIDENCE_ITEM_CHARS])
            elif isinstance(entry, dict) and entry:
                s = "; ".join(f"{k}: {v}" for k, v in entry.items() if v not in (None, ""))
                if s:
                    out.append(s[:MAX_EVIDENCE_ITEM_CHARS])
    if not out:
        out.append(fallback[:MAX_EVIDENCE_ITEM_CHARS])
    return out


def run_identity_item(
    item: dict[str, Any],
    llm: OpenAICompatClient,
    mb: MusicBrainzClient,
    *,
    now_iso: str,
) -> dict[str, Any]:
    target = item["target"]
    prop = item["proposal"]
    payload = prop.get("payload") or {}
    work = item.get("work") or {}
    cand = item.get("candidate") or {}
    seed_block = payload.get("seed") or {
        "work": f"{work.get('composer', '')} — {work.get('title', '')}".strip(" —"),
        "director": cand.get("director", ""),
        "ensemble": cand.get("ensemble", ""),
        "soloists": cand.get("soloists", ""),
        "label": cand.get("label", ""),
        "year": cand.get("year", ""),
    }

    work_title = work.get("title") or str(seed_block.get("work", "")).split("—")[-1].strip()
    artist = (
        cand.get("director")
        or seed_block.get("director")
        or cand.get("soloists")
        or seed_block.get("soloists")
        or cand.get("ensemble")
        or seed_block.get("ensemble")
        or ""
    )

    # Gather grounded MusicBrainz candidates (1 req/s, cached).
    mb_candidates: dict[str, dict[str, Any]] = {}
    proposed_mbid = payload.get("mbid")
    if is_valid_mbid(proposed_mbid):
        looked = mb.lookup_release_group(proposed_mbid)
        if looked and is_valid_mbid(looked.get("mbid")):
            looked["releases"] = mb.lookup_releases(proposed_mbid, limit=5)
            mb_candidates[proposed_mbid] = looked

    for group in mb.search_release_groups(work_title, artist, limit=5):
        gid = group.get("mbid")
        if is_valid_mbid(gid) and gid not in mb_candidates:
            if len(mb_candidates) < 3:
                group["releases"] = mb.lookup_releases(gid, limit=5)
            mb_candidates[gid] = group

    allowed_mbids = sorted(mb_candidates.keys())
    existing_flags = list(payload.get("review_flags") or [])
    has_wrong_work = any(str(f).startswith(WRONG_WORK_PREFIX) for f in existing_flags)

    user_payload = {
        "target": target,
        "seed": seed_block,
        "work_catalogue": work.get("catalogue") or "",
        "existing_proposal": {
            "mbid": proposed_mbid,
            "mb_title": payload.get("mb_title"),
            "mb_first_release": payload.get("mb_first_release"),
            "match_score": payload.get("match_score"),
            "review_flags": existing_flags,
        },
        "candidate_release_groups": list(mb_candidates.values()),
    }

    raw_reply = strip_forbidden_keys(
        llm.chat_json(_IDENTITY_SYSTEM, json.dumps(user_payload, ensure_ascii=False))
    )

    decision = str(raw_reply.get("decision") or "unsure").strip().lower()
    if decision not in IDENTITY_DECISIONS:
        decision = "unsure"

    picked = raw_reply.get("mbid")
    if isinstance(picked, str):
        picked = picked.strip().lower() or None
    else:
        picked = None

    evidence = _clean_evidence(
        raw_reply.get("evidence"),
        "Insufficient evidence from MusicBrainz lookup; defaulted to unsure.",
    )

    # Hard guard: NEVER invent an MBID. Must be a valid UUID returned by MB API.
    if picked is not None and (not is_valid_mbid(picked) or picked not in mb_candidates):
        evidence.append(
            "guard: rejected ungrounded or malformed MBID not present in MusicBrainz results"
        )
        picked = None
        decision = "unsure"

    if decision == "accept" and not picked:
        evidence.append("guard: accept requires a grounded MBID; downgraded to unsure")
        decision = "unsure"

    if has_wrong_work and decision == "accept":
        evidence.append("guard: wrong-work flag blocks accept; downgraded to reject")
        decision = "reject"

    chosen_meta = mb_candidates.get(picked, {}) if picked else {}

    return {
        "schema": OUTBOX_SCHEMA,
        "job": "identity",
        "target": target,
        "created": now_iso,
        "model": llm.model,
        "decision": decision,
        "mbid": picked,
        "mb_title": chosen_meta.get("title") or payload.get("mb_title"),
        "mb_first_release": chosen_meta.get("first_release_date") or payload.get("mb_first_release"),
        "candidate_mbids": allowed_mbids,
        "evidence": evidence,
        "unverified": True,
    }


def run_citation_item(
    item: dict[str, Any],
    llm: OpenAICompatClient,
    *,
    now_iso: str,
) -> dict[str, Any]:
    stmt_ref = item["statement_ref"]
    user_payload = {
        "recording": item["target"],
        "work": item.get("work_title") or "",
        "recording_label": item.get("recording_label") or "",
        "statement": stmt_ref,
    }
    raw_reply = strip_forbidden_keys(
        llm.chat_json(_CITATIONS_SYSTEM, json.dumps(user_payload, ensure_ascii=False))
    )

    candidates: list[dict[str, Any]] = []
    for row in raw_reply.get("candidates") or []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        source = str(row.get("source") or stmt_ref.get("source") or "").strip()
        snippet = str(row.get("quoted_snippet") or "").strip()
        if not (is_valid_url(url) and source and snippet):
            continue
        candidates.append({
            "source": source,
            "url": url,
            "quoted_snippet": snippet[:MAX_SNIPPET_CHARS],
            "unverified": True,
        })

    return {
        "schema": OUTBOX_SCHEMA,
        "job": "citations",
        "target": item["target"],
        "created": now_iso,
        "model": llm.model,
        "status": "unverified",
        "unverified": True,
        "statement_ref": stmt_ref,
        "candidates": candidates,
    }


def run_triage_item(
    item: dict[str, Any],
    llm: OpenAICompatClient,
    mb: MusicBrainzClient,
    *,
    now_iso: str,
) -> dict[str, Any]:
    target = item["target"]
    work = item.get("work") or {}
    cand = item.get("candidate") or {}
    work_title = work.get("title") or ""
    artist = cand.get("director") or cand.get("soloists") or cand.get("ensemble") or ""

    mb_results = mb.search_release_groups(work_title, artist, limit=5)
    mb_by_id = {
        g["mbid"]: g for g in mb_results if is_valid_mbid(g.get("mbid"))
    }
    allowed_mbids = sorted(mb_by_id.keys())

    user_payload = {
        "target": target,
        "work": {
            "id": work.get("id"),
            "composer": work.get("composer"),
            "title": work_title,
            "catalogue": work.get("catalogue"),
        },
        "candidate": {
            "soloists": cand.get("soloists") or "",
            "director": cand.get("director") or "",
            "ensemble": cand.get("ensemble") or "",
            "label": cand.get("label") or "",
            "year": cand.get("year") or "",
        },
        "mb_candidates": mb_results,
    }

    raw_reply = strip_forbidden_keys(
        llm.chat_json(_TRIAGE_SYSTEM, json.dumps(user_payload, ensure_ascii=False))
    )

    status = str(raw_reply.get("triage_status") or "unsure").strip().lower()
    if status not in TRIAGE_STATUSES:
        status = "unsure"

    suggested = raw_reply.get("suggested_mbid")
    if isinstance(suggested, str):
        suggested = suggested.strip().lower() or None
    else:
        suggested = None

    evidence = _clean_evidence(
        raw_reply.get("evidence"),
        f"MusicBrainz returned {len(mb_by_id)} release-group candidate(s) for factual triage.",
    )
    if suggested is not None and (not is_valid_mbid(suggested) or suggested not in mb_by_id):
        evidence.append("guard: dropped ungrounded suggested_mbid not present in MusicBrainz results")
        suggested = None

    search_query = str(raw_reply.get("search_query") or "").strip()
    if not search_query:
        search_query = f'{work_title} AND artist:"{artist}"' if artist else work_title

    return {
        "schema": OUTBOX_SCHEMA,
        "job": "triage",
        "target": target,
        "created": now_iso,
        "model": llm.model,
        "triage_status": status,
        "candidate_mbids": allowed_mbids,
        "facts": {
            "composer": work.get("composer") or "",
            "work_title": work_title,
            "catalogue": work.get("catalogue") or "",
            "director": cand.get("director") or "",
            "ensemble": cand.get("ensemble") or "",
            "soloists": cand.get("soloists") or "",
            "label": cand.get("label") or "",
            "year": str(cand.get("year") or ""),
            "search_query": search_query,
            "mb_candidate_count": len(mb_by_id),
            "suggested_mbid": suggested,
        },
        "evidence": evidence,
        "unverified": True,
    }


# ------------------------------------------------------------------ orchestrator

@dataclass
class RunConfig:
    repo: pathlib.Path
    outbox: pathlib.Path
    jobs: tuple[str, ...] = ("identity", "citations", "triage")
    deadline: Optional[datetime] = None
    max_items: Optional[int] = None
    base_backoff: float = 5.0
    max_backoff: float = 60.0


def run_worker(
    config: RunConfig,
    llm: OpenAICompatClient,
    mb: MusicBrainzClient,
    *,
    now_fn: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Execute queued jobs until completion, max_items, or deadline.

    Preemption (HTTP 503 / Retry-After / closed connection) always backs off and
    retries the exact same item — never skipping and never recording it as failed.
    """
    writer = OutboxWriter(config.outbox, now_fn=now_fn)
    started = now_fn()
    run_day = started

    work_queue: list[tuple[str, dict[str, Any]]] = []
    for job in config.jobs:
        if job not in VALID_JOBS:
            raise ValueError(f"unknown job: {job}")
        if job == "identity":
            for it in load_identity_items(config.repo):
                work_queue.append(("identity", it))
        elif job == "citations":
            for it in load_citation_items(config.repo):
                work_queue.append(("citations", it))
        elif job == "triage":
            for it in load_triage_items(config.repo):
                work_queue.append(("triage", it))

    counts_by_job = {j: 0 for j in sorted(VALID_JOBS)}
    counts_by_decision = {"accept": 0, "reject": 0, "unsure": 0}
    processed = 0
    skipped_resumed = 0
    preemptions = 0
    errors = 0
    error_details: list[dict[str, str]] = []
    stopped_reason = "completed"
    consecutive_preemptions = 0

    try:
        for job, item in work_queue:
            iid = str(item["item_id"])
            if writer.state.is_done(job, iid):
                skipped_resumed += 1
                continue
            if config.max_items is not None and processed >= config.max_items:
                stopped_reason = "max_items"
                break

            # Retry loop for the same item on preemption (never skip).
            while True:
                now = now_fn()
                if config.deadline is not None and now >= config.deadline:
                    stopped_reason = "deadline"
                    break

                now_iso = now.astimezone(timezone.utc).isoformat()
                try:
                    if job == "identity":
                        record = run_identity_item(item, llm, mb, now_iso=now_iso)
                    elif job == "citations":
                        record = run_citation_item(item, llm, now_iso=now_iso)
                    else:
                        record = run_triage_item(item, llm, mb, now_iso=now_iso)
                except PreemptedError as exc:
                    preemptions += 1
                    consecutive_preemptions += 1
                    wait = (
                        exc.retry_after
                        if exc.retry_after is not None
                        else min(
                            config.base_backoff * (2 ** (consecutive_preemptions - 1)),
                            config.max_backoff,
                        )
                    )
                    if (
                        config.deadline is not None
                        and now_fn() + timedelta(seconds=wait) >= config.deadline
                    ):
                        stopped_reason = "deadline"
                        break
                    sleep_fn(wait)
                    continue
                except LLMError as exc:
                    errors += 1
                    if len(error_details) < 50:
                        error_details.append({
                            "job": job,
                            "item_id": iid,
                            "error": str(exc)[:300],
                        })
                    break

                # Success: append JSONL and checkpoint state.
                consecutive_preemptions = 0
                out_path = writer.append_record(job, record, dt=now_fn())
                writer.state.mark_done(
                    job,
                    iid,
                    outbox_file=out_path.name,
                    at=now_iso,
                )
                processed += 1
                counts_by_job[job] = counts_by_job.get(job, 0) + 1
                if job == "identity":
                    dec = record.get("decision", "unsure")
                    counts_by_decision[dec] = counts_by_decision.get(dec, 0) + 1
                break

            if stopped_reason == "deadline":
                break
    except KeyboardInterrupt:
        stopped_reason = "interrupted"

    finished = now_fn()
    duration = max(0.0, (finished - started).total_seconds())
    summary = {
        "schema": "lume-summary/1",
        "worker_version": VERSION,
        "date": run_day.strftime("%Y-%m-%d"),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": round(duration, 3),
        "stopped_reason": stopped_reason,
        "api_base": llm.api_base,
        "model": llm.model,
        "counts": {
            "processed": processed,
            "resumed_already_done": skipped_resumed,
            "by_job": counts_by_job,
            "identity_decisions": counts_by_decision,
        },
        "preemptions": preemptions,
        "errors": errors,
        "error_details": error_details,
        "musicbrainz": {
            "network_calls": mb.network_calls,
            "cache_hits": mb.cache_hits,
        },
    }
    writer.write_summary(summary, dt=run_day)
    return summary
