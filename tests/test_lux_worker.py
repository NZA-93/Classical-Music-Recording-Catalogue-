"""Unit tests for tools.lux_worker (preemption, MBID grounding, SearXNG/HTTP verification, drafting)."""

from __future__ import annotations

import email.message
import io
import json
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.lux_worker.llm import LuXClient, extract_json_object  # noqa: E402
from tools.lux_worker.musicbrainz import MusicBrainzClient  # noqa: E402
from tools.lux_worker.pipeline import (  # noqa: E402
    RunConfig,
    WorkerState,
    draft_works,
    parse_deadline,
    resolve_identities,
)
from tools.lux_worker.search import SearchVerifier, is_blocked_url  # noqa: E402


class _FakeResp:
    def __init__(self, payload: bytes | str, status: int = 200, url: str = ""):
        self._data = payload.encode("utf-8") if isinstance(payload, str) else payload
        self.status = status
        self._url = url

    def read(self) -> bytes:
        return self._data

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestExtractAndDomainFilter(unittest.TestCase):
    def test_extract_strips_think_and_fences(self):
        raw = "<think>long reasoning</think>\n```json\n{\"decision\": \"accept\", \"mbid\": null}\n```"
        self.assertEqual(extract_json_object(raw), {"decision": "accept", "mbid": None})

    def test_blocked_retail_domains(self):
        self.assertTrue(is_blocked_url("https://www.otto.de/product/123"))
        self.assertTrue(is_blocked_url("https://www.amazon.de/dp/B000"))
        self.assertFalse(is_blocked_url("https://www.gramophone.co.uk/review/beethoven-5"))

    def test_parse_deadline_rolls_over_midnight(self):
        now = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc)
        dl = parse_deadline("06:45", now=now)
        self.assertEqual(dl.day, 9)
        self.assertEqual((dl.hour, dl.minute), (6, 45))


class TestPreemptionAndHeaders(unittest.TestCase):
    def test_503_preemption_retries_with_background_and_code_headers(self):
        seen_headers: list[dict[str, str]] = []
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            seen_headers.append({k.lower(): v for k, v in req.header_items()})
            calls["n"] += 1
            if calls["n"] == 1:
                hdrs = email.message.Message()
                hdrs["Retry-After"] = "1"
                raise urllib.error.HTTPError(req.full_url, 503, "Busy", hdrs, io.BytesIO(b""))
            reply = {"decision": "accept", "mbid": "11111111-1111-1111-1111-111111111111"}
            return _FakeResp(json.dumps({"choices": [{"message": {"content": json.dumps(reply)}}]}))

        llm = LuXClient(api_base="http://127.0.0.1:8080/v1", priority="background")
        with tempfile.TemporaryDirectory() as td, patch("urllib.request.urlopen", side_effect=fake_urlopen):
            td_p = pathlib.Path(td)
            seed = {
                "works": [
                    {
                        "id": "beethoven/sym5",
                        "composer": "Ludwig van Beethoven",
                        "title": "Symphony No. 5",
                        "catalogue": "Op. 67",
                        "candidates": [
                            {"id": "beethoven/sym5/0", "director": "Carlos Kleiber", "label": "DG", "year": "1975"}
                        ],
                    }
                ]
            }

            class FakeMB(MusicBrainzClient):
                def search_release_groups(self, *a, **kw):
                    return [{"mbid": "11111111-1111-1111-1111-111111111111", "title": "Symphony No. 5", "secondary_types": []}]

                def lookup_releases(self, *a, **kw):
                    return [{"mbid": "22222222-2222-2222-2222-222222222222", "label": "DG", "date": "1975", "catno": "447 400-2", "barcode": "028944740028", "format": "CD"}]

                def has_caa_cover(self, *a, **kw):
                    return True

            sleeps: list[float] = []
            counters = {"preemptions": 0}
            cfg = RunConfig(repo=td_p, state_dir=td_p / "state", max_identities=5)
            res = resolve_identities(
                seed,
                WorkerState(td_p / "state/state.json"),
                cfg,
                llm,
                FakeMB(td_p / "mb"),
                now_fn=lambda: datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc),
                sleep_fn=sleeps.append,
                counters=counters,
            )
            self.assertEqual(counters["preemptions"], 1)
            self.assertEqual(sleeps, [1.0])
            self.assertEqual(len(seen_headers), 2)
            self.assertEqual(seen_headers[0]["x-priority"], "background")
            self.assertEqual(seen_headers[0]["x-lux-profile"], "code")
            self.assertEqual(len(res["resolved"]), 1)
            cand = seed["works"][0]["candidates"][0]
            self.assertEqual(cand["mbid"], "11111111-1111-1111-1111-111111111111")
            self.assertEqual(cand["editions"][0]["cover_mbid"], "22222222-2222-2222-2222-222222222222")


