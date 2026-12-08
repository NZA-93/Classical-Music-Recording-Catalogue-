#!/usr/bin/env python3
"""
validate.py — the gate on every incoming contribution.

The guide's rules are only real if a machine enforces them on every pull
request. This checks contributions/*.json and fails the build on anything that
would quietly damage the catalogue:

  · a score with no locator claiming to be `cited`
  · a sound assessment that names no edition
  · a characterisation long enough to be a copied paragraph
  · quoted review text
  · a barcode that fails its own check digit
  · a reference to a recording or edition that does not exist

Stdlib only. Runs in about a second.

    python agents/validate.py
    python agents/validate.py --strict     # warnings become failures
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

CONTRIB = pathlib.Path("contributions")
SEED = pathlib.Path("data/seed.json")
CATALOGUE = pathlib.Path("build/catalogue.json")

SCALES = {"stars_5", "stars_3", "ten_point", "percent", "award",
          "editors_choice", "rosette", "prose"}
AXES = {"interpretation", "sound"}
TIERS = {"cited", "attributed", "draft"}

# A characterisation is one sentence in the contributor's own words. Anything
# much longer is either an essay or, more often, a paste.
MAX_CHARACTERISATION = 240
# A quoted run is 8+ words *inside* a pair of quote marks (or an unclosed
# opening mark to end-of-string). The closing mark of a two-word epithet
# such as “trained seal” must not treat the author's following sentence
# as reproduced prose.
_QUOTE_MARKS = re.compile(r'["“”«»]')


def has_quoted_run(text: str) -> bool:
    """True when a quoted span itself contains eight or more words (S1-05)."""
    parts = _QUOTE_MARKS.split(text)
    return any(len(part.split()) >= 8 for part in parts[1::2])


def load(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default


def known_ids() -> tuple[set[str], set[str]]:
    """Recording and edition ids the catalogue actually contains."""
    recordings, editions = set(), set()
    seed = load(SEED, {"works": []})
    for w in seed.get("works", []):
        for c in w.get("candidates", []):
            recordings.add(c["id"])
    cat = load(CATALOGUE, {"works": []})
    for w in cat.get("works", []):
        for r in w.get("recordings", []):
            recordings.add(r["id"])
            for e in r.get("editions", []):
                editions.add(e["id"])
    return recordings, editions


def check_digit_ok(code: str) -> bool:
    """EAN-13 and UPC-A carry their own checksum. Typos are common and silent."""
    if not code.isdigit() or len(code) not in (12, 13):
        return False
    digits = [int(d) for d in code]
    body, check = digits[:-1], digits[-1]
    if len(code) == 13:                      # EAN-13: weights 1,3 from the left
        weights = [1 if i % 2 == 0 else 3 for i in range(12)]
    else:                                    # UPC-A: weights 3,1 from the left
        weights = [3 if i % 2 == 0 else 1 for i in range(11)]
    total = sum(d * w for d, w in zip(body, weights))
    return (10 - total % 10) % 10 == check


def earned_tier(c: dict) -> str:
    """Provenance is derived from evidence, never from what the file claims."""
    if c.get("locator"):
        return "cited"
    if c.get("source"):
        return "attributed"
    return "draft"


def validate(c: dict, path: pathlib.Path, recs: set[str], eds: set[str]):
    errs, warns = [], []
    def e(m): errs.append(f"{path.name}: {m}")
    def w(m): warns.append(f"{path.name}: {m}")

    for field in ("recording", "axis", "source", "characterisation"):
        if not c.get(field):
            e(f"missing required field `{field}`")
    if errs:
        return errs, warns

    if c["axis"] not in AXES:
        e(f"axis must be one of {sorted(AXES)}")

    if c["recording"] not in recs:
        e(f"unknown recording `{c['recording']}`")

    # Sound belongs to an edition. This is the guide's central distinction and
    # the one mistake that would quietly undo it.
    if c["axis"] == "sound":
        if not c.get("edition"):
            e("a sound assessment must name the edition it describes")
        elif c["edition"] not in eds:
            e(f"unknown edition `{c['edition']}`")
    elif c.get("edition"):
        w("an interpretation assessment should not name an edition")

    scale = c.get("scale")
    if scale not in SCALES:
        e(f"scale must be one of {sorted(SCALES)}")
    elif scale == "prose":
        if c.get("value") is not None:
            e("a prose source carries no number; a human assigns it, and signs for it")
    else:
        v = c.get("value")
        if v is None and scale not in ("award", "editors_choice", "rosette"):
            e(f"scale `{scale}` requires a value")
        elif v is not None and not isinstance(v, (int, float)):
            e("value must be numeric")

    claimed = c.get("provenance")
    earned = earned_tier(c)
    if claimed and claimed not in TIERS:
        e(f"provenance must be one of {sorted(TIERS)}")
    elif claimed and TIERS and claimed != earned:
        order = {"draft": 0, "attributed": 1, "cited": 2}
        if order[claimed] > order[earned]:
            e(f"claims `{claimed}` but the evidence supports `{earned}`"
              + (" — add a locator" if earned != "cited" else ""))
        else:
            w(f"claims `{claimed}` though it has earned `{earned}`")

    text = c["characterisation"].strip()
    if len(text) > MAX_CHARACTERISATION:
        e(f"characterisation is {len(text)} characters; the limit is "
          f"{MAX_CHARACTERISATION}. One sentence, in your own words.")
    if has_quoted_run(text):
        e("looks like quoted review text. Store a locator and your own words, "
          "not the publication's.")

    if "conflict" not in c:
        w("no `conflict` field. State whether you have a commercial interest.")
    elif not isinstance(c["conflict"], bool):
        e("`conflict` must be true or false")

    bc = c.get("barcode")
    if bc:
        clean = re.sub(r"\D", "", str(bc))
        if not check_digit_ok(clean):
            e(f"barcode {bc} fails its check digit — likely a transcription error")

    return errs, warns


# --------------------------------------------------------------- editorial

MAX_QUOTES = 2
MAX_QUOTE_WORDS = 25
MAX_QUOTE_PROPORTION = 0.20
CONSULTED_KINDS = frozenset({"discography", "review", "label", "reference", "award", "sound"})
EDITORIAL_PROVENANCES = frozenset({"human-reviewed", "lux-researched"})
_UUID_OK = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
CONSULTED_MAX = 8
EMERSON_ID = "bach/art_of_fugue/3"
EMERSON_MBID = "1d748095-0c33-4fd7-b925-9e50849f101d"
_URL_OK = re.compile(r"^https?://", re.I)
MATRIX_AXES = AXES  # interpretation, sound — Critic integers, not ledger-derived
MATRIX_LEDGER_TIERS = frozenset({"A", "B", "C"})
MAX_LEDGER_NOTE = 200
# Stored keys only. The 3×3 cell is derived at render (ADR-005) and must not
# be written onto the entry as a band, a cell, or an overall.
_MATRIX_STORED_KEYS = frozenset({"interpretation", "sound", "ledger"})
# Inclusive ranges, low band first. The two axes do not share a cut.
# Cells are derived from these integers only — never from the ledger.
# Amended 27 Sep 2026 with the Critic, the prose editor, and UX (ADR-005).
INTERPRETATION_BANDS = (
    (1, 3, "With reservations"),
    (4, 4, "Strong"),
    (5, 5, "Outstanding"),
)
SOUND_BANDS = (
    (1, 2, "Limited"),
    (3, 3, "Good"),
    (4, 5, "Excellent"),
)
# Printed once in How scored, directly under the two integers.
MATRIX_BAND_LINE = (
    "Interpretation: 5 is Outstanding, 4 is Strong, 1 to 3 is With reservations. "
    "Sound: 4 or 5 is Excellent, 3 is Good, 1 or 2 is Limited."
)


def _is_matrix_axis(value) -> bool:
    """1–5 inclusive. bool is a subclass of int; reject it."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 5


