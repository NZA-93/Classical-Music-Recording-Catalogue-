"""Nightly LuX pipeline: MBID grounding, SearXNG+HTTP verification, Guide des disques drafting, digest & PR."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from . import DEFAULT_FAST_MODEL, DEFAULT_THINK_MODEL, VERSION
from .llm import LLMError, LuXClient, PreemptedError
from .musicbrainz import MusicBrainzClient
from .search import SearchVerifier, domain_of, infer_kind

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def parse_deadline(until: Optional[str], *, now: Optional[datetime] = None) -> Optional[datetime]:
    if not until:
        return None
    raw = until.strip()
    ref = now or datetime.now().astimezone()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            t = datetime.strptime(raw, fmt).time()
            cand = ref.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
            if cand <= ref:
                cand += timedelta(days=1)
            return cand
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ref.tzinfo)
        return dt
    except ValueError as exc:
        raise ValueError(f"invalid --until '{until}' (expected HH:MM or ISO-8601)") from exc


def _check_digit_ok(code: Any) -> bool:
    if not isinstance(code, str):
        return False
    digits_str = "".join(c for c in code if c.isdigit())
    if len(digits_str) not in (12, 13):
        return False
    digits = [int(d) for d in digits_str]
    body, check = digits[:-1], digits[-1]
    weights = [1 if i % 2 == 0 else 3 for i in range(12)] if len(digits_str) == 13 else [3 if i % 2 == 0 else 1 for i in range(11)]
    return (10 - sum(d * w for d, w in zip(body, weights)) % 10) % 10 == check


def _is_uuid(val: Any) -> bool:
    return isinstance(val, str) and bool(UUID_RE.match(val.strip().lower()))


class WorkerState:
    """Resumable JSON checkpoint state under <state_dir>/state.json."""

    def __init__(self, path: pathlib.Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data: dict[str, Any] = {"identities": {}, "works": {}}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data["identities"] = dict(loaded.get("identities") or {})
                    self.data["works"] = dict(loaded.get("works") or {})
            except Exception:
                pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)


@dataclass
class RunConfig:
    repo: pathlib.Path
    state_dir: pathlib.Path
    fast_model: str = DEFAULT_FAST_MODEL
    think_model: str = DEFAULT_THINK_MODEL
    deadline: Optional[datetime] = None
    max_identities: int = 40
    max_works: int = 4
    publish_pr: bool = False
    dry_run: bool = False
    base_backoff: float = 5.0
    max_backoff: float = 60.0
    python_bin: str = sys.executable


# ------------------------------------------------------------------ prompts

_IDENTITY_SYSTEM = (
    "You are a classical music discographer. Match the seed candidate against MusicBrainz release-groups.\n"
    "RULES:\n"
    "1. Pick an `mbid` ONLY verbatim from `mb_candidates`, or null.\n"
    "2. Return `decision`: 'accept' ONLY when work, performers/conductor, and year/label match cleanly and it is NOT a compilation/sampler.\n"
    "3. Return 'reject' for clear compilations, samplers, or wrong works.\n"
    "4. Return 'unsure' whenever evidence is weak or ambiguous.\n"
    'Return ONLY JSON: {"decision": "accept"|"reject"|"unsure", "mbid": "<uuid or null>", "reason": "<short factual reason>"}'
)

_SHORTLIST_SYSTEM = (
    "You are selecting 3 to 5 historical and meaningful recordings of a classical work for a Guide des disques.\n"
    "RULES:\n"
    "1. Choose ONLY `id` strings verbatim from `candidates`.\n"
    "2. Aim for stylistic diversity across eras (landmark historic, period/HIP, modern studio/live).\n"
    'Return ONLY JSON: {"selected_ids": ["...", ...]}'
)

_DRAFT_SYSTEM = (
    "You are a classical music critic writing in the spirit of the Dictionnaire des disques Diapason.\n"
    "RULES:\n"
    "1. Write 70–130 words of crisp, comparative prose (`text`) contrasting this recording against `siblings`.\n"
    "2. Separate `interpretation` (1–5, performance) from `sound` (1–5, transfer/recording).\n"
    "3. `stars` is 1, 2, or 3; set `reference`: true ONLY if this is a premier benchmark for the work.\n"
    "4. NEVER copy or quote review prose. Use ONLY your own original words and zero quotation runs of 8+ words.\n"
    "5. Every `url` in `ledger` MUST come verbatim from `verified_sources` (or omit ledger if none).\n"
    "Return ONLY JSON:\n"
    '{"stars": 1|2|3, "reference": true|false, "compared_with": ["sibling_id"], '
    '"text": "...", "interpretation": 1..5, "sound": 1..5, '
    '"ledger": [{"axis": "interpretation"|"sound", "tier": "A"|"B"|"C", "title": "...", "url": "https://...", "note": "<=180 chars"}]}'
)


def _call_with_preemption(
    fn: Callable[[], dict[str, Any]],
    *,
    deadline: Optional[datetime],
    base_backoff: float,
    max_backoff: float,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
    counters: dict[str, int],
) -> Optional[dict[str, Any]]:
    attempt = 0
    while True:
        if deadline is not None and now_fn() >= deadline:
            return None
        try:
            return fn()
        except PreemptedError as exc:
            counters["preemptions"] = counters.get("preemptions", 0) + 1
            attempt += 1
            wait = exc.retry_after if exc.retry_after is not None else min(base_backoff * (2 ** (attempt - 1)), max_backoff)
            if deadline is not None and now_fn() + timedelta(seconds=wait) >= deadline:
                return None
            sleep_fn(wait)


def _has_any_mbid(cand: dict[str, Any]) -> bool:
    if _is_uuid(cand.get("mbid")):
        return True
    for ed in cand.get("editions") or []:
        if isinstance(ed, dict) and (_is_uuid(ed.get("mbid")) or _is_uuid(ed.get("release_group_mbid"))):
            return True
    return False


def _pick_best_edition(releases: list[dict[str, Any]], rg_mbid: str, mb: MusicBrainzClient) -> Optional[dict[str, Any]]:
    if not releases:
        return None
    for rel in releases:
        rmbid = rel.get("mbid")
        if not _is_uuid(rmbid):
            continue
        ed: dict[str, Any] = {
            "id": f"mb_{rmbid[:8]}",
            "label": rel.get("label") or "",
            "year": (rel.get("date") or "")[:4],
            "catno": rel.get("catno") or "",
            "format": rel.get("format") or "",
            "mbid": rmbid,
            "release_group_mbid": rg_mbid,
            "verified": True,
        }
        bc = str(rel.get("barcode") or "").strip()
        if _check_digit_ok(bc):
            ed["barcode"] = bc
        if mb.has_caa_cover(rmbid):
            ed["cover_mbid"] = rmbid
        return {k: v for k, v in ed.items() if v not in ("", None)}
    return None


def resolve_identities(
    seed: dict[str, Any],
    state: WorkerState,
    cfg: RunConfig,
    llm: LuXClient,
    mb: MusicBrainzClient,
    *,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
    counters: dict[str, int],
) -> dict[str, Any]:
    resolved: list[dict[str, str]] = []
    flagged: list[dict[str, str]] = []
    covers_added = 0
    processed = 0
    stopped = False

    for work in seed.get("works") or []:
        if processed >= cfg.max_identities:
            break
        for cand in work.get("candidates") or []:
            if processed >= cfg.max_identities:
                break
            cid = str(cand.get("id") or "")
            if not cid or _has_any_mbid(cand):
                continue
            if cid in state.data["identities"]:
                continue

            artist = cand.get("director") or cand.get("soloists") or cand.get("ensemble") or ""
            mb_cands = mb.search_release_groups(work.get("title") or "", artist, limit=5)
            for grp in mb_cands[:3]:
                grp["releases"] = mb.lookup_releases(grp["mbid"], limit=3)

            allowed = {g["mbid"]: g for g in mb_cands if _is_uuid(g.get("mbid"))}
            if not allowed:
                flagged.append({"id": cid, "reason": "No MusicBrainz release-groups found"})
                state.data["identities"][cid] = {"decision": "unsure", "at": now_fn().isoformat()}
                processed += 1
                continue

            payload = {
                "work": f"{work.get('composer')} — {work.get('title')} ({work.get('catalogue')})",
                "candidate": {
                    "id": cid,
                    "director": cand.get("director"),
                    "soloists": cand.get("soloists"),
                    "ensemble": cand.get("ensemble"),
                    "label": cand.get("label"),
                    "year": cand.get("year"),
                },
                "mb_candidates": mb_cands,
            }

            try:
                reply = _call_with_preemption(
                    lambda p=payload: llm.chat_json(_IDENTITY_SYSTEM, json.dumps(p, ensure_ascii=False), model=cfg.fast_model, max_tokens=500),
                    deadline=cfg.deadline,
                    base_backoff=cfg.base_backoff,
                    max_backoff=cfg.max_backoff,
                    now_fn=now_fn,
                    sleep_fn=sleep_fn,
                    counters=counters,
                )
            except LLMError as exc:
                flagged.append({"id": cid, "reason": f"LLM error: {exc}"})
                processed += 1
                continue

            if reply is None:
                stopped = True
                break

            decision = str(reply.get("decision") or "unsure").strip().lower()
            picked = str(reply.get("mbid") or "").strip().lower() or None
            reason = str(reply.get("reason") or "")[:180]

            if picked not in allowed:
                picked = None
                decision = "unsure"

            if decision == "accept" and picked:
                grp = allowed[picked]
                if "Compilation" in (grp.get("secondary_types") or []):
                    decision = "reject"
                    reason = "Compilation release-group rejected"
                else:
                    cand["mbid"] = picked
                    cand["verified"] = True
                    ed = _pick_best_edition(grp.get("releases") or [], picked, mb)
                    if ed:
                        existing_eds = list(cand.get("editions") or [])
                        if not any(isinstance(e, dict) and e.get("mbid") == ed.get("mbid") for e in existing_eds):
                            existing_eds.append(ed)
                            cand["editions"] = existing_eds
                        if ed.get("cover_mbid"):
                            covers_added += 1
                    resolved.append({"id": cid, "mbid": picked, "title": grp.get("title") or ""})
                    state.data["identities"][cid] = {"decision": "accept", "mbid": picked, "at": now_fn().isoformat()}
                    processed += 1
                    continue

            flagged.append({"id": cid, "reason": f"{decision}: {reason}"})
            state.data["identities"][cid] = {"decision": decision, "at": now_fn().isoformat()}
            processed += 1

        if stopped:
            break

    return {"resolved": resolved, "flagged": flagged, "covers_added": covers_added, "deadline_hit": stopped}


def _has_editorial(root: pathlib.Path, work: dict[str, Any]) -> bool:
    anchor = str(work.get("id") or "").replace("/", "_")
    p = root / "data" / "editorial" / f"{anchor}.json"
    if not p.exists():
        return False
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        return bool(doc.get("entries"))
    except Exception:
        return False


def _shortlist_candidates(
    work: dict[str, Any],
    cfg: RunConfig,
    llm: LuXClient,
    *,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
    counters: dict[str, int],
) -> Optional[list[dict[str, Any]]]:
    cands = [c for c in (work.get("candidates") or []) if isinstance(c, dict) and c.get("id")]
    if len(cands) <= 4:
        return cands
    payload = {
        "work": f"{work.get('composer')} — {work.get('title')} ({work.get('catalogue')})",
        "candidates": [
            {
                "id": c["id"],
                "director": c.get("director") or "",
                "soloists": c.get("soloists") or "",
                "ensemble": c.get("ensemble") or "",
                "label": c.get("label") or "",
                "year": c.get("year") or "",
                "has_mbid": _has_any_mbid(c),
            }
            for c in cands
        ],
    }
    try:
        reply = _call_with_preemption(
            lambda: llm.chat_json(_SHORTLIST_SYSTEM, json.dumps(payload, ensure_ascii=False), model=cfg.fast_model, max_tokens=400),
            deadline=cfg.deadline,
            base_backoff=cfg.base_backoff,
            max_backoff=cfg.max_backoff,
            now_fn=now_fn,
            sleep_fn=sleep_fn,
            counters=counters,
        )
    except LLMError:
        return cands[:4]
    if reply is None:
        return None
    by_id = {c["id"]: c for c in cands}
    picked = [by_id[i] for i in (reply.get("selected_ids") or []) if i in by_id]
    if not picked:
        return cands[:4]
    return picked[:5]


def _gather_verified_sources(
    work: dict[str, Any],
    cand: dict[str, Any],
    verifier: SearchVerifier,
) -> list[dict[str, Any]]:
    composer = str(work.get("composer") or "").split()[-1]
    wtitle = str(work.get("title") or "")
    who = str(cand.get("director") or cand.get("soloists") or cand.get("ensemble") or "").split(",")[0].strip()
    queries = [
        f"{composer} {wtitle} {who} classical recording review",
        f"{composer} {wtitle} {who} gramophone OR diapason OR musicweb OR remaster",
    ]
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for q in queries:
        for hit in verifier.search(q, limit=6):
            u = hit["url"]
            if u not in seen_urls:
                seen_urls.add(u)
                candidates.append(hit)

    verified: list[dict[str, Any]] = []
    # Include grounded MusicBrainz URL first if present
    mbid = cand.get("mbid")
    if _is_uuid(mbid):
        verified.append({
            "title": f"MusicBrainz release-group — {wtitle} ({who})",
            "url": f"https://musicbrainz.org/release-group/{mbid}",
            "kind": "discography",
            "snippet": "Grounded MusicBrainz release-group record.",
        })

    for hit in candidates:
        if len(verified) >= 7:
            break
        ok, _status, final_url = verifier.verify_url(hit["url"])
        if not ok:
            continue
        title = hit["title"] or f"{domain_of(final_url)} — {wtitle}"
        verified.append({
            "title": title[:160],
            "url": final_url,
            "kind": hit.get("kind") or infer_kind(final_url, title, hit.get("snippet", "")),
            "snippet": hit.get("snippet", "")[:240],
        })
    return verified


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        try:
            val = int(val)
        except Exception:
            return default
    return max(lo, min(hi, val))


def _sanitize_draft(
    raw: dict[str, Any],
    cand: dict[str, Any],
    sibling_ids: list[str],
    verified_sources: list[dict[str, Any]],
    today_iso: str,
) -> Optional[dict[str, Any]]:
    text = str(raw.get("text") or "").strip()
    if not text or len(text) < 40:
        return None
    # Guard against accidental 8+ word quoted spans
    quote_parts = re.split(r'["“”«»]', text)
    if any(len(p.split()) >= 8 for p in quote_parts[1::2]):
        return None

    verified_urls = {s["url"]: s for s in verified_sources}
    consulted = [
        {"title": s["title"], "url": s["url"], "kind": s["kind"]}
        for s in verified_sources[:8]
    ]

    ledger: list[dict[str, str]] = []
    for row in raw.get("ledger") or []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        if url not in verified_urls:
            continue
        axis = str(row.get("axis") or "").lower()
        tier = str(row.get("tier") or "B").upper()
        if axis not in ("interpretation", "sound") or tier not in ("A", "B", "C"):
            continue
        note = str(row.get("note") or "").strip()[:180]
        title = str(row.get("title") or verified_urls[url]["title"]).strip()[:160]
        if note and title:
            ledger.append({"axis": axis, "tier": tier, "title": title, "url": url, "note": note})

    compared = [s for s in (raw.get("compared_with") or []) if s in sibling_ids and s != cand["id"]]
    if not compared:
        compared = [s for s in sibling_ids if s != cand["id"]][:2]

    return {
        "recording": cand["id"],
        "author": {"id": "lux", "name": "LuX (Qwen4-35B)"},
        "date": today_iso,
        "revision": 1,
        "provenance": "lux-researched",
        "stars": _clamp_int(raw.get("stars"), 1, 3, 2),
        "reference": bool(raw.get("reference", False)),
        "compared_with": compared,
        "text": text,
        "quotes": [],
        "consulted": consulted,
        "matrix": {
            "interpretation": _clamp_int(raw.get("interpretation"), 1, 5, 4),
            "sound": _clamp_int(raw.get("sound"), 1, 5, 3),
            "ledger": ledger[:6],
        },
    }


def draft_works(
    seed: dict[str, Any],
    root: pathlib.Path,
    state: WorkerState,
    cfg: RunConfig,
    llm: LuXClient,
    verifier: SearchVerifier,
    *,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
    counters: dict[str, int],
) -> dict[str, Any]:
    candidates_works = [
        w for w in (seed.get("works") or [])
        if len(w.get("candidates") or []) >= 2 and not _has_editorial(root, w)
    ]
    # Prioritize works that already have resolved MBIDs or assessed cuts
    candidates_works.sort(
        key=lambda w: (
            0 if any(_has_any_mbid(c) for c in (w.get("candidates") or [])) else 1,
            0 if w.get("assessed") else 1,
        )
    )

    drafted_works: list[dict[str, Any]] = []
    errors: list[str] = []
    today_iso = now_fn().strftime("%Y-%m-%d")

    for work in candidates_works[: cfg.max_works]:
        wid = work["id"]
        anchor = wid.replace("/", "_")
        shortlist = _shortlist_candidates(
            work, cfg, llm, now_fn=now_fn, sleep_fn=sleep_fn, counters=counters
        )
        if shortlist is None:
            break

        sibling_ids = [c["id"] for c in shortlist]
        entries: list[dict[str, Any]] = []
        aborted = False

        for cand in shortlist:
            verified_sources = _gather_verified_sources(work, cand, verifier)
            siblings_meta = [
                {
                    "id": s["id"],
                    "who": " / ".join(x for x in (s.get("soloists"), s.get("director"), s.get("ensemble")) if x),
                    "label": f"{s.get('label', '')} {s.get('year', '')}".strip(),
                }
                for s in shortlist if s["id"] != cand["id"]
            ]
            payload = {
                "work": f"{work.get('composer')} — {work.get('title')} ({work.get('catalogue')})",
                "recording": {
                    "id": cand["id"],
                    "director": cand.get("director") or "",
                    "soloists": cand.get("soloists") or "",
                    "ensemble": cand.get("ensemble") or "",
                    "label": cand.get("label") or "",
                    "year": cand.get("year") or "",
                },
                "siblings": siblings_meta,
                "verified_sources": verified_sources,
            }
            try:
                raw = _call_with_preemption(
                    lambda p=payload: llm.chat_json(_DRAFT_SYSTEM, json.dumps(p, ensure_ascii=False), model=cfg.think_model, max_tokens=1600),
                    deadline=cfg.deadline,
                    base_backoff=cfg.base_backoff,
                    max_backoff=cfg.max_backoff,
                    now_fn=now_fn,
                    sleep_fn=sleep_fn,
                    counters=counters,
                )
            except LLMError as exc:
                errors.append(f"{cand['id']}: LLM error ({exc})")
                continue

            if raw is None:
                aborted = True
                break

            ent = _sanitize_draft(raw, cand, sibling_ids, verified_sources, today_iso)
            if ent is None:
                errors.append(f"{cand['id']}: draft rejected by safety/length guard")
                continue
            entries.append(ent)

        if aborted:
            break

        if not entries:
            errors.append(f"{wid}: no valid entries drafted")
            continue

        # Ensure at most one primary Référence per work unless multiple distinct instruments
        refs = [e for e in entries if e.get("reference")]
        if len(refs) > 1:
            refs.sort(key=lambda e: (e["matrix"]["interpretation"], e["stars"]), reverse=True)
            for extra in refs[1:]:
                extra["reference"] = False

        ed_path = root / "data" / "editorial" / f"{anchor}.json"
        ed_doc = {"work_id": wid, "entries": entries}
        ed_path.write_text(json.dumps(ed_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        prev_assessed = list(work.get("assessed") or [])
        merged_assessed = list(prev_assessed)
        for e in entries:
            if e["recording"] not in merged_assessed:
                merged_assessed.append(e["recording"])
        work["assessed"] = merged_assessed

        drafted_works.append({
            "work_id": wid,
            "title": work.get("title") or wid,
            "composer": work.get("composer") or "",
            "editorial_path": ed_path,
            "prev_assessed": prev_assessed,
            "entries_count": len(entries),
        })
        state.data["works"][wid] = {"status": "drafted", "at": now_fn().isoformat()}

    return {"drafted": drafted_works, "errors": errors}


def _run_cmd(cmd: list[str], cwd: pathlib.Path) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)
    return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()


def _render_digest(
    *,
    stamp: str,
    dry_run: bool,
    id_res: dict[str, Any],
    draft_res: dict[str, Any],
    cat_works: list[dict[str, Any]],
    checks: dict[str, Any],
    counters: dict[str, int],
    telemetry: Optional[dict[str, Any]] = None,
) -> str:
    by_wid = {w["id"]: w for w in cat_works}
    rows: list[tuple[float, str]] = []
    for item in draft_res["drafted"]:
        wid = item["work_id"]
        w = by_wid.get(wid, {})
        recs = w.get("recordings") or []
        scores = [(r.get("source_verification") or {}).get("score", 0.0) for r in recs]
        avg = round(sum(scores) / len(scores), 1) if scores else 0.0
        tiers = ", ".join((r.get("source_verification") or {}).get("tier", "?") for r in recs)
        rows.append((
            avg,
            f"| {item['composer']} — {item['title']} | {item['entries_count']} | {avg:.1f}/10 | {tiers} |",
        ))
    rows.sort(key=lambda pair: pair[0])

    lines = [
        f"# Morning Digest — {stamp}" + (" (DRY RUN)" if dry_run else ""),
        "",
        "## Summary",
        f"- **Identities resolved (MBID + edition):** {len(id_res['resolved'])} (covers added: {id_res['covers_added']})",
        f"- **Ambiguous / flagged candidates:** {len(id_res['flagged'])}",
        f"- **Works drafted (*Guide des disques*):** {len(draft_res['drafted'])}",
        f"- **Preemptions handled cleanly:** {counters.get('preemptions', 0)}",
        f"- **Validation / Tests / Site:** validate={'PASS' if checks.get('validate_ok') else 'FAIL'} · "
        f"tests={'PASS' if checks.get('test_ok') else 'FAIL'} · site={'PASS' if checks.get('site_ok') else 'FAIL'}",
        "",
    ]

    if rows:
        lines += [
            "## Drafted Works (sorted by lowest Source Verification Score first)",
            "",
            "| Work | Entries | Avg Score | Tiers |",
            "|---|---:|---:|---|",
            *[r[1] for r in rows],
            "",
        ]

    if id_res["resolved"]:
        lines += ["## Newly Grounded MBIDs", ""]
        for r in id_res["resolved"][:25]:
            lines.append(f"- `{r['id']}` → `{r['mbid']}` ({r['title']})")
        lines.append("")

    if id_res["flagged"]:
        lines += ["## Flagged Identities (Needs Human Check)", ""]
        for f in id_res["flagged"][:25]:
            lines.append(f"- `{f['id']}` — {f['reason']}")
        lines.append("")

    if draft_res["errors"]:
        lines += ["## Errors / Rolled Back", ""]
        for err in draft_res["errors"]:
            lines.append(f"- {err}")
        lines.append("")

    if telemetry:
        phases = telemetry.get("phases_seconds") or {}
        llm_s = telemetry.get("llm") or {}
        lines += [
            "## LuX Performance & Telemetry",
            f"- **Runtime:** {telemetry.get('duration_seconds', 0.0):.1f}s "
            f"(identities {phases.get('identities', 0.0):.1f}s · "
            f"drafting {phases.get('drafting', 0.0):.1f}s · "
            f"checks {phases.get('checks', 0.0):.1f}s)",
            f"- **LLM calls:** {llm_s.get('calls_ok', 0)}/{llm_s.get('calls_total', 0)} ok · "
            f"preempted={llm_s.get('calls_preempted', 0)} · errors={llm_s.get('calls_error', 0)} · "
            f"LLM time={llm_s.get('llm_seconds', 0.0):.1f}s",
            f"- **Throughput:** {llm_s.get('prompt_tokens', 0)} prompt + "
            f"{llm_s.get('completion_tokens', 0)} completion = {llm_s.get('total_tokens', 0)} tokens "
            f"(avg {llm_s.get('avg_tok_per_sec', 0.0):.1f} tok/s)",
        ]
        by_model = llm_s.get("by_model") or {}
        if by_model:
            lines += [
                "",
                "| Model | Calls (ok/total) | Prompt tok | Completion tok | LLM time | Avg tok/s |",
                "|---|---:|---:|---:|---:|---:|",
            ]
            for mname, m in sorted(by_model.items()):
                lines.append(
                    f"| `{mname}` | {m.get('ok', 0)}/{m.get('calls', 0)} | "
                    f"{m.get('prompt_tokens', 0)} | {m.get('completion_tokens', 0)} | "
                    f"{m.get('llm_seconds', 0.0):.1f}s | {m.get('avg_tok_per_sec', 0.0):.1f} |"
                )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_nightly(
    cfg: RunConfig,
    llm: LuXClient,
    mb: MusicBrainzClient,
    verifier: SearchVerifier,
    *,
    now_fn: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    repo = cfg.repo.resolve()
    seed_path = repo / "data" / "seed.json"
    orig_seed_text = seed_path.read_text(encoding="utf-8")
    seed = json.loads(orig_seed_text)
    state = WorkerState(cfg.state_dir / "state.json")
    counters: dict[str, int] = {"preemptions": 0}
    if hasattr(llm, "reset_stats"):
        llm.reset_stats()

    started_at = now_fn()
    t_run0 = time.monotonic()

    t_id0 = time.monotonic()
    id_res = resolve_identities(
        seed, state, cfg, llm, mb, now_fn=now_fn, sleep_fn=sleep_fn, counters=counters
    )
    id_seconds = time.monotonic() - t_id0
    seed_path.write_text(json.dumps(seed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    t_draft0 = time.monotonic()
    draft_res = draft_works(
        seed, repo, state, cfg, llm, verifier, now_fn=now_fn, sleep_fn=sleep_fn, counters=counters
    )
    draft_seconds = time.monotonic() - t_draft0
    seed_path.write_text(json.dumps(seed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    t_chk0 = time.monotonic()
    # Per-work validation guard: if overall validation fails, test/roll back invalid drafted works.
    v_rc, v_out = _run_cmd([cfg.python_bin, "agents/validate.py"], repo)
    if v_rc != 0 and draft_res["drafted"]:
        kept = []
        for item in draft_res["drafted"]:
            ep: pathlib.Path = item["editorial_path"]
            ep_bak = ep.read_text(encoding="utf-8")
            ep.unlink(missing_ok=True)
            rc2, _ = _run_cmd([cfg.python_bin, "agents/validate.py"], repo)
            if rc2 == 0:
                draft_res["errors"].append(f"rolled back invalid draft {item['work_id']}")
                for w in seed["works"]:
                    if w["id"] == item["work_id"]:
                        w["assessed"] = item["prev_assessed"]
                seed_path.write_text(json.dumps(seed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                v_rc = 0
                break
            else:
                ep.write_text(ep_bak, encoding="utf-8")
                kept.append(item)
        draft_res["drafted"] = kept

    # Compute catalogue scores in-repo (or restore in dry-run)
    sys.path.insert(0, str(repo / "engine"))
    import build_catalogue  # noqa: E402

    cat = build_catalogue.build_catalogue(repo)

    checks = {"validate_ok": v_rc == 0, "test_ok": True, "site_ok": True}
    if not cfg.dry_run:
        t_rc, _ = _run_cmd([cfg.python_bin, "-m", "unittest", "discover", "-s", "tests", "-q"], repo)
        checks["test_ok"] = t_rc == 0
        s_rc, _ = _run_cmd(["make", "all"], repo)
        checks["site_ok"] = s_rc == 0
    else:
        # Clean rollback of repo files on dry-run (caches & digest are still persisted in state_dir).
        seed_path.write_text(orig_seed_text, encoding="utf-8")
        for item in draft_res["drafted"]:
            item["editorial_path"].unlink(missing_ok=True)
        # Re-run validate on clean repo
        v_rc2, _ = _run_cmd([cfg.python_bin, "agents/validate.py"], repo)
        checks["validate_ok"] = v_rc2 == 0
    checks_seconds = time.monotonic() - t_chk0

    finished_at = now_fn()
    total_seconds = time.monotonic() - t_run0
    llm_stats = llm.stats_snapshot() if hasattr(llm, "stats_snapshot") else {}
    telemetry: dict[str, Any] = {
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "duration_seconds": round(total_seconds, 2),
        "phases_seconds": {
            "identities": round(id_seconds, 2),
            "drafting": round(draft_seconds, 2),
            "checks": round(checks_seconds, 2),
        },
        "priority": getattr(llm, "priority", "unknown"),
        "llm": llm_stats,
    }

    stamp = finished_at.strftime("%Y-%m-%d")
    digest_md = _render_digest(
        stamp=stamp,
        dry_run=cfg.dry_run,
        id_res=id_res,
        draft_res=draft_res,
        cat_works=cat.get("works") or [],
        checks=checks,
        counters=counters,
        telemetry=telemetry,
    )
    digest_dir = cfg.state_dir / "digests"
    digest_dir.mkdir(parents=True, exist_ok=True)
    digest_path = digest_dir / f"{stamp}.md"
    digest_path.write_text(digest_md, encoding="utf-8")

    pr_url = None
    if cfg.publish_pr and not cfg.dry_run and checks["validate_ok"] and checks["test_ok"] and checks["site_ok"]:
        _, status_out = _run_cmd(["git", "status", "--porcelain"], repo)
        if status_out.strip():
            branch = f"lux/nightly-{stamp}"
            _run_cmd(["git", "checkout", "-B", branch], repo)
            _run_cmd(["git", "add", "data/", "build/", "docs/"], repo)
            c_rc, _ = _run_cmd(
                [
                    "git",
                    "commit",
                    "-m",
                    f"LuX nightly {stamp}: {len(id_res['resolved'])} MBIDs, {len(draft_res['drafted'])} works",
                ],
                repo,
            )
            if c_rc == 0:
                p_rc, _ = _run_cmd(["git", "push", "-u", "origin", branch, "--force"], repo)
                gh = shutil.which("gh") or "/Users/nicolo/.local/bin/gh"
                if p_rc == 0 and pathlib.Path(gh).exists():
                    _, existing = _run_cmd([gh, "pr", "list", "--head", branch, "--json", "url"], repo)
                    if "http" in existing:
                        _run_cmd([gh, "pr", "edit", branch, "--body-file", str(digest_path)], repo)
                    else:
                        _, pr_out = _run_cmd(
                            [
                                gh,
                                "pr",
                                "create",
                                "--base",
                                "main",
                                "--head",
                                branch,
                                "--title",
                                f"LuX nightly research ({stamp})",
                                "--body-file",
                                str(digest_path),
                            ],
                            repo,
                        )
                        pr_url = pr_out.strip()

    if not cfg.dry_run:
        state.save()

    summary = {
        "schema": "lux-worker-summary/2",
        "version": VERSION,
        "date": stamp,
        "dry_run": cfg.dry_run,
        "identities_resolved": len(id_res["resolved"]),
        "identities_flagged": len(id_res["flagged"]),
        "covers_added": id_res["covers_added"],
        "works_drafted": len(draft_res["drafted"]),
        "errors": draft_res["errors"],
        "preemptions": counters["preemptions"],
        "checks": checks,
        "digest_path": str(digest_path),
        "pr_url": pr_url,
        "telemetry": telemetry,
    }

    telemetry_path = cfg.state_dir / "telemetry.jsonl"
    telemetry_path.parent.mkdir(parents=True, exist_ok=True)
    with telemetry_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(summary, ensure_ascii=False) + "\n")

    return summary
