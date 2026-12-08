# Contributing

Contributions of factual discographic corrections, transfer/sound comparisons, and comparative reviews are welcome via pull request.

## Adding or Reviewing an Entry
1. Read [RULES.md](RULES.md) (especially the two-axis model, grounded links, and copyright hygiene).
2. Add or update works/recordings in `data/seed.json` (or via `engine/seed_catalogue.py`, which merges non-destructively with `make seed`).
3. Add or refine comparative reviews in `data/editorial/<work_anchor>.json` using `data/editorial/_SCHEMA.json`.
   - Set `"provenance": "human-reviewed"` on human-authored or human-spot-checked entries.
   - Include live, verifiable URLs in `"consulted"` so the Source Verification Score (`0–10`) reflects real evidence.
4. Run checks locally before opening a PR:

```bash
make validate
make test
make all
```

No third-party dependencies are needed.