def matrix_overall(interpretation: int, sound: int) -> str:
    """Expand-only figure: 0.6×I + 0.4×S, one decimal. Never stored, never on the card."""
    return f"{0.6 * interpretation + 0.4 * sound:.1f}"


def matrix_band_hits(score: int, bands: tuple) -> list[str]:
    """Band names whose range contains score. Empty outside 1–5."""
    if isinstance(score, bool) or not isinstance(score, int):
        return []
    return [name for lo, hi, name in bands if lo <= score <= hi]


def matrix_band_index(score: int, bands: tuple) -> int:
    """0 is the low band of this axis. Interpretation and sound use different tables."""
    if not _is_matrix_axis(score):
        raise ValueError(score)
    for index, (lo, hi, _name) in enumerate(bands):
        if lo <= score <= hi:
            return index
    raise ValueError(score)


def matrix_band(score: int, bands: tuple) -> str:
    hits = matrix_band_hits(score, bands)
    if len(hits) != 1:
        raise ValueError(score)
    return hits[0]


def stylebox_grid_pos(interpretation: int, sound: int) -> tuple[int, int]:
    """CSS (column, row) on the derived 3×3.

    X = sound band, left→right (Limited → Excellent).
    Y = interpretation band, bottom→top (With reservations → Outstanding).
    CSS row 1 is the top of the grid. The ledger is not an input.
    """
    return (
        matrix_band_index(sound, SOUND_BANDS) + 1,
        3 - matrix_band_index(interpretation, INTERPRETATION_BANDS),
    )


