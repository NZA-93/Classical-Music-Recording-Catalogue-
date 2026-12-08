# Classical Music Recording Catalogue

An open-source critical guide to historical and meaningful classical music recordings in the spirit of the *Dictionnaire des disques Diapason*.

- **Comparative reviews:** Each work pairs landmark recordings side by side with **Interpretation** (`1–5`) and **Sound** (`1–5`) ratings rendered as a 3×3 Morningstar box, 1–3 stars, and optional **Référence**.
- **Quantifiable Source Verification (`0–10`):** Every card computes a deterministic `0–10` score from grounded MusicBrainz IDs, valid barcodes, verified award citations, sound/transfer links, and live HTTP-checked external criticism (`Verified` / `Grounded` / `Preliminary`).
- **Overnight LuX Offload:** Local LLM research (`tools/lux_worker`, using local Qwen4 on LuX + local SearXNG + MusicBrainz) resolves discographies, verifies public links, and drafts comparative entries overnight onto a review PR (`lux/nightly-YYYY-MM-DD`).

## Layout

```text
data/seed.json          Works, candidate recordings, MBIDs, editions, barcodes (CC0)
data/editorial/*.json   Comparative reviews, 3×3 matrix scores, verified links (CC BY-SA 4.0)
engine/                 verify_sources.py (0–10 score) + build_catalogue.py + seed_catalogue.py
site/                   Static GitHub Pages generator -> docs/
agents/validate.py      Fast CI gate (schema, UUIDs, barcodes, anti-copy-paste)
tools/lux_worker/       Overnight local LuX worker + Morning Digest + PR publisher
tests/                  Python stdlib unittest suite
```

## Quick Start

Python 3.11+ (stdlib only — zero third-party packages).

```bash
make all        # compute source verification scores + render docs/
make test       # run unit tests
make validate   # run fast CI checks
```

See [RULES.md](RULES.md) for the five governing rules and [CONTRIBUTING.md](CONTRIBUTING.md) to add or review recordings.
