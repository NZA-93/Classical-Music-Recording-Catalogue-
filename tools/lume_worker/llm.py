"""OpenAI-compatible HTTP client with background priority and preemption handling.

Every request carries `X-Priority: background`.
If the local proxy aborts the request with HTTP 503 (+ optional `Retry-After`)
or closes the connection while the user is actively chatting, this client raises
`PreemptedError` — never treating preemption as a terminal item failure.
"""

from __future__ import annotations

import email.utils
import http.client
import json
import os
import re
import socket
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional

from . import DEFAULT_API_BASE, DEFAULT_MODEL, VERSION


class PreemptedError(Exception):
    """Raised when the local proxy preempts a background LLM request."""

    def __init__(self, reason: str, retry_after: Optional[float] = None):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class LLMError(Exception):
    """Raised for non-preemption LLM or protocol errors."""


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date)."""
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(0.0, secs)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError):
        return None


def _is_connection_preemption(exc: BaseException) -> bool:
    """True when the proxy severed/aborted the connection to prioritize user chat."""
    if isinstance(
        exc,
        (
            http.client.RemoteDisconnected,
            http.client.IncompleteRead,
            http.client.BadStatusLine,
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
            EOFError,
        ),
    ):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, BaseException) and _is_connection_preemption(reason):
            return True
        msg = str(reason).lower()
        if any(
            token in msg
            for token in (
                "remote end closed",
                "connection reset",
                "connection aborted",
                "broken pipe",
                "unexpected eof",
                "eof occurred",
            )
        ):
            return True
    if isinstance(exc, OSError):
        msg = str(exc).lower()
        if any(
            token in msg
            for token in ("connection reset", "broken pipe", "connection aborted")
        ):
            return True
    return False


_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S | re.I)


def extract_json_object(content: str) -> dict[str, Any]:
    """Parse a JSON object from an LLM reply (plain or ```json fenced)."""
    text = (content or "").strip()
    if not text:
        raise LLMError("empty LLM response")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    match = _FENCE_RE.search(text)
    if match:
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise LLMError(f"invalid JSON from LLM: {exc}") from exc

    raise LLMError("LLM reply did not contain a JSON object")


class OpenAICompatClient:
    """Stdlib OpenAI-compatible `/chat/completions` client."""

    def __init__(
        self,
        api_base: str = DEFAULT_API_BASE,
        model: str = DEFAULT_MODEL,
        *,
        api_key: Optional[str] = None,
        timeout: float = 120.0,
        temperature: float = 0.0,
    ):
        self.api_base = (api_base or DEFAULT_API_BASE).rstrip("/")
        self.model = model or DEFAULT_MODEL
        self.api_key = api_key if api_key is not None else os.environ.get("LUME_API_KEY")
        self.timeout = timeout
        self.temperature = temperature

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int = 800,
    ) -> dict[str, Any]:
        """Send one background-priority chat completion and return parsed JSON."""
        url = f"{self.api_base}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": VERSION,
            "X-Priority": "background",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                if exc.code in (503, 429):
                    retry_hdr = exc.headers.get("Retry-After") if exc.headers else None
                    retry_after = parse_retry_after(retry_hdr)
                    raise PreemptedError(
                        f"http_{exc.code}", retry_after=retry_after
                    ) from exc
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    pass
                raise LLMError(f"HTTP {exc.code}: {detail}") from exc
            finally:
                exc.close()
        except (socket.timeout, TimeoutError) as exc:
            raise PreemptedError("timeout", retry_after=None) from exc
        except Exception as exc:
            if _is_connection_preemption(exc):
                raise PreemptedError("connection_closed", retry_after=None) from exc
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMError(f"non-JSON response from endpoint: {exc}") from exc

        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise LLMError("endpoint response missing choices[0]")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        return extract_json_object(content)
