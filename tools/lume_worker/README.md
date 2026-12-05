# `tools.lume_worker` — Local Background LLM Worker

Stdlib-only (Python 3.11+) background worker designed for Nicolò's Mac mini against a local OpenAI-compatible proxy (`http://127.0.0.1:8080/v1`, default model `qwen4-35b-a3b-lite:vote3`).

## Guardrails

- Sends `X-Priority: background` on every LLM request.
- Treats HTTP `503` (honouring `Retry-After`) and abrupt connection closes as **preemption**, never item failure: backs off and retries the same item later without skipping it.
- Queries MusicBrainz at ≤1 req/s with a proper `User-Agent` and an on-disk cache under `<outbox>/cache/musicbrainz/`.
- Never invents MBIDs (`unsure` is the default if evidence is weak or an MBID is not grounded in MusicBrainz results).
- Never writes scores, stars, Référence, matrices, or editorial prose.
- Writes append-only JSONL to `<outbox>/YYYY-MM-DD/*.jsonl` plus `summary.json`. Never commits, pushes, or writes into `data/`.

## CLI

Run overnight until 07:00 local time (resumable via `<outbox>/state.json`):

```bash
python3 -m tools.lume_worker run \
  --until 07:00 \
  --repo /path/to/Classical-Music-Recording-Catalogue- \
  --outbox ~/lume-catalogue/outbox
```

Validate an outbox (schema, MBID format & grounding, no prose/verdict fields):

```bash
python3 -m tools.lume_worker review --outbox ~/lume-catalogue/outbox
```

Export human-approved items into the repository's `proposals/` format:

```bash
python3 -m tools.lume_worker export \
  --outbox ~/lume-catalogue/outbox \
  --repo /path/to/Classical-Music-Recording-Catalogue- \
  --approved ~/lume-catalogue/approved.json
```
