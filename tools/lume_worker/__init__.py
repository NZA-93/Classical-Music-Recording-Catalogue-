"""Local background LLM worker for Critical Discography (stdlib only, Python 3.11+).

Runs against a local OpenAI-compatible proxy on macOS/Linux, always tagging
requests with `X-Priority: background` and yielding cleanly on HTTP 503 /
connection-close preemption. Writes append-only JSONL to an external outbox;
never commits, pushes, or writes scores/stars/Référence/editorial prose.
"""

from __future__ import annotations

VERSION = "lume-worker/1.0"
DEFAULT_API_BASE = "http://127.0.0.1:8080/v1"
DEFAULT_MODEL = "qwen4-35b-a3b-lite:vote3"
DEFAULT_OUTBOX = "~/lume-catalogue/outbox"
DEFAULT_CONTACT = "lume-worker@example.invalid"
OUTBOX_SCHEMA = "lume-outbox/1"
