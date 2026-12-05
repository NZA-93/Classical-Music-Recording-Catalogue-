"""Tests for tools/lume_worker (mocked local OpenAI proxy + mocked MusicBrainz)."""

from __future__ import annotations

import http.server
import io
import json
import pathlib
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

from tools.lume_worker.jobs import RunConfig, run_worker
from tools.lume_worker.llm import OpenAICompatClient, PreemptedError, extract_json_object
from tools.lume_worker.musicbrainz import MusicBrainzClient
from tools.lume_worker.review_export import export_outbox, review_outbox
from tools.lume_worker.schema import is_valid_mbid, validate_record
from tools.lume_worker.state import parse_deadline

ROOT = pathlib.Path(__file__).resolve().parent.parent

MBID_A = "11111111-2222-3333-4444-555555555555"
MBID_B = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
MBID_HALLUCINATED = "99999999-8888-7777-6666-555555555555"


class _FakeClock:
    def __init__(self, start: datetime):
        self.current = start
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.current = self.current + timedelta(seconds=seconds)


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any]):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        self._buf.close()


def _make_mock_mb(cache_dir: pathlib.Path, *, min_interval: float = 1.05):
    calls: list[tuple[str, str]] = []
    sleeps: list[float] = []
    mono_state = [100.0]

    def fake_mono() -> float:
        return mono_state[0]

    def fake_sleep(secs: float) -> None:
        sleeps.append(secs)
        mono_state[0] += secs

    def fake_opener(req, timeout=15.0):
        ua = req.get_header("User-agent") or req.get_header("User-Agent") or ""
        calls.append((req.full_url, ua))
        url = req.full_url
        if f"/release-group/{MBID_A}" in url:
            return _FakeHTTPResponse({
                "id": MBID_A,
                "title": "Brandenburg Concertos",
                "first-release-date": "1982",
                "primary-type": "Album",
                "secondary-types": [],
                "disambiguation": "",
                "artist-credit": [{"name": "Trevor Pinnock"}, {"name": "The English Concert"}],
            })
        if "/release?" in url and MBID_A in url:
            return _FakeHTTPResponse({
                "releases": [{
                    "id": "22222222-3333-4444-5555-666666666666",
                    "title": "Brandenburg Concertos",
                    "date": "1982",
                    "country": "DE",
                    "barcode": "028941050021",
                    "label-info": [{"label": {"name": "Archiv Produktion"}, "catalog-number": "410 500-2"}],
                }]
            })
        if "/release-group/?" in url:
            return _FakeHTTPResponse({
                "release-groups": [
                    {
                        "id": MBID_A,
                        "title": "Brandenburg Concertos",
                        "first-release-date": "1982",
                        "primary-type": "Album",
                        "score": 100,
                        "artist-credit": [{"name": "Trevor Pinnock"}],
                    },
                    {
                        "id": MBID_B,
                        "title": "Symphony No. 6, Pathétique",
                        "first-release-date": "1960",
                        "primary-type": "Album",
                        "score": 95,
                        "artist-credit": [{"name": "Yevgeny Mravinsky"}],
                    },
                ]
            })
        return _FakeHTTPResponse({"releases": [], "release-groups": []})

    client = MusicBrainzClient(
        cache_dir,
        contact="nicolo@example.invalid",
        min_interval=min_interval,
        sleep_fn=fake_sleep,
        monotonic_fn=fake_mono,
        opener=fake_opener,
    )
    return client, calls, sleeps