def validate_editorial_matrix(matrix, path: pathlib.Path):
    """Optional Morningstar block. Axis scores are Critic integers; ledger is evidence."""
    errs = []
    def e(m): errs.append(f"{path.name}: {m}")

    if matrix is None:
        return errs
    if not isinstance(matrix, dict):
        e("`matrix` must be an object with interpretation, sound, and optional ledger")
        return errs
    for key in matrix:
        if key == "overall":
            e("`matrix.overall` is not stored — the How scored expand computes "
              "0.6×interpretation + 0.4×sound. Do not write it on the entry.")
        elif key not in _MATRIX_STORED_KEYS:
            e(f"`matrix.{key}` is not stored. The 3×3 cell is derived from "
              "the 1–5 integers at render; do not write a band or cell on the entry.")

    for axis in ("interpretation", "sound"):
        if axis not in matrix:
            e(f"`matrix.{axis}` is required (integer 1–5)")
            continue
        if not _is_matrix_axis(matrix[axis]):
            e(f"`matrix.{axis}` must be an integer 1–5")

    ledger = matrix.get("ledger")
    if ledger is None:
        return errs
    if not isinstance(ledger, list):
        e("`matrix.ledger` must be a list of evidence rows")
        return errs
    for i, row in enumerate(ledger, 1):
        where = f"matrix.ledger {i}"
        if not isinstance(row, dict):
            e(f"{where}: must be an object with axis, tier, title, url, note")
            continue
        axis = row.get("axis")
        if axis not in MATRIX_AXES:
            e(f"{where}: axis must be one of {sorted(MATRIX_AXES)}")
        tier = row.get("tier")
        if tier not in MATRIX_LEDGER_TIERS:
            e(f"{where}: tier must be one of {sorted(MATRIX_LEDGER_TIERS)}")
        if not str(row.get("title") or "").strip():
            e(f"{where}: missing `title`")
        url = str(row.get("url") or "").strip()
        if not url:
            e(f"{where}: missing `url`")
        elif not _URL_OK.match(url):
            e(f"{where}: url must be http(s)")
        note = row.get("note")
        if note is None or not str(note).strip():
            e(f"{where}: missing `note` (short why-this-score)")
        elif not isinstance(note, str):
            e(f"{where}: `note` must be a string")
        elif len(note) > MAX_LEDGER_NOTE:
            e(f"{where}: note is {len(note)} characters; the limit is "
              f"{MAX_LEDGER_NOTE}")
    return errs


