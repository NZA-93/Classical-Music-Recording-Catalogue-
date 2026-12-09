"""Preemption-safe OpenAI-compatible HTTP client for local LuX gateway."""

from __future__ import annotations

import email.utils
import http.client
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional

from . import DEFAULT_API_BASE, DEFAULT_FAST_MODEL, VERSION


class PreemptedError(Exception):
    """Raised when LuX preempts a background request for interactive user chat."""

    def __init__(self, reason: str, retry_after: Optional[float] = None):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class LLMError(Exception):
    """Raised for non-preemption LLM or JSON protocol errors."""


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _is_connection_preemption(exc: BaseException) -> bool:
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
            tok in msg
            for tok in (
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
        if any(tok in msg for tok in ("connection reset", "broken pipe", "connection aborted")):
            return True
    return False


_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)
_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S | re.I)


def extract_json_object(content: str) -> dict[str, Any]:
    """Parse a JSON object from an LLM reply, stripping <think> blocks or code fences."""
    text = _THINK_RE.sub("", content or "").strip()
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


class LuXClient:
    """OpenAI-compatible client tuned for local LuX (`X-LuX-Profile: code`)."""

    def __init__(
        self,
        api_base: str = DEFAULT_API_BASE,
        default_model: str = DEFAULT_FAST_MODEL,
        *,
        priority: str = "background",
        api_key: Optional[str] = None,
        timeout: float = 180.0,
        temperature: float = 0.2,
    ):
        self.api_base = (api_base or DEFAULT_API_BASE).rstrip("/")
        self.default_model = default_model or DEFAULT_FAST_MODEL
        self.priority = priority
        self.api_key = api_key if api_key is not None else os.environ.get("LUX_API_KEY")
        self.timeout = timeout
        self.temperature = temperature
        self.reset_stats()

    def reset_stats(self) -> None:
        self._stats: dict[str, Any] = {
            "calls_total": 0,
            "calls_ok": 0,
            "calls_preempted": 0,
            "calls_error": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "llm_seconds": 0.0,
            "ok_llm_seconds": 0.0,
            "by_model": {},
        }

    def _record_call(
        self,
        model_name: str,
        elapsed: float,
        outcome: str,
        usage: Optional[dict[str, Any]] = None,
    ) -> None:
        s = self._stats
        s["calls_total"] += 1
        s["llm_seconds"] += elapsed
        if outcome == "ok":
            s["calls_ok"] += 1
            s["ok_llm_seconds"] += elapsed
        elif outcome == "preempted":
            s["calls_preempted"] += 1
        else:
            s["calls_error"] += 1

        pt = int((usage or {}).get("prompt_tokens") or 0)
        ct = int((usage or {}).get("completion_tokens") or 0)
        tt = int((usage or {}).get("total_tokens") or (pt + ct))
        s["prompt_tokens"] += pt
        s["completion_tokens"] += ct
        s["total_tokens"] += tt

        m = s["by_model"].setdefault(
            model_name,
            {
                "calls": 0,
                "ok": 0,
                "preempted": 0,
                "errors": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "llm_seconds": 0.0,
                "ok_llm_seconds": 0.0,
            },
        )
        m["calls"] += 1
        m["llm_seconds"] += elapsed
        if outcome == "ok":
            m["ok"] += 1
            m["ok_llm_seconds"] += elapsed
        elif outcome == "preempted":
            m["preempted"] += 1
        else:
            m["errors"] += 1
        m["prompt_tokens"] += pt
        m["completion_tokens"] += ct

    def stats_snapshot(self) -> dict[str, Any]:
        s = self._stats
        ok_s = s["ok_llm_seconds"]
        avg_tps = round(s["completion_tokens"] / ok_s, 1) if ok_s > 0 and s["completion_tokens"] > 0 else 0.0
        by_model = {}
        for name, m in s["by_model"].items():
            m_ok_s = m["ok_llm_seconds"]
            m_tps = round(m["completion_tokens"] / m_ok_s, 1) if m_ok_s > 0 and m["completion_tokens"] > 0 else 0.0
            by_model[name] = {
                "calls": m["calls"],
                "ok": m["ok"],
                "preempted": m["preempted"],
                "errors": m["errors"],
                "prompt_tokens": m["prompt_tokens"],
                "completion_tokens": m["completion_tokens"],
                "llm_seconds": round(m["llm_seconds"], 2),
                "avg_tok_per_sec": m_tps,
            }
        return {
            "calls_total": s["calls_total"],
            "calls_ok": s["calls_ok"],
            "calls_preempted": s["calls_preempted"],
            "calls_error": s["calls_error"],
            "prompt_tokens": s["prompt_tokens"],
            "completion_tokens": s["completion_tokens"],
            "total_tokens": s["total_tokens"],
            "llm_seconds": round(s["llm_seconds"], 2),
            "avg_tok_per_sec": avg_tps,
            "by_model": by_model,
        }

    def health(self) -> bool:
        base = self.api_base[:-3] if self.api_base.endswith("/v1") else self.api_base
        req = urllib.request.Request(f"{base}/health", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        model: Optional[str] = None,
        max_tokens: int = 1600,
        temperature: Optional[float] = None,
    ) -> dict[str, Any]:
        model_name = model or self.default_model
        url = f"{self.api_base}/chat/completions"
        payload = {
            "model": model_name,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": VERSION,
            "X-LuX-Profile": "code",
        }
        if self.priority and self.priority.lower() == "background":
            headers["X-Priority"] = "background"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            elapsed = time.monotonic() - t0
            try:
                if exc.code in (503, 429):
                    self._record_call(model_name, elapsed, "preempted")
                    retry_hdr = exc.headers.get("Retry-After") if exc.headers else None
                    raise PreemptedError(
                        f"http_{exc.code}", retry_after=parse_retry_after(retry_hdr)
                    ) from exc
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    pass
                self._record_call(model_name, elapsed, "error")
                raise LLMError(f"HTTP {exc.code}: {detail}") from exc
            finally:
                exc.close()
        except (socket.timeout, TimeoutError) as exc:
            self._record_call(model_name, time.monotonic() - t0, "preempted")
            raise PreemptedError("timeout", retry_after=None) from exc
        except Exception as exc:
            elapsed = time.monotonic() - t0
            if _is_connection_preemption(exc):
                self._record_call(model_name, elapsed, "preempted")
                raise PreemptedError("connection_closed", retry_after=None) from exc
            self._record_call(model_name, elapsed, "error")
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc

        elapsed = time.monotonic() - t0
        if not raw or not raw.strip():
            self._record_call(model_name, elapsed, "preempted")
            raise PreemptedError("empty_response", retry_after=5.0)

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            self._record_call(model_name, elapsed, "error")
            raise LLMError(f"non-JSON response from endpoint: {exc}") from exc

        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            self._record_call(model_name, elapsed, "error")
            raise LLMError("endpoint response missing choices[0]")
        content = (choices[0].get("message") or {}).get("content") or ""
        try:
            parsed = extract_json_object(content)
        except LLMError:
            self._record_call(model_name, elapsed, "error", data.get("usage"))
            raise
        self._record_call(model_name, elapsed, "ok", data.get("usage"))
        return parsed