def _build_fixture_repo(base: pathlib.Path) -> pathlib.Path:
    (base / "data" / "statements" / "bach").mkdir(parents=True)
    (base / "proposals").mkdir(parents=True)
    (base / "build").mkdir(parents=True)

    seed = {
        "schema": "seed/1",
        "composers": [{"id": "bach", "name": "Johann Sebastian Bach", "dates": "1685–1750", "works": 1}],
        "works": [
            {
                "id": "bach/brandenburg",
                "composer_id": "bach",
                "composer": "Johann Sebastian Bach",
                "composer_dates": "1685–1750",
                "title": "Brandenburg Concertos",
                "catalogue": "BWV 1046–1051",
                "year": "1721",
                "note": "Six concertos.",
                "status": "awaiting sources",
                "assessed": [],
                "candidates": [
                    {
                        "id": "bach/brandenburg/0",
                        "soloists": "Trevor Pinnock, harpsichord",
                        "director": "Trevor Pinnock",
                        "ensemble": "The English Concert",
                        "label": "Archiv",
                        "year": "1982",
                        "verified": False,
                        "mbid": None,
                        "status": "candidate",
                    },
                    {
                        "id": "bach/brandenburg/1",
                        "soloists": "",
                        "director": "Nikolaus Harnoncourt",
                        "ensemble": "Concentus Musicus Wien",
                        "label": "Teldec",
                        "year": "1964",
                        "verified": False,
                        "mbid": None,
                        "status": "candidate",
                    },
                    {
                        "id": "bach/brandenburg/2",
                        "soloists": "",
                        "director": "Yevgeny Mravinsky",
                        "ensemble": "Leningrad Philharmonic",
                        "label": "DG",
                        "year": "1960",
                        "verified": False,
                        "mbid": None,
                        "status": "candidate",
                    },
                ],
            }
        ],
        "totals": {"works": 1, "candidates": 3},
    }
    (base / "data" / "seed.json").write_text(json.dumps(seed, indent=2), encoding="utf-8")

    proposals = [
        {
            "target": "bach/brandenburg/0",
            "kind": "identity",
            "payload": {
                "mbid": MBID_A,
                "mb_title": "Brandenburg Concertos",
                "mb_first_release": "1982",
                "match_score": 100,
                "review_flags": [],
            },
            "source": "MusicBrainz",
            "provenance": "cited",
        },
        {
            "target": "bach/brandenburg/1",
            "kind": "identity",
            "payload": {
                "mbid": MBID_B,
                "mb_title": "Brandenburg Concertos",
                "mb_first_release": "1964",
                "match_score": 72,
                "review_flags": ["confidence 72 < 80"],
            },
            "source": "MusicBrainz",
            "provenance": "cited",
        },
    ]
    (base / "proposals" / "proposals-20261205.json").write_text(
        json.dumps(proposals, indent=2), encoding="utf-8"
    )

    decisions = {
        "schema": "review-decisions/1",
        "proposals": "proposals/proposals-20261205.json",
        "decisions": [
            {"target": "bach/brandenburg/0", "kind": "identity", "decision": "pending"},
            {"target": "bach/brandenburg/1", "kind": "identity", "decision": "pending"},
        ],
    }
    (base / "proposals" / "review-decisions.json").write_text(
        json.dumps(decisions, indent=2), encoding="utf-8"
    )

    stmts = [
        {
            "recording": "bach/brandenburg/0",
            "axis": "interpretation",
            "edition": None,
            "source": "Penguin Guide",
            "locator": None,
            "provenance": "attributed",
        }
    ]
    (base / "data" / "statements" / "bach" / "brandenburg.json").write_text(
        json.dumps(stmts, indent=2), encoding="utf-8"
    )
    (base / "build" / "catalogue.json").write_text(
        json.dumps({"works": []}), encoding="utf-8"
    )
    return base