def validate_editorial(entry: dict, path: pathlib.Path, recs: set[str]):
    """ADR-002 and ADR-003. Signed entries are the only place judgement and
    quotation legitimately live, so they are the only place worth checking hard."""
    errs, warns = [], []
    def e(m): errs.append(f"{path.name}: {m}")
    def w(m): warns.append(f"{path.name}: {m}")

    for field in ("recording", "author", "date", "revision", "text"):
        if not entry.get(field):
            e(f"unsigned or incomplete: missing `{field}`. Unsigned prose does not publish.")
    if errs:
        return errs, warns

    if entry["recording"] not in recs:
        e(f"unknown recording `{entry['recording']}`")
    if not isinstance(entry.get("author"), dict) or not entry["author"].get("id"):
        e("author must carry an id; a byline is the whole point")

    prov = entry.get("provenance")
    if prov is not None and prov not in EDITORIAL_PROVENANCES:
        e(f"`provenance` must be one of {sorted(EDITORIAL_PROVENANCES)}")

    stars = entry.get("stars")
    if stars is not None and (isinstance(stars, bool) or not isinstance(stars, int) or not (1 <= stars <= 3)):
        e("`stars` must be an integer 1–3")

    ref = entry.get("reference")
    if ref is not None and not isinstance(ref, bool):
        e("`reference` must be true or false")

    quotes = entry.get("quotes", [])
    if len(quotes) > MAX_QUOTES:
        e(f"{len(quotes)} quotations; the limit is {MAX_QUOTES} per entry (ADR-003)")

    for i, q in enumerate(quotes, 1):
        where = f"quote {i}"
        for field in ("text", "quoted_author", "publication", "locator"):
            if not q.get(field):
                e(f"{where}: missing `{field}` — courte citation requires author and source")
        words = len(str(q.get("text", "")).split())
        if words > MAX_QUOTE_WORDS:
            e(f"{where}: {words} words; the limit is {MAX_QUOTE_WORDS}")
        src = q.get("source_length_words")
        if src:
            share = words / float(src)
            if share > MAX_QUOTE_PROPORTION:
                e(f"{where}: {share:.0%} of a {src}-word notice; the limit is "
                  f"{MAX_QUOTE_PROPORTION:.0%}. Brevity is relative to the source.")
        else:
            w(f"{where}: no `source_length_words`, so proportion cannot be checked")

    consulted = entry.get("consulted")
    if consulted is not None:
        if not isinstance(consulted, list):
            e("`consulted` must be a list of {title, url, kind}")
        else:
            if len(consulted) > CONSULTED_MAX:
                e(f"{len(consulted)} consulted links; the limit is {CONSULTED_MAX}")
            for i, item in enumerate(consulted, 1):
                where = f"consulted {i}"
                if not isinstance(item, dict):
                    e(f"{where}: must be an object with title, url and kind")
                    continue
                if not str(item.get("title") or "").strip():
                    e(f"{where}: missing `title`")
                url = str(item.get("url") or "").strip()
                if not url:
                    e(f"{where}: missing `url`")
                elif not _URL_OK.match(url):
                    e(f"{where}: url must be http(s)")
                kind = item.get("kind")
                if not kind:
                    e(f"{where}: missing `kind`")
                elif kind not in CONSULTED_KINDS:
                    e(f"{where}: kind must be one of {sorted(CONSULTED_KINDS)}")
                if (entry.get("recording") == EMERSON_ID
                        and "musicbrainz.org/release/" in url
                        and EMERSON_MBID not in url):
                    e(f"{where}: Emerson MusicBrainz release must be {EMERSON_MBID}")

    if "matrix" in entry:
        errs.extend(validate_editorial_matrix(entry.get("matrix"), path))

    return errs, warns


# --------------------------------------------------------------- scout (ADR-004)

SCOUT_STATUSES = frozenset({"shortlist", "held", "promoted-to-cut", "rejected"})
SCOUT_FORBIDDEN_KEYS = frozenset({
    "stars", "reference", "matrix", "text", "quotes", "consulted",
    "overall", "score", "interpretation", "sound",
})
SCOUT_DOC_KEYS = frozenset({"work_id", "schema", "note", "candidates"})
SCOUT_ROW_KEYS = frozenset({
    "recording", "rank", "stance", "status", "identity", "why_in", "why_out",
})
MAX_SCOUT_WHY = 400
MAX_SCOUT_IDENTITY = 240
MAX_SCOUT_STANCE = 80