class TestSearchVerifyAndDrafting(unittest.TestCase):
    def test_draft_uses_verified_urls_only_and_caps_reference(self):
        def fake_urlopen(req, timeout=None):
            url = req.full_url
            if url.startswith("http://127.0.0.1:8888/search"):
                data = {
                    "results": [
                        {"url": "https://www.otto.de/ad", "title": "Ad", "content": ""},
                        {"url": "https://www.gramophone.co.uk/review/kleiber", "title": "Gramophone Review", "content": "Historic 1975 Vienna performance."},
                        {"url": "https://dead.example.com/404", "title": "Dead", "content": ""},
                    ]
                }
                return _FakeResp(json.dumps(data), 200, url)
            if url == "https://www.gramophone.co.uk/review/kleiber":
                return _FakeResp("", 200, url)
            if url == "https://dead.example.com/404":
                raise urllib.error.HTTPError(url, 404, "Not Found", email.message.Message(), io.BytesIO(b""))
            if url.endswith("/chat/completions"):
                payload = json.loads(req.data.decode("utf-8"))
                sys_msg = payload["messages"][0]["content"]
                if "selected_ids" in sys_msg:
                    out = {"selected_ids": ["beethoven/sym5/0", "beethoven/sym5/1"]}
                else:
                    user_obj = json.loads(payload["messages"][1]["content"])
                    src_url = user_obj["verified_sources"][0]["url"]
                    out = {
                        "stars": 3,
                        "reference": True,
                        "compared_with": ["beethoven/sym5/1"],
                        "text": "Kleiber's 1975 Vienna Fifth remains taut and electric, cutting deeper into the rhythmic motif than Karajan's Berlin cycles.",
                        "interpretation": 5,
                        "sound": 4,
                        "ledger": [
                            {"axis": "interpretation", "tier": "A", "title": "Review", "url": src_url, "note": "Verified review."},
                            {"axis": "sound", "tier": "A", "title": "Hallucinated", "url": "https://fake.example.com/404", "note": "Should be stripped."},
                        ],
                    }
                return _FakeResp(json.dumps({"choices": [{"message": {"content": json.dumps(out)}}]}), 200, url)
            raise AssertionError(f"unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as td, patch("urllib.request.urlopen", side_effect=fake_urlopen):
            td_p = pathlib.Path(td)
            repo = td_p / "repo"
            (repo / "data/editorial").mkdir(parents=True)
            seed = {
                "works": [
                    {
                        "id": "beethoven/sym5",
                        "composer": "Ludwig van Beethoven",
                        "title": "Symphony No. 5",
                        "catalogue": "Op. 67",
                        "candidates": [
                            {"id": "beethoven/sym5/0", "director": "Carlos Kleiber", "ensemble": "Vienna Philharmonic", "label": "DG", "year": "1975", "mbid": "11111111-1111-1111-1111-111111111111"},
                            {"id": "beethoven/sym5/1", "director": "Herbert von Karajan", "ensemble": "Berlin Philharmonic", "label": "DG", "year": "1962", "mbid": "33333333-3333-3333-3333-333333333333"},
                        ],
                        "assessed": [],
                    }
                ]
            }
            verifier = SearchVerifier(td_p / "sx", searx_base="http://127.0.0.1:8888", min_interval=0.0)
            llm = LuXClient(api_base="http://127.0.0.1:8080/v1")
            cfg = RunConfig(repo=repo, state_dir=td_p / "state", max_works=1)
            counters = {"preemptions": 0}
            res = draft_works(
                seed,
                repo,
                WorkerState(td_p / "state/state.json"),
                cfg,
                llm,
                verifier,
                now_fn=lambda: datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc),
                sleep_fn=lambda _: None,
                counters=counters,
            )
            self.assertEqual(len(res["drafted"]), 1)
            ed_file = repo / "data/editorial/beethoven_sym5.json"
            self.assertTrue(ed_file.exists())
            doc = json.loads(ed_file.read_text(encoding="utf-8"))
            self.assertEqual(len(doc["entries"]), 2)
            e0 = doc["entries"][0]
            self.assertEqual(e0["provenance"], "lux-researched")
            refs = [e for e in doc["entries"] if e["reference"]]
            self.assertEqual(len(refs), 1)
            self.assertEqual(len(e0["matrix"]["ledger"]), 1)
            self.assertNotIn("fake.example.com", json.dumps(e0))
            self.assertNotIn("otto.de", json.dumps(e0))
            self.assertNotIn("dead.example.com", json.dumps(e0))

    def test_llm_client_tracks_telemetry(self):
        import io
        from unittest.mock import patch
        from tools.lux_worker.llm import LuXClient, PreemptedError

        client = LuXClient(api_base="http://127.0.0.1:8080/v1", default_model="lux-code")

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        ok_payload = json.dumps({
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160},
        }).encode("utf-8")

        with patch("urllib.request.urlopen", return_value=_Resp(ok_payload)):
            out = client.chat_json("sys", "usr")
        self.assertEqual(out, {"ok": True})

        with patch("urllib.request.urlopen", return_value=_Resp(b"")):
            with self.assertRaises(PreemptedError):
                client.chat_json("sys", "usr", model="lux-code-think")

        snap = client.stats_snapshot()
        self.assertEqual(snap["calls_total"], 2)
        self.assertEqual(snap["calls_ok"], 1)
        self.assertEqual(snap["calls_preempted"], 1)
        self.assertEqual(snap["calls_error"], 0)
        self.assertEqual(snap["prompt_tokens"], 120)
        self.assertEqual(snap["completion_tokens"], 40)
        self.assertEqual(snap["total_tokens"], 160)
        self.assertIn("lux-code", snap["by_model"])
        self.assertIn("lux-code-think", snap["by_model"])

    def test_digest_renders_telemetry_section(self):
        from tools.lux_worker.pipeline import _render_digest

        md = _render_digest(
            stamp="2026-12-09",
            dry_run=False,
            id_res={"resolved": [], "flagged": [], "covers_added": 0},
            draft_res={"drafted": [], "errors": []},
            cat_works=[],
            checks={"validate_ok": True, "test_ok": True, "site_ok": True},
            counters={"preemptions": 0},
            telemetry={
                "duration_seconds": 178.4,
                "phases_seconds": {"identities": 42.1, "drafting": 130.0, "checks": 6.3},
                "llm": {
                    "calls_total": 12,
                    "calls_ok": 12,
                    "calls_preempted": 0,
                    "calls_error": 0,
                    "prompt_tokens": 15000,
                    "completion_tokens": 3000,
                    "total_tokens": 18000,
                    "llm_seconds": 150.0,
                    "avg_tok_per_sec": 20.0,
                    "by_model": {
                        "lux-code": {"calls": 8, "ok": 8, "prompt_tokens": 8000, "completion_tokens": 1000, "llm_seconds": 50.0, "avg_tok_per_sec": 20.0},
                    },
                },
            },
        )
        self.assertIn("## LuX Performance & Telemetry", md)
        self.assertIn("178.4s", md)
        self.assertIn("15000 prompt + 3000 completion = 18000 tokens", md)
        self.assertIn("`lux-code`", md)


if __name__ == "__main__":
    unittest.main()
