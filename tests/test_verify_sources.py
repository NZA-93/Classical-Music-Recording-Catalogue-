"""Tests for Option 4A deterministic Source Verification Score (0–10)."""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))

import build_catalogue  # noqa: E402
import verify_sources  # noqa: E402


class TestVerifySources(unittest.TestCase):
    def test_empty_candidate_scores_zero_preliminary(self):
        sv = verify_sources.score_sources({"id": "x/y/0", "editions": []}, None)
        self.assertEqual(sv["score"], 0.0)
        self.assertEqual(sv["tier"], "Preliminary")
        self.assertFalse(sv["mbid"])
        self.assertFalse(sv["edition_verified"])
        self.assertEqual(sv["provenance"], "unreviewed")

    def test_discographic_identity_and_barcode_check_digit(self):
        cand = {
            "id": "x/y/0",
            "mbid": "749fff5e-cf59-329b-81dc-d7695d46a63b",
            "editions": [{"id": "e0", "barcode": "028941050021"}],  # valid EAN-13
        }
        sv = verify_sources.score_sources(cand, None)
        self.assertEqual(sv["score"], 2.0)
        self.assertTrue(sv["mbid"])
        self.assertTrue(sv["edition_verified"])

        # Bad barcode check digit does not count unless catno+label present.
        bad = {
            "id": "x/y/1",
            "mbid": "749fff5e-cf59-329b-81dc-d7695d46a63b",
            "editions": [{"id": "e1", "barcode": "028941050022"}],
        }
        sv_bad = verify_sources.score_sources(bad, None)
        self.assertEqual(sv_bad["score"], 1.0)
        self.assertFalse(sv_bad["edition_verified"])

    def test_tier1_tier2_caps_awards_sound_and_provenance(self):
        cand = {
            "id": "bach/goldberg/0",
            "editions": [
                {
                    "id": "e0",
                    "label": "Columbia",
                    "catno": "ML 5060",
                    "mbid": "2a7844fb-13b9-437a-8f68-c018c53f5f72",
                }
            ],
        }
        editorial = {
            "recording": "bach/goldberg/0",
            "author": {"id": "lux", "name": "LuX"},
            "date": "2026-12-08",
            "revision": 1,
            "provenance": "lux-researched",
            "consulted": [
                {"title": "Gramophone review", "url": "https://www.gramophone.co.uk/r/1", "kind": "review"},
                {"title": "Gramophone duplicate", "url": "https://www.gramophone.co.uk/r/2", "kind": "review"},
                {"title": "BBC BaL", "url": "https://www.bbc.co.uk/programmes/1", "kind": "review"},
                {"title": "LOC Registry", "url": "https://www.loc.gov/programs/registry/2003/", "kind": "reference"},
                {"title": "MusicWeb", "url": "https://www.musicweb-international.com/g.htm", "kind": "review"},
                {"title": "Grammy", "url": "https://www.grammy.com/awards/1983", "kind": "award"},
                {"title": "Diapason d'Or", "url": "https://www.diapasonmag.fr/dor/1", "kind": "award"},
            ],
            "matrix": {
                "interpretation": 5,
                "sound": 3,
                "ledger": [
                    {
                        "axis": "sound",
                        "tier": "A",
                        "title": "Transfer note",
                        "url": "https://www.discogs.com/master/261784",
                        "note": "Clean 1955 mono transfer.",
                    }
                ],
            },
        }
        sv = verify_sources.score_sources(cand, editorial)
        # 2.0 (identity) + 4.0 (3 Tier-1 capped at 4.0) + 2.0 (2 awards) + 1.0 (sound) + 0.0 (lux) = 9.0
        self.assertEqual(sv["score"], 9.0)
        self.assertEqual(sv["tier"], "Verified")
        self.assertEqual(sv["provenance"], "lux-researched")
        self.assertEqual(sv["tier1_count"], 3)
        self.assertEqual(sv["awards_count"], 3)
        self.assertTrue(sv["sound_cited"])

        # Human spot-check adds +1.0 -> 10.0
        editorial["provenance"] = "human-reviewed"
        sv_human = verify_sources.score_sources(cand, editorial)
        self.assertEqual(sv_human["score"], 10.0)
        self.assertIn("Human reviewed", sv_human["summary"])

    def test_build_catalogue_produces_valid_structure(self):
        cat = build_catalogue.build_catalogue(ROOT)
        self.assertEqual(cat["schema_version"], "3.0")
        self.assertGreaterEqual(len(cat["works"]), 17)
        self.assertGreaterEqual(len(cat["barcode_index"]), 10)
        for work in cat["works"]:
            for rec in work["recordings"]:
                self.assertIn("source_verification", rec)
                self.assertEqual(rec["source_verification"]["max"], 10)


if __name__ == "__main__":
    unittest.main()