class _ScriptedProxy:
    """Real local HTTP server simulating OpenAI proxy + 503 / socket-drop preemptions."""

    def __init__(self, script: list[dict[str, Any]]):
        self.script = list(script)
        self.seen_headers: list[dict[str, str]] = []
        self.seen_bodies: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                with parent._lock:
                    parent.seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                    parent.seen_bodies.append(json.loads(raw.decode("utf-8")))
                    step = parent.script.pop(0) if parent.script else {"status": 200, "content": "{}"}

                if step.get("drop"):
                    # Abruptly close socket to simulate user chat preemption.
                    self.connection.close()
                    return

                status = int(step.get("status", 200))
                self.send_response(status)
                for hk, hv in (step.get("headers") or {}).items():
                    self.send_header(hk, hv)
                self.send_header("Content-Type", "application/json")
                if status == 200:
                    body = json.dumps({
                        "choices": [{"message": {"content": step["content"]}}]
                    }).encode("utf-8")
                else:
                    body = json.dumps({"error": step.get("error", "busy")}).encode("utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def api_base(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)


class TestPreemptionAndHeaders(unittest.TestCase):
    def test_sends_background_priority_and_retries_same_item_on_503_and_drop(self):
        script = [
            # First call on bach/brandenburg/0 preempted with 503 + Retry-After: 7
            {"status": 503, "headers": {"Retry-After": "7"}},
            # Second call on the SAME item preempted by connection close
            {"drop": True},
            # Third call succeeds for bach/brandenburg/0
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "accept",
                    "mbid": MBID_A,
                    "evidence": [
                        "Performers match: Trevor Pinnock / The English Concert",
                        "Year and label match: Archiv Produktion 1982 (410 500-2)",
                    ],
                }),
            },
            # Fourth call on bach/brandenburg/1: LLM tries to hallucinate an MBID + stars
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "accept",
                    "mbid": MBID_HALLUCINATED,
                    "stars": 3,
                    "reference": True,
                    "evidence": ["Guessed MBID"],
                }),
            },
        ]
        proxy = _ScriptedProxy(script)
        try:
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                repo = _build_fixture_repo(root / "repo")
                outbox = root / "outbox"
                clock = _FakeClock(datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc))
                mb, mb_calls, mb_sleeps = _make_mock_mb(outbox / "cache" / "musicbrainz")
                llm = OpenAICompatClient(api_base=proxy.api_base, model="qwen4-35b-a3b-lite:vote3")
                cfg = RunConfig(
                    repo=repo,
                    outbox=outbox,
                    jobs=("identity",),
                    base_backoff=5.0,
                    max_backoff=30.0,
                )
                summary = run_worker(cfg, llm, mb, now_fn=clock.now, sleep_fn=clock.sleep)

                # Every request carried X-Priority: background.
                self.assertEqual(len(proxy.seen_headers), 4)
                for hdrs in proxy.seen_headers:
                    self.assertEqual(hdrs.get("x-priority"), "background")

                # Preemptions counted, backed off (7s from Retry-After, then 10s exponential),
                # and the exact same item (bach/brandenburg/0) was retried and never skipped.
                self.assertEqual(summary["preemptions"], 2)
                self.assertEqual(summary["errors"], 0)
                self.assertEqual(summary["counts"]["processed"], 2)
                self.assertEqual(clock.slept, [7.0, 10.0])

                # MusicBrainz enforced 1 req/s and cached across retries.
                self.assertTrue(all("CriticalDiscography-LumeWorker/1.0 (nicolo@example.invalid)" == ua for _, ua in mb_calls))
                self.assertGreater(mb.cache_hits, 0)
                self.assertTrue(all(s >= 1.0 for s in mb_sleeps))

                # Check append-only JSONL output & hallucinated-MBID guard.
                jsonl_path = outbox / "2026-12-05" / "identity.jsonl"
                lines = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertEqual(len(lines), 2)

                r0, r1 = lines
                self.assertEqual(r0["target"], "bach/brandenburg/0")
                self.assertEqual(r0["decision"], "accept")
                self.assertEqual(r0["mbid"], MBID_A)

                # Hallucinated MBID downgraded to unsure with mbid=None; stars/reference stripped!
                self.assertEqual(r1["target"], "bach/brandenburg/1")
                self.assertEqual(r1["decision"], "unsure")
                self.assertIsNone(r1["mbid"])
                self.assertNotIn("stars", r1)
                self.assertNotIn("reference", r1)

                # summary.json written cleanly.
                summary_file = json.loads((outbox / "2026-12-05" / "summary.json").read_text(encoding="utf-8"))
                self.assertEqual(summary_file["preemptions"], 2)
                self.assertEqual(summary_file["counts"]["identity_decisions"], {"accept": 1, "reject": 0, "unsure": 1})
        finally:
            proxy.close()