def _scout_forbidden_keys(obj, path="$"):
    """Yield dotted paths of keys that would publish a crown or Dictionnaire body."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{path}.{k}"
            if k in SCOUT_FORBIDDEN_KEYS or k.lower() in {"référence", "reference"}:
                yield here
            yield from _scout_forbidden_keys(v, here)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _scout_forbidden_keys(v, f"{path}[{i}]")


def _is_ordinal_rank(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def validate_scout_candidate(cand: dict, path: pathlib.Path, recs: set[str],
                             assessed: set[str], seen_ranks: set[int],
                             seen_ids: set[str]):
    errs = []
    def e(m): errs.append(f"{path.name}: {m}")

    if not isinstance(cand, dict):
        e("scout row must be an object")
        return errs

    extra = set(cand) - SCOUT_ROW_KEYS
    if extra:
        e(f"unknown scout field(s) {sorted(extra)} — ordinal pool only")

    rid = cand.get("recording")
    if not rid:
        e("scout row missing `recording`")
    elif rid not in recs:
        e(f"unknown recording `{rid}`")
    elif rid in seen_ids:
        e(f"duplicate scout recording `{rid}`")
    else:
        seen_ids.add(rid)

    rank = cand.get("rank")
    if not _is_ordinal_rank(rank):
        e("`rank` must be a positive integer (ordinal, not a 0–3 aggregate)")
    elif rank in seen_ranks:
        e(f"duplicate scout rank {rank}")
    else:
        seen_ranks.add(rank)

    if not str(cand.get("stance") or "").strip():
        e("missing `stance` (short tag, not Dictionnaire prose)")
    elif not isinstance(cand.get("stance"), str):
        e("`stance` must be a string")
    elif len(cand["stance"]) > MAX_SCOUT_STANCE:
        e(f"`stance` is {len(cand['stance'])} characters; limit is {MAX_SCOUT_STANCE}")

    identity = cand.get("identity")
    if not str(identity or "").strip():
        e("missing `identity` lock (artists / label / year)")
    elif not isinstance(identity, str):
        e("`identity` must be a string")
    elif len(identity) > MAX_SCOUT_IDENTITY:
        e(f"`identity` is {len(identity)} characters; limit is {MAX_SCOUT_IDENTITY}")

    status = cand.get("status")
    if status not in SCOUT_STATUSES:
        e(f"`status` must be one of {sorted(SCOUT_STATUSES)}")
    elif rid:
        if status == "promoted-to-cut" and rid not in assessed:
            e(f"`promoted-to-cut` on `{rid}` but it is not in seed assessed — "
              "scout cannot auto-promote")
        if status in {"held", "shortlist", "rejected"} and rid in assessed:
            e(f"`{status}` on assessed recording `{rid}` — assessed cut rows "
              "are `promoted-to-cut` only")

    why_in, why_out = cand.get("why_in"), cand.get("why_out")
    if "why_in" not in cand or "why_out" not in cand:
        e("both `why_in` and `why_out` must be present (`null` when N/A)")
    for field, val in (("why_in", why_in), ("why_out", why_out)):
        if val is None:
            continue
        if not isinstance(val, str):
            e(f"`{field}` must be a string or null")
        elif not val.strip():
            e(f"`{field}` is empty; use null when N/A")
        elif len(val) > MAX_SCOUT_WHY:
            e(f"`{field}` is {len(val)} characters; limit is {MAX_SCOUT_WHY}")
    in_ok = isinstance(why_in, str) and why_in.strip()
    out_ok = isinstance(why_out, str) and why_out.strip()
    if not in_ok and not out_ok:
        e("visible why-in / why-out required (one side must be a short reason)")
    return errs


def validate_scout_doc(doc: dict, path: pathlib.Path, recs: set[str],
                       seed: dict | None = None):
    """ADR-004. Scout cannot publish crowns or merge into editorial."""
    errs = []
    def e(m): errs.append(f"{path.name}: {m}")

    if not isinstance(doc, dict):
        e("scout file must be an object with work_id and candidates")
        return errs

    extra = set(doc) - SCOUT_DOC_KEYS
    if extra:
        e(f"unknown document field(s) {sorted(extra)}")

    for hit in _scout_forbidden_keys(doc):
        e(f"forbidden key {hit} — scout must never carry stars, reference, "
          "matrix or Dictionnaire text")

    wid = doc.get("work_id")
    if not wid:
        e("missing `work_id`")
    expected = path.stem.replace("_", "/", 1) if "_" in path.stem else path.stem
    if wid and path.stem != "_SCHEMA" and wid.replace("/", "_") != path.stem:
        e(f"work_id `{wid}` does not match filename (expected `{expected}` "
          "or the editorial-style stem)")

    rows = doc.get("candidates")
    if not isinstance(rows, list) or not rows:
        e("`candidates` must be a non-empty list")
        return errs

    assessed: set[str] = set()
    known_work = False
    for work in (seed or {}).get("works") or []:
        if work.get("id") == wid:
            known_work = True
            assessed = set(work.get("assessed") or [])
            break
    if wid and seed is not None and not known_work:
        e(f"unknown work_id `{wid}`")

    seen_ranks: set[int] = set()
    seen_ids: set[str] = set()
    for cand in rows:
        errs.extend(validate_scout_candidate(
            cand, path, recs, assessed, seen_ranks, seen_ids,
        ))
    return errs


def validate_seed_facts(seed: dict | None = None) -> list[str]:
    """Validate MBIDs, cover URLs, and edition barcodes inside data/seed.json."""
    errs = []
    doc = seed if seed is not None else load(SEED, {"works": []})
    for work in doc.get("works") or []:
        wid = work.get("id") or "<unknown>"
        for cand in work.get("candidates") or []:
            cid = cand.get("id") or wid
            mbid = cand.get("mbid")
            if mbid is not None and (not isinstance(mbid, str) or not _UUID_OK.match(mbid.lower())):
                errs.append(f"seed: `{cid}` invalid mbid `{mbid}`")
            cover_url = cand.get("cover_url")
            if cover_url is not None and not str(cover_url).startswith("https://coverartarchive.org/"):
                errs.append(f"seed: `{cid}` cover_url must hotlink coverartarchive.org")
            for ed in cand.get("editions") or []:
                if not isinstance(ed, dict):
                    continue
                for k in ("mbid", "release_group_mbid", "cover_mbid"):
                    val = ed.get(k)
                    if val is not None and (not isinstance(val, str) or not _UUID_OK.match(val.lower())):
                        errs.append(f"seed: `{cid}` edition invalid {k} `{val}`")
                bc = ed.get("barcode")
                if bc:
                    clean = re.sub(r"\D", "", str(bc))
                    if not check_digit_ok(clean):
                        errs.append(f"seed: `{cid}` edition barcode `{bc}` fails check digit")
    return errs


def validate_emerson_lock(seed: dict | None = None):
    """bach/art_of_fugue/3 may only carry the CAA-200 Emerson release MBID."""
    errs = []
    doc = seed if seed is not None else load(SEED, {"works": []})
    for work in doc.get("works") or []:
        for cand in work.get("candidates") or []:
            if cand.get("id") != EMERSON_ID:
                continue
            for ed in cand.get("editions") or []:
                mbid = str((ed or {}).get("mbid") or "")
                if mbid and mbid != EMERSON_MBID:
                    errs.append(
                        f"seed: {EMERSON_ID} edition.mbid must be {EMERSON_MBID}"
                    )
    return errs


# --------------------------------------------------------------- data/ prose scan
# S1-05: contributions and editorial already go through validate(); the catalogue
# data layer itself had no mechanical check. A pasted paragraph in a statement
# file must fail the build.

DATA_ROOT = pathlib.Path("data")
PROSE_KEYS = frozenset({
    "characterisation", "characterization", "characterization_en",
})
# Long free-text keys that may legitimately exceed 240 chars (facts, not
# contribution characterisations) — still scanned for quoted review runs.
LONG_OK_KEYS = frozenset({
    "note", "listen_for", "standfirst", "transfer", "text", "album",
    "locator_caveat", "description",
    "why_in", "why_out", "identity", "stance",
})


def _walk_strings(obj, path="$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def scan_data_file(path: pathlib.Path) -> list[str]:
    """Return error strings for one JSON file under data/."""
    errs = []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        return [f"{path}: not valid JSON — {err}"]

    rel = path.as_posix()
    for keypath, text in _walk_strings(doc):
        key = keypath.rsplit(".", 1)[-1]
        if key in PROSE_KEYS:
            if len(text) > MAX_CHARACTERISATION:
                errs.append(
                    f"{rel}: `{key}` is {len(text)} characters; limit is "
                    f"{MAX_CHARACTERISATION} (S1-05 source-text guard)"
                )
            if has_quoted_run(text):
                errs.append(
                    f"{rel}: `{key}` looks like quoted review text (S1-05)"
                )
        elif key in LONG_OK_KEYS or key.endswith("_note"):
            if has_quoted_run(text):
                errs.append(
                    f"{rel}: `{key}` contains a quoted run that reads as "
                    f"reproduced prose (S1-05)"
                )
        elif len(text) > MAX_CHARACTERISATION and has_quoted_run(text):
            errs.append(
                f"{rel}: long field `{key}` looks like pasted review prose (S1-05)"
            )
    return errs


def scan_data_tree(root: pathlib.Path = DATA_ROOT) -> list[str]:
    errs = []
    if not root.exists():
        return errs
    community = (root / "community").resolve()
    for path in sorted(root.rglob("*.json")):
        if path.name.startswith("_"):
            continue
        # Community notes have their own validator; do not apply statement
        # characterisation rules to public tip text.
        try:
            path.resolve().relative_to(community)
            continue
        except ValueError:
            pass
        errs.extend(scan_data_file(path))
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="treat warnings as failures")
    ap.add_argument("--skip-data", action="store_true",
                    help="skip the data/ source-text scan (emergency only)")
    args = ap.parse_args()

    recs, eds = known_ids()
    files = sorted(f for f in CONTRIB.glob("*.json")
             if not f.name.startswith("_")) if CONTRIB.exists() else []

    all_errs, all_warns = [], []
    for path in files:
        try:
            data = json.loads(path.read_text("utf-8"))
        except json.JSONDecodeError as err:
            all_errs.append(f"{path.name}: not valid JSON — {err}")
            continue
        for item in (data if isinstance(data, list) else [data]):
            e, w = validate(item, path, recs, eds)
            all_errs += e
            all_warns += w

    ed_dir = pathlib.Path("data/editorial")
    ed_files = sorted(f for f in ed_dir.glob("*.json")
                      if not f.name.startswith("_")) if ed_dir.exists() else []
    for path in ed_files:
        try:
            doc = json.loads(path.read_text("utf-8"))
        except json.JSONDecodeError as err:
            all_errs.append(f"{path.name}: not valid JSON — {err}")
            continue
        ref_count = sum(1 for ent in doc.get("entries", []) if isinstance(ent, dict) and ent.get("reference") is True)
        if ref_count > 2:
            all_errs.append(f"{path.name}: {ref_count} Référence picks; limit is 2 per work")
        for ent in doc.get("entries", []):
            e, w = validate_editorial(ent, path, recs)
            all_errs += e
            all_warns += w
    files = files + ed_files

    seed_path = pathlib.Path("data/seed.json")
    seed_doc = json.loads(seed_path.read_text(encoding="utf-8")) \
        if seed_path.exists() else {}

    scout_dir = pathlib.Path("data/scout")
    scout_files = sorted(
        f for f in scout_dir.glob("*.json") if not f.name.startswith("_")
    ) if scout_dir.exists() else []
    for path in scout_files:
        try:
            doc = json.loads(path.read_text("utf-8"))
        except json.JSONDecodeError as err:
            all_errs.append(f"{path.name}: not valid JSON — {err}")
            continue
        all_errs += validate_scout_doc(doc, path, recs, seed_doc)
    files = files + scout_files

    data_errs = [] if args.skip_data else scan_data_tree()
    all_errs += data_errs
    all_errs += validate_emerson_lock(seed_doc)
    all_errs += validate_seed_facts(seed_doc)

    for w in all_warns:
        print(f"  warning  {w}")
    for e in all_errs:
        print(f"  ERROR    {e}")

    n = len(files)
    print(f"\n{n} file{'s' if n != 1 else ''} checked · "
          f"{len(all_errs)} error{'s' if len(all_errs) != 1 else ''} · "
          f"{len(all_warns)} warning{'s' if len(all_warns) != 1 else ''}"
          f" · data/ scan {'skipped' if args.skip_data else 'on'}")
    return 1 if all_errs or (args.strict and all_warns) else 0


if __name__ == "__main__":
    raise SystemExit(main())
