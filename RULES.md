# Classical Music Recording Catalogue — Rules

This project is an open-source critical guide in the spirit of the *Dictionnaire des disques Diapason*: short, comparative reviews of historical and meaningful classical recordings, backed by verifiable discographic facts.

All earlier sprint, role, and multi-layer governance docs are archived under `docs/archive/`. These **five rules** govern everything in the repository.

---

## 1. Two Axes, Never Conflated
Every reviewed recording separates two independent judgements:
- **Interpretation** (`1–5`): belongs to the recorded performance and never changes.
- **Sound** (`1–5`): belongs to the specific edition, pressing, or remastering.

The site renders these as a derived **3×3 Morningstar box**, **1–3 stars**, and an optional **Référence** pick (at most one primary Référence per work unless contrasting distinct traditions such as period vs. modern instruments).

## 2. Comparative *Guide des disques* Prose
Write in the tradition of the *Guide des disques*: concise, opinionated, and comparative by reflex. Never review a recording in isolation — place it against sibling interpretations (`compared_with`) and explain what it does that alternatives do not.

## 3. Grounded Facts & Verified Links Only
- Every `mbid` (`release-group` or `release`) and `barcode` must come verbatim from the MusicBrainz API and pass check-digit validation. Never invent an MBID.
- Every URL in `consulted` or `matrix.ledger` must be discovered via real search and pass a live `HTTP 200` check before commit.
- Cover images are hotlinked only from the Cover Art Archive (`coverartarchive.org`); never rehost or commit image binaries.

## 4. Open-Source Copyright Hygiene
- Never copy/paste review paragraphs or scrape paywalled sites.
- Write original comparative commentary; keep any optional `quotes` strictly under 25 words with full attribution (`quoted_author`, `publication`, `locator`).
- Code is MIT · factual catalogue data is CC0 · editorial prose is CC BY-SA 4.0.

## 5. Honest Provenance & Source Verification Score (0–10)
Every editorial entry declares its `provenance` (`"lux-researched"` or `"human-reviewed"`) and earns a deterministic **Source Verification Score (`0–10`)** at build time (`engine/verify_sources.py`):
- **Discographic identity (2 pts):** `+1` grounded MBID · `+1` verified edition (`label` + `catno` or valid EAN/UPC barcode).
- **Independent critical sources (4 pts):** distinct live `HTTP 200` review/reference domains (`+1.5` Tier-1, `+0.5` Tier-2, capped at `4.0`).
- **Awards & standing (2 pts):** `+1` per verified major award or national registry citation (capped at `2.0`).
- **Sound / transfer evidence (1 pt):** `+1` when a verified link documents transfer, mastering, or sound quality.
- **Human spot-check (1 pt):** `+1` when `provenance == "human-reviewed"`.

Tiers: **Verified** (`8.0–10.0`) · **Grounded** (`5.0–7.9`) · **Preliminary** (`< 5.0`).
No affiliate links, no advertising, and no hidden ratings.
