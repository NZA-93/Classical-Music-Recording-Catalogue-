"""Regression tests for Phase 1 stabilisation (PR A).

Covers:
  - Non-destructive make seed / merge_seed (never wipes assessed, editions,
    fact_strip, mbid, verified, image, cover_mbid, identity facts, or refined
    candidate metadata; still adds newly seeded works and candidates).
  - Latest-file resolution for proposals/*.json and awards-*.json.
  - harvest.yml dry_run fix (never uses `inputs.dry_run || true`).
  - Zero ResourceWarnings from aggregation_engine_v2 file loaders.
  - No root-level HTML mirrors created or referenced by site builders/Makefile.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import warnings

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load(name: str, relpath: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relpath)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


seed_mod = _load("seed_catalogue_p1", "engine/seed_catalogue.py")
eng_mod = _load("engine_v2_p1", "engine/aggregation_engine_v2.py")
prop_mod = _load("proposals_util_p1", "agents/proposals_util.py")


class TestNonDestructiveSeed(unittest.TestCase):
    def test_merge_preserves_assessed_editions_fact_strip_mbid_and_refined_facts(self):
        fresh = seed_mod.build()
        existing = json.loads(json.dumps(fresh))

        # Simulate curated work + candidate facts and applied MBID/cover data.
        w0 = existing["works"][0]
        w0["status"] = "shortlisted"
        w0["assessed"] = [w0["candidates"][0]["id"]]
        c0 = w0["candidates"][0]
        c0["mbid"] = "11111111-2222-3333-4444-555555555555"
        c0["verified"] = True
        c0["label"] = "Archiv Produktion"
        c0["editions"] = [{"id": "ed1", "mbid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}]
        c0["fact_strip"] = {"recording_year": "1982", "venue": "Henry Wood Hall"}
        c0["image"] = "https://coverartarchive.org/release-group/11111111-2222-3333-4444-555555555555/front-500"
        c0["session_year"] = "1982"

        # Add a brand-new candidate to fresh to ensure new entries still merge in.
        fresh["works"][0]["candidates"].append({
            "id": f"{w0['id']}/99",
            "soloists": "",
            "director": "New Conductor",
            "ensemble": "New Ensemble",
            "label": "New Label",
            "year": "2025",
            "verified": False,
            "mbid": None,
            "status": "candidate",
        })

        merged = seed_mod.merge_seed(fresh, existing)
        mw0 = merged["works"][0]
        self.assertEqual(mw0["status"], "shortlisted")
        self.assertEqual(mw0["assessed"], [c0["id"]])

        by_id = {c["id"]: c for c in mw0["candidates"]}
        mc0 = by_id[c0["id"]]
        self.assertEqual(mc0["mbid"], "11111111-2222-3333-4444-555555555555")
        self.assertTrue(mc0["verified"])
        self.assertEqual(mc0["label"], "Archiv Produktion")
        self.assertEqual(mc0["editions"], c0["editions"])
        self.assertEqual(mc0["fact_strip"], c0["fact_strip"])
        self.assertEqual(mc0["image"], c0["image"])
        self.assertEqual(mc0["session_year"], "1982")

        self.assertIn(f"{w0['id']}/99", by_id)
        self.assertEqual(merged["totals"]["candidates"], fresh["totals"]["candidates"] + 1)

    def test_write_seed_against_live_seed_is_idempotent(self):
        live_path = ROOT / "data" / "seed.json"
        live = json.loads(live_path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            copy_path = pathlib.Path(td) / "seed.json"
            copy_path.write_text(live_path.read_text(encoding="utf-8"), encoding="utf-8")
            result = seed_mod.write_seed(copy_path)
            written = json.loads(copy_path.read_text(encoding="utf-8"))
        self.assertEqual(result, live)
        self.assertEqual(written, live)


class TestLatestProposalsResolution(unittest.TestCase):
    def test_picks_newest_dated_proposals_and_awards(self):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            (d / "proposals-20260726.json").write_text("[]", encoding="utf-8")
            (d / "proposals-20260809.json").write_text("[]", encoding="utf-8")
            (d / "proposals-20261205.json").write_text("[]", encoding="utf-8")
            (d / "proposals-notes.json").write_text("{}", encoding="utf-8")
            (d / "awards-20260809.json").write_text("[]", encoding="utf-8")
            (d / "awards-20261101.json").write_text("[]", encoding="utf-8")
            self.assertEqual(prop_mod.latest_proposals(d).name, "proposals-20261205.json")
            self.assertEqual(prop_mod.latest_awards(d).name, "awards-20261101.json")

    def test_empty_dir_returns_fallback_path(self):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            self.assertEqual(prop_mod.latest_proposals(d), d / "proposals-latest.json")
            self.assertEqual(prop_mod.latest_awards(d), d / "awards-latest.json")

    def test_cli_resolves_repo_proposals(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "agents" / "proposals_util.py"), "--latest-proposals"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        out = proc.stdout.strip()
        self.assertTrue(out.startswith("proposals/proposals-"))
        self.assertTrue((ROOT / out).is_file())

    def test_no_hardcoded_20260809_in_scripts_makefile_or_workflows(self):
        files = [
            ROOT / "Makefile",
            ROOT / ".github" / "workflows" / "review-apply.yml",
            ROOT / "agents" / "harvest.py",
            ROOT / "agents" / "review_queue.py",
            ROOT / "site" / "build_review.py",
        ]
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("proposals-20260809.json", text, str(path))


class TestHarvestWorkflowAndRootMirrors(unittest.TestCase):
    def test_harvest_workflow_does_not_force_dry_run_true(self):
        text = (ROOT / ".github" / "workflows" / "harvest.yml").read_text(encoding="utf-8")
        self.assertNotIn("inputs.dry_run || true", text)
        self.assertIn('if [ "$DRY_RUN" = "true" ]', text)

    def test_no_root_html_mirrors_exist(self):
        for rel in ("index.html", "entries.html", "gallery.html", "composers", "works", "review"):
            self.assertFalse((ROOT / rel).exists(), f"unexpected root HTML mirror: {rel}")


class TestNoResourceWarnings(unittest.TestCase):
    def test_engine_loaders_emit_no_resource_warnings(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            ed = eng_mod.load_editorial(str(ROOT / "data"))
            recs = eng_mod.load_from_data(str(ROOT / "data"))
        res_warnings = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(res_warnings, [])
        self.assertGreater(len(ed), 0)
        self.assertGreater(len(recs), 0)


if __name__ == "__main__":
    unittest.main()
