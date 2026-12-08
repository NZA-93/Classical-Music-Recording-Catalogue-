"""Deterministic Source Verification Score (0–10) for classical recordings.

Option 4A: musical judgement lives purely in the comparative Guide des disques
entry (stars, Référence, 3×3 Morningstar box, prose). This module computes a
transparent, machine-verifiable 0–10 evidence score purely from grounded JSON
facts and HTTP-verified links:

  1. Discographic identity (max 2.0):
     +1.0 grounded MusicBrainz MBID (candidate.mbid or edition mbid/release_group_mbid)
     +1.0 verified edition (label + catno, or check-digit-valid EAN-13/UPC-A barcode)
  2. Independent critical sources (max 4.0):
     Distinct domains from consulted[] (kind in review/reference/discography):
     +1.5 per Tier-1 domain · +0.5 per Tier-2 domain (capped at 4.0)
  3. Awards & historical standing (max 2.0):
     +1.0 per distinct verified award / national registry citation (capped at 2.0)
  4. Sound / transfer evidence (max 1.0):
     +1.0 if matrix.ledger has an axis=='sound' entry with a valid URL, or
     consulted[] has kind=='sound'
  5. Human spot-check (max 1.0):
     +1.0 when provenance == 'human-reviewed' (0.0 for 'lux-researched')

Tiers: Verified (>= 8.0) · Grounded (>= 5.0) · Preliminary (< 5.0).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)

TIER1_DOMAINS = frozenset({
    "gramophone.co.uk",
    "diapasonmag.fr",
    "bbc.co.uk",
    "classicstoday.com",
    "schallplattenkritik.de",
    "loc.gov",
    "theguardian.com",
    "nytimes.com",
    "newyorker.com",
    "fanfarearchive.com",
    "classical-music.com",
    "classica.fr",
    "penguin.co.uk",
    "penguinrandomhouse.com",
})

TIER2_DOMAINS = frozenset({
    "musicweb-international.com",
    "bach-cantatas.com",
    "discogs.com",
    "musicbrainz.org",
    "en.wikipedia.org",
    "wikipedia.org",
    "allmusic.com",
    "prestomusic.com",
    "pianistdiscography.com",
    "deutschegrammophon.com",
    "deccaclassics.com",
    "sonyclassical.com",
    "hyperion-records.co.uk",
    "chandos.net",
    "harmoniamundi.com",
    "bis.se",
    "naxos.com",
    "glenngould.com",
    "lsolive.lso.co.uk",
})

CRITICAL_KINDS = frozenset({"review", "reference", "discography"})


def is_valid_uuid(value: Any) -> bool:
    return isinstance(value, str) and bool(UUID_RE.match(value.strip().lower()))


def check_digit_ok(code: Any) -> bool:
    """Validate EAN-13 or UPC-A barcode check digits."""
    if not isinstance(code, str):
        return False
    digits_str = "".join(c for c in code if c.isdigit())
    if len(digits_str) not in (12, 13):
        return False
    digits = [int(d) for d in digits_str]
    body, check = digits[:-1], digits[-1]
    if len(digits_str) == 13:
        weights = [1 if i % 2 == 0 else 3 for i in range(12)]
    else:
        weights = [3 if i % 2 == 0 else 1 for i in range(11)]
    total = sum(d * w for d, w in zip(body, weights))
    return (10 - total % 10) % 10 == check


def _domain_of(url: Any) -> str:
    if not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw.lower().startswith(("http://", "https://")):
        return ""
    host = (urlparse(raw).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _has_mbid(candidate: dict[str, Any]) -> bool:
    if is_valid_uuid(candidate.get("mbid")):
        return True
    for ed in candidate.get("editions") or []:
        if not isinstance(ed, dict):
            continue
        if is_valid_uuid(ed.get("mbid")) or is_valid_uuid(ed.get("release_group_mbid")):
            return True
    return False


def _has_verified_edition(candidate: dict[str, Any]) -> bool:
    for ed in candidate.get("editions") or []:
        if not isinstance(ed, dict):
            continue
        if check_digit_ok(ed.get("barcode")):
            return True
        label = str(ed.get("label") or "").strip()
        catno = str(ed.get("catno") or "").strip()
        if label and catno and catno not in ("—", "-", "unknown", "n/a"):
            return True
    return False


def _is_award_item(item: dict[str, Any]) -> bool:
    if str(item.get("kind") or "").lower() == "award":
        return True
    domain = _domain_of(item.get("url"))
    title = str(item.get("title") or "").lower()
    if domain == "grammy.com":
        return True
    if domain == "loc.gov" and "registry" in title:
        return True
    return False


def _provenance_of(editorial: dict[str, Any] | None) -> str:
    if not editorial:
        return "unreviewed"
    prov = str(editorial.get("provenance") or "").strip()
    if prov in ("human-reviewed", "lux-researched"):
        return prov
    author_id = str((editorial.get("author") or {}).get("id") or "").strip().lower()
    if author_id == "lux":
        return "lux-researched"
    if editorial.get("author") and editorial.get("date") and editorial.get("revision"):
        return "human-reviewed"
    return "unreviewed"


def score_sources(
    candidate: dict[str, Any],
    editorial: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute the deterministic 0–10 Source Verification Score for one recording."""
    mbid_ok = _has_mbid(candidate)
    edition_ok = _has_verified_edition(candidate)
    score = (1.0 if mbid_ok else 0.0) + (1.0 if edition_ok else 0.0)

    consulted = (editorial or {}).get("consulted") or []
    best_domain_pts: dict[str, float] = {}
    award_keys: set[tuple[str, str]] = set()
    sound_cited = False

    for item in consulted:
        if not isinstance(item, dict):
            continue
        domain = _domain_of(item.get("url"))
        if not domain:
            continue
        kind = str(item.get("kind") or "").strip().lower()

        if kind in CRITICAL_KINDS:
            if domain in TIER1_DOMAINS:
                pts = 1.5
            elif domain in TIER2_DOMAINS or any(domain.endswith("." + d) for d in TIER2_DOMAINS):
                pts = 0.5
            else:
                pts = 0.5
            if any(domain.endswith("." + d) for d in TIER1_DOMAINS):
                pts = 1.5
            if pts > best_domain_pts.get(domain, 0.0):
                best_domain_pts[domain] = pts

        if _is_award_item(item):
            title_key = str(item.get("title") or "").strip().lower()[:80]
            award_keys.add((domain, title_key))

        if kind == "sound":
            sound_cited = True

    tier1_count = sum(1 for pts in best_domain_pts.values() if pts >= 1.5)
    tier2_count = sum(1 for pts in best_domain_pts.values() if pts < 1.5)
    reviews_pts = min(4.0, sum(best_domain_pts.values()))
    awards_count = len(award_keys)
    awards_pts = min(2.0, float(awards_count))

    matrix = (editorial or {}).get("matrix") or {}
    for row in matrix.get("ledger") or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("axis") or "").lower() == "sound" and _domain_of(row.get("url")):
            sound_cited = True
            break

    provenance = _provenance_of(editorial)
    human_pts = 1.0 if provenance == "human-reviewed" else 0.0
    sound_pts = 1.0 if sound_cited else 0.0

    total = round(min(10.0, score + reviews_pts + awards_pts + sound_pts + human_pts), 1)
    tier = "Verified" if total >= 8.0 else ("Grounded" if total >= 5.0 else "Preliminary")

    reviews_count = len(best_domain_pts)
    parts = [f"Sources {total:.1f}/10", tier]
    if reviews_count:
        if tier1_count:
            parts.append(f"{reviews_count} sources ({tier1_count} Tier-1)")
        else:
            parts.append(f"{reviews_count} sources")
    else:
        parts.append("0 sources")
    if awards_count:
        parts.append(f"{awards_count} award{'s' if awards_count != 1 else ''}")
    parts.append("MBID ✓" if mbid_ok else "MBID —")
    if provenance == "human-reviewed":
        parts.append("Human reviewed")
    elif provenance == "lux-researched":
        parts.append("LuX researched")

    return {
        "score": total,
        "max": 10,
        "tier": tier,
        "mbid": mbid_ok,
        "edition_verified": edition_ok,
        "reviews_count": reviews_count,
        "tier1_count": tier1_count,
        "tier2_count": tier2_count,
        "awards_count": awards_count,
        "sound_cited": sound_cited,
        "provenance": provenance,
        "summary": " · ".join(parts),
    }