class TestDeadlineAndResume(unittest.TestCase):
    def test_parse_deadline_overnight_wraps_to_next_day(self):
        night = datetime(2026, 12, 5, 23, 30, tzinfo=timezone.utc)
        dl = parse_deadline("07:00", now=night)
        self.assertEqual(dl, datetime(2026, 12, 6, 7, 0, tzinfo=timezone.utc))

        early = datetime(2026, 12, 6, 2, 15, tzinfo=timezone.utc)
        dl2 = parse_deadline("07:00", now=early)
        self.assertEqual(dl2, datetime(2026, 12, 6, 7, 0, tzinfo=timezone.utc))

    def test_stops_at_deadline_and_resumes_exact_item_via_state_file(self):
        script = [
            # Run 1: completes item 0, then item 1 hits 503 with Retry-After beyond deadline
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "accept",
                    "mbid": MBID_A,
                    "evidence": ["Matched Pinnock 1982 Archiv"],
                }),
            },
            {"status": 503, "headers": {"Retry-After": "120"}},
            # Run 2 (resumed): skips item 0, completes item 1
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "reject",
                    "mbid": None,
                    "evidence": ["MB candidate is wrong work"],
                }),
            },
        ]
        proxy = _ScriptedProxy(script)
        try:
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                repo = _build_fixture_repo(root / "repo")
                outbox = root / "outbox"
                start = datetime(2026, 12, 6, 6, 59, 0, tzinfo=timezone.utc)
                clock = _FakeClock(start)
                mb, _, _ = _make_mock_mb(outbox / "cache" / "musicbrainz", min_interval=0.0)
                llm = OpenAICompatClient(api_base=proxy.api_base)

                cfg1 = RunConfig(
                    repo=repo,
                    outbox=outbox,
                    jobs=("identity",),
                    deadline=parse_deadline("07:00", now=start),
                )
                s1 = run_worker(cfg1, llm, mb, now_fn=clock.now, sleep_fn=clock.sleep)
                self.assertEqual(s1["stopped_reason"], "deadline")
                self.assertEqual(s1["counts"]["processed"], 1)
                self.assertEqual(s1["preemptions"], 1)

                # Resume without deadline: item 0 skipped (already done), item 1 completed.
                cfg2 = RunConfig(repo=repo, outbox=outbox, jobs=("identity",), deadline=None)
                s2 = run_worker(cfg2, llm, mb, now_fn=clock.now, sleep_fn=clock.sleep)
                self.assertEqual(s2["stopped_reason"], "completed")
                self.assertEqual(s2["counts"]["resumed_already_done"], 1)
                self.assertEqual(s2["counts"]["processed"], 1)

                lines = [
                    json.loads(ln)
                    for ln in (outbox / "2026-12-06" / "identity.jsonl").read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                self.assertEqual([r["target"] for r in lines], ["bach/brandenburg/0", "bach/brandenburg/1"])
                self.assertEqual([r["decision"] for r in lines], ["accept", "reject"])
        finally:
            proxy.close()


class TestCitationsTriageReviewExport(unittest.TestCase):
    def test_citations_triage_review_and_export_end_to_end(self):
        script = [
            # Job 1: identity (2 pending items)
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "accept",
                    "mbid": MBID_A,
                    "evidence": ["Performers, year 1982, Archiv Produktion 410 500-2 match"],
                }),
            },
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "unsure",
                    "mbid": None,
                    "evidence": ["Year differs by 3 years; label unconfirmed"],
                }),
            },
            # Job 2: citations (1 uncited statement)
            {
                "status": 200,
                "content": json.dumps({
                    "candidates": [
                        {
                            "source": "Penguin Guide",
                            "url": "https://example.org/penguin-brandenburg",
                            "quoted_snippet": "Pinnock's 1982 Archiv set listed in survey index.",
                            "unverified": False,  # Worker must override to True!
                            "score": 2.9,  # Worker must strip!
                        }
                    ]
                }),
            },
            # Job 3: triage (1 new candidate not in proposals: bach/brandenburg/2)
            {
                "status": 200,
                "content": json.dumps({
                    "triage_status": "needs_disambiguation",
                    "suggested_mbid": MBID_B,
                    "search_query": 'Brandenburg Concertos AND artist:"Yevgeny Mravinsky"',
                    "evidence": ["MB returned Symphony No. 6, not Brandenburg Concertos"],
                    "verdict": "great",  # Worker must strip!
                }),
            },
        ]
        proxy = _ScriptedProxy(script)
        try:
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                repo = _build_fixture_repo(root / "repo")
                outbox = root / "outbox"
                clock = _FakeClock(datetime(2026, 12, 5, 22, 0, tzinfo=timezone.utc))
                mb, _, _ = _make_mock_mb(outbox / "cache" / "musicbrainz", min_interval=0.0)
                llm = OpenAICompatClient(api_base=proxy.api_base)

                cfg = RunConfig(repo=repo, outbox=outbox, jobs=("identity", "citations", "triage"))
                summary = run_worker(cfg, llm, mb, now_fn=clock.now, sleep_fn=clock.sleep)
                self.assertEqual(summary["counts"]["by_job"], {"citations": 1, "identity": 2, "triage": 1})

                # Review passes with 0 errors.
                rep = review_outbox(outbox, date_str="2026-12-05")
                self.assertTrue(rep["ok"], rep["errors"])
                self.assertEqual(rep["valid_records"], 4)

                # Citations strictly marked unverified=True and score stripped.
                cit_rec = next(r for r in rep["records"] if r["job"] == "citations")
                self.assertTrue(cit_rec["unverified"])
                self.assertEqual(cit_rec["status"], "unverified")
                self.assertEqual(len(cit_rec["candidates"]), 1)
                self.assertTrue(cit_rec["candidates"][0]["unverified"])
                self.assertNotIn("score", cit_rec["candidates"][0])

                # Triage facts-only and verdict stripped.
                tri_rec = next(r for r in rep["records"] if r["job"] == "triage")
                self.assertEqual(tri_rec["target"], "bach/brandenburg/2")
                self.assertEqual(tri_rec["triage_status"], "needs_disambiguation")
                self.assertNotIn("verdict", tri_rec)

                # Export only approved targets into repo proposals format.
                approved_file = root / "approved.json"
                approved_file.write_text(
                    json.dumps(["bach/brandenburg/0", "bach/brandenburg/2"]),
                    encoding="utf-8",
                )
                exp = export_outbox(
                    outbox,
                    repo,
                    approved_path=approved_file,
                    date_str="2026-12-05",
                )
                # bach/brandenburg/0 appears in both identity (accept) and citations -> 2,
                # plus bach/brandenburg/2 triage -> 3 exported; bach/brandenburg/1 unapproved.
                self.assertEqual(exp["exported"], 3)
                exported = json.loads(pathlib.Path(exp["out_path"]).read_text(encoding="utf-8"))
                kinds = [p["kind"] for p in exported]
                self.assertEqual(sorted(kinds), ["citation_candidate", "identity", "triage"])
                id_prop = next(p for p in exported if p["kind"] == "identity")
                self.assertEqual(id_prop["payload"]["mbid"], MBID_A)
                self.assertTrue(id_prop["payload"]["needs_human_review"])
                self.assertFalse(id_prop["payload"]["auto_accept_eligible"])

                # Hard fence: export refuses writing under repo/data/.
                with self.assertRaises(ValueError):
                    export_outbox(
                        outbox,
                        repo,
                        approved_path=approved_file,
                        date_str="2026-12-05",
                        out_path=repo / "data" / "seed.json",
                    )
        finally:
            proxy.close()

    def test_review_rejects_prose_bad_mbid_and_verified_citation(self):
        with tempfile.TemporaryDirectory() as td:
            outbox = pathlib.Path(td)
            day = outbox / "2026-12-05"
            day.mkdir(parents=True)
            bad_rows = [
                {
                    "schema": "lume-outbox/1",
                    "job": "identity",
                    "target": "bach/brandenburg/0",
                    "created": "2026-12-05T00:00:00Z",
                    "model": "qwen",
                    "decision": "accept",
                    "mbid": "not-a-uuid",
                    "evidence": ["x"],
                    "text": "Should never be here",
                },
                {
                    "schema": "lume-outbox/1",
                    "job": "citations",
                    "target": "bach/brandenburg/0",
                    "created": "2026-12-05T00:00:00Z",
                    "model": "qwen",
                    "status": "cited",
                    "unverified": False,
                    "statement_ref": {"recording": "bach/brandenburg/0"},
                    "candidates": [{"source": "X", "url": "ftp://bad", "quoted_snippet": "hi", "unverified": False}],
                },
            ]
            (day / "identity.jsonl").write_text(
                "\n".join(json.dumps(r) for r in bad_rows) + "\n",
                encoding="utf-8",
            )
            rep = review_outbox(outbox)
            self.assertFalse(rep["ok"])
            joined = "\n".join(rep["errors"])
            self.assertIn("forbidden verdict/prose key", joined)
            self.assertIn("invalid MBID format", joined)
            self.assertIn("unverified: true", joined)
            self.assertIn("http(s) URL", joined)

            # Export must refuse a failing outbox.
            with self.assertRaises(ValueError):
                export_outbox(outbox, outbox / "repo")

    def test_cli_run_review_and_export_subcommands(self):
        script = [
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "accept",
                    "mbid": MBID_A,
                    "evidence": ["Trevor Pinnock / Archiv 1982 (410 500-2) matches"],
                }),
            },
            {
                "status": 200,
                "content": json.dumps({
                    "decision": "unsure",
                    "mbid": None,
                    "evidence": ["Needs manual check"],
                }),
            },
        ]
        proxy = _ScriptedProxy(script)
        try:
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                repo = _build_fixture_repo(root / "repo")
                outbox = root / "outbox"
                # Seed the MusicBrainz disk cache so the CLI subprocess never touches the network.
                mb, _, _ = _make_mock_mb(outbox / "cache" / "musicbrainz", min_interval=0.0)
                mb.lookup_release_group(MBID_A)
                mb.lookup_releases(MBID_A, limit=5)
                mb.lookup_release_group(MBID_B)
                mb.lookup_releases(MBID_B, limit=5)
                mb.search_release_groups("Brandenburg Concertos", "Trevor Pinnock", limit=5)
                mb.search_release_groups("Brandenburg Concertos", "Nikolaus Harnoncourt", limit=5)

                run_proc = subprocess.run(
                    [
                        sys.executable, "-m", "tools.lume_worker", "run",
                        "--repo", str(repo),
                        "--outbox", str(outbox),
                        "--api-base", proxy.api_base,
                        "--jobs", "identity",
                        "--max-items", "1",
                    ],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(run_proc.returncode, 0, run_proc.stderr + run_proc.stdout)
                cli_summary = json.loads(run_proc.stdout)
                self.assertEqual(cli_summary["counts"]["processed"], 1)
                self.assertEqual(cli_summary["musicbrainz"]["network_calls"], 0)
                self.assertGreater(cli_summary["musicbrainz"]["cache_hits"], 0)

                rev_proc = subprocess.run(
                    [sys.executable, "-m", "tools.lume_worker", "review", "--outbox", str(outbox)],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(rev_proc.returncode, 0, rev_proc.stderr + rev_proc.stdout)
                self.assertIn("Outbox review OK", rev_proc.stdout)

                approved = root / "approved.json"
                approved.write_text(json.dumps(["bach/brandenburg/0"]), encoding="utf-8")
                exp_proc = subprocess.run(
                    [
                        sys.executable, "-m", "tools.lume_worker", "export",
                        "--outbox", str(outbox),
                        "--repo", str(repo),
                        "--approved", str(approved),
                    ],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(exp_proc.returncode, 0, exp_proc.stderr + exp_proc.stdout)
                exp_res = json.loads(exp_proc.stdout)
                self.assertEqual(exp_res["exported"], 1)
                self.assertTrue(pathlib.Path(exp_res["out_path"]).exists())
        finally:
            proxy.close()


class TestHelpers(unittest.TestCase):
    def test_extract_json_object_handles_fenced_json(self):
        obj = extract_json_object('Here is the result:\n```json\n{"decision": "unsure"}\n```')
        self.assertEqual(obj, {"decision": "unsure"})

    def test_mbid_validator(self):
        self.assertTrue(is_valid_mbid(MBID_A))
        self.assertTrue(is_valid_mbid(MBID_B))
        self.assertFalse(is_valid_mbid("not-a-uuid"))
        self.assertFalse(is_valid_mbid(MBID_B.upper()))

    def test_validate_record_rejects_ungrounded_mbid(self):
        rec = {
            "schema": "lume-outbox/1",
            "job": "identity",
            "target": "bach/brandenburg/0",
            "created": "2026-12-05T00:00:00Z",
            "model": "m",
            "decision": "accept",
            "mbid": MBID_HALLUCINATED,
            "candidate_mbids": [MBID_A],
            "evidence": ["x"],
        }
        errs = validate_record(rec)
        self.assertTrue(any("not grounded" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
