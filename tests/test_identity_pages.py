"""Identity-only public pages from seed.works[].assessed.

Public cards are the critic-signed assessed IDs, not the harvest queue and
not engine scores. goldberg/3 (Perahia) stays a candidate and must not
appear. goldberg/4 (Schiff, Decca 1982) is assessed. Brandenburg assessed
cut is /0 Pinnock 1982, /1 Harnoncourt 1964, /4 Richter 1967, now with
Critic-signed Dictionnaire prose and Morningstar matrix. Gardiner /5 stays
off the public cards. Held Bach works stay off this slice.

Handel week-1: messiah /2 Gardiner (Référence), /1 Mackerras, /3 Christie;
water_music /0 Pinnock (Référence), /2 Harnoncourt; giulio_cesare /1 Jacobs
(Référence), /0 Mackerras ENO. Identity from the UX-SIGNed seed cut; signed
Dictionnaire + Morningstar attach; scout held rows render in Candidates
considered (identity strings from data/scout/, not public cards).

Bach batch 1 is identity only: wtc/1, harpsichord_concertos/0 and /2,
suites/0 and /1. No signed entry, stars, or matrix on those cards.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Public identity cards in seed-work order (Brandenburg cut, then Goldberg
# /0 /1 /4, then the remaining ten).
SIGNED_IDENTITY_IDS = (
    "bach/violin_concertos/4",
    "bach/cello_suites/1",
    "bach/sonatas_partitas/0",
    "bach/sonatas_partitas/1",
    "bach/goldberg/0",
    "bach/goldberg/1",
    "bach/goldberg/4",
    "bach/mass_b_minor/0",
    "bach/matthew/0",
    "bach/matthew/1",
    "bach/john/1",
    "bach/art_of_fugue/0",
    "bach/art_of_fugue/3",
)

BRANDENBURG_ASSESSED = (
    "bach/brandenburg/0",
    "bach/brandenburg/1",
    "bach/brandenburg/4",
)

HANDEL_ASSESSED = (
    "handel/messiah/2",
    "handel/messiah/1",
    "handel/messiah/3",
    "handel/water_music/0",
    "handel/water_music/2",
    "handel/giulio_cesare/1",
    "handel/giulio_cesare/0",
)

HANDEL_WORKS = (
    "handel/messiah",
    "handel/water_music",
    "handel/giulio_cesare",
)

HANDEL_HELD = (
    "handel/fireworks",
    "handel/op6",
    "handel/organ_concertos",
    "handel/israel_in_egypt",
    "handel/solomon",
    "handel/alcina",
    "handel/agrippina",
    "handel/rodelinda",
    "handel/dixit_dominus",
)

HANDEL_NOT_THIS_CUT = (
    "handel/messiah/0",
    "handel/water_music/1",
    "handel/water_music/3",
    "handel/giulio_cesare/2",
    "handel/giulio_cesare/3",
)

# Seed order: suites after Brandenburg, WTC after Goldberg, harpsichord
# concertos after the Art of Fugue, then Handel week-1.
PUBLIC_IDENTITY_IDS = (
    BRANDENBURG_ASSESSED
    + ("bach/suites/0", "bach/suites/1")
    + SIGNED_IDENTITY_IDS[:7]
    + ("bach/wtc/1",)
    + SIGNED_IDENTITY_IDS[7:]
    + ("bach/harpsichord_concertos/0", "bach/harpsichord_concertos/2")
    + ("puccini/tosca/0", "puccini/tosca/1")
    + ("shostakovich/sym5/0", "shostakovich/sym5/6")
    + HANDEL_ASSESSED
)

BACH_BATCH_ASSESSED = (
    "bach/wtc/1",
    "bach/harpsichord_concertos/0",
    "bach/harpsichord_concertos/2",
    "bach/suites/0",
    "bach/suites/1",
    "puccini/tosca/0",
    "puccini/tosca/1",
    "shostakovich/sym5/0",
    "shostakovich/sym5/6",
)

BACH_BATCH_HELD = (
    "bach/wtc/0",
    "bach/wtc/2",
    "bach/wtc/3",
    "bach/wtc/4",
    "bach/harpsichord_concertos/1",
    "bach/harpsichord_concertos/3",
    "bach/harpsichord_concertos/4",
    "bach/suites/2",
    "bach/suites/3",
    "bach/suites/4",
)

REMAINING_TEN = (
    "bach/cello_suites/1",
    "bach/violin_concertos/4",
    "bach/sonatas_partitas/0",
    "bach/sonatas_partitas/1",
    "bach/matthew/0",
    "bach/matthew/1",
    "bach/john/1",
    "bach/mass_b_minor/0",
    "bach/art_of_fugue/0",
    "bach/art_of_fugue/3",
)

IDENTITY_WORKS = (
    "bach/brandenburg",
    "bach/suites",
    "bach/violin_concertos",
    "bach/cello_suites",
    "bach/sonatas_partitas",
    "bach/goldberg",
    "bach/wtc",
    "bach/mass_b_minor",
    "bach/matthew",
    "bach/john",
    "bach/art_of_fugue",
    "bach/harpsichord_concertos",
    "handel/messiah",
    "handel/water_music",
    "handel/giulio_cesare",
)

SIGNED_GOLDBERG = (
    "bach/goldberg/0",
    "bach/goldberg/1",
    "bach/goldberg/4",
)


def _assert_no_aggregate(test, rec, rid=""):
    """Identity cards may carry a Critic entry; they may not carry engine scores."""
    test.assertEqual(rec.get("card"), "identity", rid)
    test.assertNotIn("stars", rec, rid)
    test.assertNotIn("interpretation", rec, rid)
    test.assertNotIn("reference", rec, rid)
    test.assertNotIn("confidence", rec, rid)
    test.assertEqual(rec.get("sources"), [], rid)

# Works that still have an empty assessed list and must stay off Pages.
# The Bach batch-1 works are no longer in this set.
HELD_EMPTY = ()

QUEUE_NAMES_GOLDBERG = ("Perahia", "Landowska")

# Performer/label strings that live only on unassessed candidates of enabled
# works. Must not leak onto sealed identity pages or the hub assessed list.
# Harnoncourt and Richter belong on the Brandenburg assessed cut; they are
# still forbidden on every other first-slice page.
QUEUE_ONLY = (
    "Perahia",
    "Landowska",
    "Pablo Casals",
    "Anner Bylsma",
    "Yo-Yo Ma",
    "Mstislav Rostropovich",
    "Itzhak Perlman",
    "Gidon Kremer",
    "Yehudi Menuhin",
    "Henryk Szeryng",
    "Arthur Grumiaux",
    "Wilhelm Furtwängler",
    "Tatiana Nikolayeva",
    "Davitt Moroney",
    "Gustav Leonhardt",
    "Philippe Herreweghe",
    "Angela Hewitt",
)

BRANDENBURG_HOLD = (
    "Claudio Abbado",
    "Benjamin Britten",
    "John Eliot Gardiner",
    "Orchestra Mozart",
    "English Chamber Orchestra",
    "English Baroque Soloists",
    "Avie",
)

BRANDENBURG_ONLY = (
    "Karl Richter",
    "Nikolaus Harnoncourt",
)


def _load(name: str, relpath: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relpath)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


href = _load("work_href_identity", "site/work_href.py")
ident = _load("identity_pages", "site/identity.py")
rnd = _load("render_identity", "site/render.py")
site = _load("build_site_identity", "site/build_site.py")
disc = _load("disc_identity", "site/disc.py")
scout = _load("scout_identity", "site/scout.py")


def _seed() -> dict:
    return json.loads((ROOT / "data/seed.json").read_text(encoding="utf-8"))


def _lux_ids() -> set:
    """Recording IDs that carry a LuX-drafted (lux-researched) editorial entry."""
    out = set()
    for path in (ROOT / "data/editorial").glob("*.json"):
        if path.name.startswith("_"):
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        for ent in doc.get("entries") or []:
            if ent.get("provenance") == "lux-researched":
                out.add(ent.get("recording"))
    return out


def _lux_token(token: str) -> bool:
    """True when a name/ID legitimately appears because LuX drafted a recording with it."""
    ids = _lux_ids()
    if token in ids:
        return True
    for work in _seed()["works"]:
        for cand in work.get("candidates") or []:
            if cand.get("id") in ids and token in json.dumps(cand, ensure_ascii=False):
                return True
    return False


def _assert_human_cut(tc, actual, human):
    """Human-reviewed cut stays intact; any extras must be LuX drafts."""
    actual = list(actual)
    for rid in human:
        tc.assertIn(rid, actual, rid)
    lux = _lux_ids()
    for rid in actual:
        if rid not in human:
            tc.assertIn(rid, lux, f"{rid} added without a lux-researched draft")


def _engine_cat() -> dict:
    return json.loads((ROOT / "build/catalogue.json").read_text(encoding="utf-8"))


def _work(seed: dict, wid: str) -> dict:
    for work in seed["works"]:
        if work["id"] == wid:
            return work
    raise AssertionError(f"{wid} missing from seed")


def _hub_row(html: str, anchor: str) -> str:
    match = re.search(rf'<tr id="{re.escape(anchor)}">.*?</tr>', html, re.S)
    if not match:
        raise AssertionError(f"{anchor} row missing from hub")
    return match.group(0)


def _html_for(work: dict, cat: dict) -> str:
    cat = scout.attach_scout_pools(disc.attach_on_this_disc(cat))
    work = next(w for w in cat["works"] if w["id"] == work["id"])
    tpl = (ROOT / "site/template.html").read_text(encoding="utf-8")
    title = f"{work['title']} — {work['composer']}"
    return rnd.apply_template(
        tpl,
        rnd.seal_catalogue(cat, work),
        [],
        base="../",
        title=title,
        crumb=rnd.work_crumb(work, base="../"),
    )


def _embedded_catalogue(html: str) -> dict:
    start = html.index("const CATALOGUE = ") + len("const CATALOGUE = ")
    end = html.index(";\nconst WORK_INDEX", start)
    return json.loads(html[start:end])


def _merged() -> dict:
    return ident.merge_identity_works(_engine_cat(), _seed())


def _page(wid: str) -> str:
    merged = _merged()
    work = next(w for w in merged["works"] if w["id"] == wid)
    return _html_for(work, merged)


class TestSeedAssessedUnchanged(unittest.TestCase):
    def test_goldberg_assessed_is_exactly_zero_one_and_four(self):
        work = _work(_seed(), "bach/goldberg")
        self.assertEqual(
            work["assessed"],
            ["bach/goldberg/0", "bach/goldberg/1", "bach/goldberg/4"],
        )
        ids = [c["id"] for c in work["candidates"]]
        self.assertIn("bach/goldberg/3", ids)
        self.assertIn("bach/goldberg/4", ids)
        self.assertNotIn("bach/goldberg/3", work["assessed"])
        four = next(c for c in work["candidates"] if c["id"] == "bach/goldberg/4")
        self.assertEqual(four["soloists"], "András Schiff")
        self.assertEqual(four["label"], "Decca")
        self.assertEqual(four["year"], "1982")
        three = next(c for c in work["candidates"] if c["id"] == "bach/goldberg/3")
        self.assertEqual(three["soloists"], "Murray Perahia")

    def test_remaining_ten_are_already_the_seed_assessed_set(self):
        seed = _seed()
        got = []
        skip = {
            "bach/goldberg",
            "bach/brandenburg",
            "bach/suites",
            "bach/wtc",
            "bach/harpsichord_concertos",
        }
        for work in seed["works"]:
            if not str(work["id"]).startswith("bach/"):
                continue
            if work["id"] in skip:
                continue
            got.extend(work.get("assessed") or [])
        self.assertEqual(set(got), set(REMAINING_TEN))
        self.assertEqual(len(got), len(REMAINING_TEN))

    def test_brandenburg_assessed_is_exactly_zero_one_and_four(self):
        brand = _work(_seed(), "bach/brandenburg")
        self.assertEqual(list(brand["assessed"]), list(BRANDENBURG_ASSESSED))
        by_id = {c["id"]: c for c in brand["candidates"]}
        self.assertEqual(by_id["bach/brandenburg/0"]["year"], "1982")
        self.assertEqual(by_id["bach/brandenburg/0"]["director"], "Trevor Pinnock")
        self.assertEqual(by_id["bach/brandenburg/1"]["year"], "1964")
        self.assertEqual(by_id["bach/brandenburg/1"]["director"], "Nikolaus Harnoncourt")
        self.assertEqual(by_id["bach/brandenburg/4"]["year"], "1967")
        self.assertEqual(by_id["bach/brandenburg/4"]["director"], "Karl Richter")
        self.assertEqual(by_id["bach/brandenburg/5"]["year"], "1990s")
        self.assertNotIn("bach/brandenburg/2", brand["assessed"])
        self.assertNotIn("bach/brandenburg/3", brand["assessed"])
        self.assertNotIn("bach/brandenburg/5", brand["assessed"])

    def test_held_stay_empty_assessed(self):
        seed = _seed()
        for wid in HELD_EMPTY + HANDEL_HELD:
            self.assertEqual(_work(seed, wid)["assessed"], [], wid)

    def test_handel_week1_assessed_is_exactly_the_seven(self):
        seed = _seed()
        messiah = _work(seed, "handel/messiah")
        water = _work(seed, "handel/water_music")
        cesare = _work(seed, "handel/giulio_cesare")
        self.assertEqual(
            list(messiah["assessed"]),
            ["handel/messiah/2", "handel/messiah/1", "handel/messiah/3"],
        )
        self.assertEqual(
            list(water["assessed"]),
            ["handel/water_music/0", "handel/water_music/2"],
        )
        self.assertEqual(
            list(cesare["assessed"]),
            ["handel/giulio_cesare/1", "handel/giulio_cesare/0"],
        )
        by_m = {c["id"]: c for c in messiah["candidates"]}
        self.assertEqual(by_m["handel/messiah/2"]["director"], "John Eliot Gardiner")
        self.assertEqual(by_m["handel/messiah/2"]["year"], "1983")
        self.assertEqual(by_m["handel/messiah/1"]["director"], "Charles Mackerras")
        self.assertEqual(by_m["handel/messiah/1"]["label"], "EMI/HMV")
        self.assertIsNone(by_m["handel/messiah/1"].get("editions", [{}])[0].get("mbid"))
        self.assertEqual(by_m["handel/messiah/3"]["label"], "Harmonia Mundi")
        self.assertEqual(by_m["handel/messiah/3"]["year"], "1994")
        self.assertNotEqual(by_m["handel/messiah/3"]["label"], "Erato")
        by_w = {c["id"]: c for c in water["candidates"]}
        self.assertEqual(by_w["handel/water_music/0"]["year"], "1983")
        self.assertEqual(
            by_w["handel/water_music/0"]["editions"][0]["catno"], "410 525-2",
        )
        self.assertEqual(
            by_w["handel/water_music/0"]["editions"][0]["mbid"],
            "740bce03-6fdc-4225-95f2-3ce22cec1e60",
        )
        self.assertNotEqual(
            by_w["handel/water_music/0"]["editions"][0]["catno"], "415 129-2",
        )
        self.assertEqual(by_w["handel/water_music/2"]["year"], "1978")
        self.assertEqual(
            by_w["handel/water_music/2"]["editions"][0]["mbid"],
            "b1afcfed-3c69-4a8c-9933-b30862ef914b",
        )
        self.assertEqual(
            by_w["handel/water_music/2"]["editions"][0]["cover_mbid"],
            "aeb8de04-d04b-4b79-90ca-a857c8961583",
        )
        by_c = {c["id"]: c for c in cesare["candidates"]}
        self.assertEqual(by_c["handel/giulio_cesare/1"]["director"], "René Jacobs")
        self.assertIn("Jennifer Larmore", by_c["handel/giulio_cesare/1"]["soloists"])
        self.assertNotIn("Drew Minter", by_c["handel/giulio_cesare/1"]["soloists"])
        self.assertEqual(by_c["handel/giulio_cesare/0"]["year"], "1985")
        self.assertIn("Janet Baker", by_c["handel/giulio_cesare/0"]["soloists"])
        for rid in HANDEL_NOT_THIS_CUT:
            wid = "/".join(rid.split("/")[:2])
            self.assertNotIn(rid, _work(seed, wid)["assessed"], rid)


class TestIdentityFromAssessed(unittest.TestCase):
    def test_public_cards_are_signed_ids_only(self):
        works = ident.public_identity_works(_seed())
        for wid in IDENTITY_WORKS:
            self.assertIn(wid, [w["id"] for w in works], wid)
        recs = [r for w in works for r in w["recordings"]]
        rec_ids = {r["id"] for r in recs}
        for rid in PUBLIC_IDENTITY_IDS:
            self.assertIn(rid, rec_ids, rid)
        blob = json.dumps(works)
        self.assertNotIn("bach/goldberg/3", blob)
        if not _lux_token("Perahia"):
            self.assertNotIn("Perahia", blob)
        self.assertIn("bach/goldberg/4", blob)
        self.assertIn("Schiff", blob)
        self.assertNotIn("bach/brandenburg/2", blob)
        self.assertNotIn("bach/brandenburg/3", blob)
        self.assertNotIn("bach/brandenburg/5", blob)
        self.assertNotIn("Abbado", blob)
        self.assertNotIn("Britten", blob)
        for rec in recs:
            _assert_no_aggregate(self, rec, rec["id"])
            if rec["id"] in BACH_BATCH_ASSESSED and rec["id"] not in _lux_ids():
                self.assertIsNone(rec["editorial"], rec["id"])
            else:
                self.assertIsNotNone(rec["editorial"], rec["id"])
                self.assertIn(rec["editorial"]["author"]["id"], {"cmrc", "lux"})

    def test_goldberg_facts_stay_goulds_and_schiff_1982(self):
        gold = next(
            w for w in ident.public_identity_works(_seed()) if w["id"] == "bach/goldberg"
        )
        recs = gold["recordings"]
        self.assertEqual(
            [r["id"] for r in recs],
            ["bach/goldberg/0", "bach/goldberg/1", "bach/goldberg/4"],
        )
        self.assertEqual(recs[0]["soloists"], "Glenn Gould")
        self.assertEqual(recs[0]["published"], "Columbia, 1955")
        self.assertEqual(recs[1]["soloists"], "Glenn Gould")
        self.assertEqual(recs[1]["published"], "CBS, 1981")
        self.assertEqual(recs[2]["soloists"], "András Schiff")
        self.assertEqual(recs[2]["published"], "Decca, 1982")

    def test_remaining_ten_carry_seed_identity_facts(self):
        recs = {
            r["id"]: r
            for w in ident.public_identity_works(_seed())
            for r in w["recordings"]
        }
        self.assertEqual(recs["bach/cello_suites/1"]["soloists"], "Pierre Fournier")
        self.assertEqual(recs["bach/cello_suites/1"]["published"], "Archiv, 1961")
        self.assertEqual(recs["bach/violin_concertos/4"]["soloists"], "Rachel Podger")
        self.assertEqual(recs["bach/violin_concertos/4"]["published"], "Channel Classics, 2009")
        self.assertEqual(recs["bach/sonatas_partitas/0"]["soloists"], "Nathan Milstein")
        self.assertEqual(recs["bach/sonatas_partitas/0"]["published"], "Deutsche Grammophon, 1973")
        self.assertEqual(recs["bach/sonatas_partitas/1"]["soloists"], "Rachel Podger")
        self.assertEqual(recs["bach/sonatas_partitas/1"]["published"], "Channel Classics, 1999")
        self.assertEqual(recs["bach/matthew/0"]["director"], "Otto Klemperer")
        self.assertEqual(recs["bach/matthew/0"]["published"], "EMI, 1961")
        self.assertEqual(recs["bach/matthew/1"]["director"], "John Eliot Gardiner")
        self.assertEqual(recs["bach/matthew/1"]["published"], "Archiv, 1988")
        self.assertEqual(recs["bach/john/1"]["director"], "John Eliot Gardiner")
        self.assertEqual(recs["bach/john/1"]["published"], "Archiv, 1986")
        self.assertEqual(recs["bach/mass_b_minor/0"]["director"], "John Eliot Gardiner")
        self.assertEqual(recs["bach/mass_b_minor/0"]["published"], "Archiv, 1985")
        self.assertEqual(recs["bach/art_of_fugue/0"]["soloists"], "Glenn Gould")
        self.assertEqual(recs["bach/art_of_fugue/0"]["published"], "CBS, 1962")
        self.assertEqual(recs["bach/art_of_fugue/3"]["soloists"], "Emerson String Quartet")
        self.assertEqual(recs["bach/art_of_fugue/3"]["published"], "Deutsche Grammophon, 2003")

    def test_held_works_are_not_in_this_slice(self):
        ids = {w["id"] for w in ident.public_identity_works(_seed())}
        for wid in HELD_EMPTY + HANDEL_HELD:
            self.assertNotIn(wid, ids, wid)
        self.assertIn("bach/brandenburg", ids)
        for wid in HANDEL_WORKS:
            self.assertIn(wid, ids, wid)

    def test_merge_replaces_engine_brandenburg_keeps_tosca(self):
        merged = _merged()
        ids = [w["id"] for w in merged["works"]]
        self.assertIn("bach/brandenburg", ids)
        self.assertNotIn("bach_brandenburg", ids)
        self.assertIn("puccini/tosca", ids)
        self.assertIn("shostakovich/sym5", ids)
        for wid in IDENTITY_WORKS:
            self.assertIn(wid, ids, wid)
            self.assertEqual(ids.count(wid), 1, wid)
        for wid in HELD_EMPTY + HANDEL_HELD:
            self.assertNotIn(wid, ids, wid)
        brand = next(w for w in merged["works"] if "brandenburg" in w["id"])
        rec_ids = [r["id"] for r in brand["recordings"]]
        self.assertEqual(rec_ids, list(BRANDENBURG_ASSESSED))
        for rec in brand["recordings"]:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])
            self.assertEqual(rec["editorial"]["author"]["id"], "cmrc")

    def test_anchors_use_underscore_work_files(self):
        self.assertEqual(href.work_anchor("bach/goldberg"), "bach_goldberg")
        self.assertEqual(
            href.work_page_href("bach/cello_suites"),
            "works/bach_cello_suites.html",
        )
        self.assertEqual(
            href.work_page_href("bach/art_of_fugue"),
            "works/bach_art_of_fugue.html",
        )


class TestGoldbergPublicHtml(unittest.TestCase):
    def test_page_is_built_from_assessed_not_the_queue(self):
        html = _page("bach/goldberg")
        self.assertIn("Goldberg Variations", html)
        self.assertIn("Glenn Gould", html)
        self.assertIn("Columbia, 1955", html)
        self.assertIn("CBS, 1981", html)
        self.assertIn("András Schiff", html)
        self.assertIn("Decca, 1982", html)
        self.assertIn("bach/goldberg/0", html)
        self.assertIn("bach/goldberg/1", html)
        self.assertIn("bach/goldberg/4", html)
        self.assertNotIn("bach/goldberg/3", html)
        self.assertNotIn("bach/goldberg/2", html)
        for name in QUEUE_NAMES_GOLDBERG:
            self.assertNotIn(name, html, name)
        cat = _embedded_catalogue(html)
        self.assertEqual([w["id"] for w in cat["works"]], ["bach/goldberg"])
        rec_ids = [r["id"] for r in cat["works"][0]["recordings"]]
        self.assertEqual(rec_ids, ["bach/goldberg/0", "bach/goldberg/1", "bach/goldberg/4"])

    def test_candidate_queue_is_not_dumped(self):
        html = _page("bach/goldberg")
        cat = _embedded_catalogue(html)
        recs = cat["works"][0]["recordings"]
        self.assertEqual(len(recs), 3)
        blob = json.dumps(cat)
        self.assertNotIn('"candidates"', blob)
        self.assertNotIn("queued", html.lower())
        self.assertNotIn("Sony SK 89243", html)

    def test_identity_cards_have_no_stars_reference_or_statements(self):
        html = _page("bach/goldberg")
        cat = _embedded_catalogue(html)
        for rec in cat["works"][0]["recordings"]:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])
        start = html.index("function identityLine(r)")
        scored = html.index("function entry(r)")
        identity_fn = html[start:scored]
        self.assertNotIn("scorebox", identity_fn)
        self.assertIn("signed(", identity_fn)
        self.assertNotIn("Référence", identity_fn)
        self.assertNotIn("★", identity_fn)
        work_fn = html[html.index("function workSection(w)"):html.index("function renderWorkDirectory")]
        self.assertIn("identityLine", work_fn)
        sealed = rnd.seal_catalogue(
            _merged(),
            next(w for w in _merged()["works"] if w["id"] == "bach/goldberg"),
        )
        for rec in sealed["works"][0]["recordings"]:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])

    def test_goldberg_signed_entries_are_on_the_cards(self):
        html = _page("bach/goldberg")
        cat = _embedded_catalogue(html)
        recs = {r["id"]: r for r in cat["works"][0]["recordings"]}
        zero = recs["bach/goldberg/0"]["editorial"]
        one = recs["bach/goldberg/1"]["editorial"]
        four = recs["bach/goldberg/4"]["editorial"]
        self.assertEqual(zero["stars"], 3)
        self.assertTrue(zero["reference"])
        self.assertIn("The 1955 Goldberg is still the shock", zero["text"])
        self.assertEqual(zero["quotes"], [])
        self.assertEqual(one["stars"], 3)
        self.assertFalse(one["reference"])
        self.assertIn("Gould’s 1981 remake is a late architecture", one["text"])
        self.assertEqual(four["stars"], 2)
        self.assertFalse(four["reference"])
        self.assertIn("Schiff’s first studio Goldberg", four["text"])
        self.assertNotIn("bach/goldberg/3", html)
        self.assertNotIn("Perahia", html)
        self.assertIn("function signed(r)", html)
        self.assertIn("Number.isFinite(r.divergence)", html)
        for rec in recs.values():
            self.assertIsNone(rec.get("divergence"), rec["id"])

    def test_sealed_no_global_related_feed(self):
        html = _page("bach/goldberg")
        self.assertIn("const WORK_INDEX = []", html)
        self.assertIn("composers/bach.html", html)
        low = html.lower()
        for phrase in (
            "you may also like",
            "recommended for you",
            "trending",
            "related works",
        ):
            self.assertNotIn(phrase, low, phrase)


class TestRemainingSignedPages(unittest.TestCase):
    def test_each_of_the_ten_ids_is_an_identity_card(self):
        for rid in REMAINING_TEN:
            wid = "/".join(rid.split("/")[:2])
            html = _page(wid)
            cat = _embedded_catalogue(html)
            self.assertEqual([w["id"] for w in cat["works"]], [wid], rid)
            recs = cat["works"][0]["recordings"]
            ids = [r["id"] for r in recs]
            self.assertIn(rid, ids, rid)
            rec = next(r for r in recs if r["id"] == rid)
            _assert_no_aggregate(self, rec, rid)
            self.assertIsNotNone(rec.get("editorial"), rid)
            self.assertEqual(rec["editorial"]["author"]["id"], "cmrc")
            self.assertEqual(rec["editorial"]["quotes"], [])
            self.assertIn(rid, html)
            blob = json.dumps(cat)
            self.assertNotIn("bach/goldberg/3", blob)
            self.assertNotIn('"candidates"', blob)
            self.assertNotIn("queued", html.lower())
            if wid != "bach/goldberg":
                self.assertNotIn("bach/goldberg/4", blob)

    def test_goldberg_three_absent_four_only_on_goldberg_page(self):
        for wid in IDENTITY_WORKS:
            html = _page(wid)
            self.assertNotIn("bach/goldberg/3", html, wid)
            if not _lux_token("Perahia"):
                self.assertNotIn("Perahia", html, wid)
            cat = _embedded_catalogue(html)
            rec_ids = [r["id"] for w in cat["works"] for r in w["recordings"]]
            if wid == "bach/goldberg":
                self.assertIn("bach/goldberg/4", rec_ids)
                self.assertIn("Schiff", html)
            else:
                self.assertNotIn("bach/goldberg/4", html, wid)
            for rec_id in rec_ids:
                rec = next(
                    r for w in cat["works"] for r in w["recordings"] if r["id"] == rec_id
                )
                _assert_no_aggregate(self, rec, rec_id)

    def test_queues_are_not_dumped_on_enabled_pages(self):
        for wid in IDENTITY_WORKS:
            html = _page(wid)
            cat = _embedded_catalogue(html)
            rec_blob = json.dumps(cat["works"][0]["recordings"])
            for name in QUEUE_ONLY:
                if wid == "bach/harpsichord_concertos" and name == "Gustav Leonhardt":
                    continue
                if name in rec_blob:
                    continue
                self.assertNotIn(name, html, f"{wid} leaked {name}")
            self.assertNotIn('"candidates"', json.dumps(_embedded_catalogue(html)))
            if wid == "bach/brandenburg":
                cat = _embedded_catalogue(html)
                rec_blob = json.dumps(cat["works"][0]["recordings"])
                for name in BRANDENBURG_HOLD:
                    if name == "Avie":
                        continue
                    self.assertNotIn(
                        name, rec_blob, f"{wid} card leaked hold {name}",
                    )
                for rec in cat["works"][0]["recordings"]:
                    self.assertNotIn("Avie", rec.get("published") or "", rec["id"])
                self.assertNotIn("scout", rec_blob)
            else:
                for name in BRANDENBURG_ONLY:
                    if name == "Nikolaus Harnoncourt" and wid in {
                        "handel/water_music",
                        "bach/suites",
                        "bach/harpsichord_concertos",
                    }:
                        continue
                    if _lux_token(name):
                        continue
                    self.assertNotIn(name, html, f"{wid} leaked {name}")

    def test_pages_are_one_work_sealed(self):
        html = _page("bach/cello_suites")
        cat = _embedded_catalogue(html)
        self.assertEqual([w["id"] for w in cat["works"]], ["bach/cello_suites"])
        self.assertEqual(
            [r["id"] for r in cat["works"][0]["recordings"]],
            ["bach/cello_suites/1"],
        )
        self.assertIn("Pierre Fournier", html)
        self.assertIn("Archiv, 1961", html)
        self.assertIn("const WORK_INDEX = []", html)

    def test_remaining_signed_entries_are_on_the_cards(self):
        expected = {
            "bach/cello_suites/1": (3, True, "Fournier’s Archiv studio cycle"),
            "bach/violin_concertos/4": (3, True, "Podger and Brecon Baroque"),
            "bach/sonatas_partitas/0": (3, False, "Milstein’s stereo remake"),
            "bach/sonatas_partitas/1": (3, True, "Podger’s complete gut-strung cycle"),
            "bach/matthew/0": (3, False, "Klemperer’s Philharmonia Matthew Passion"),
            "bach/matthew/1": (3, True, "Gardiner’s 1988 Archiv Matthew Passion"),
            "bach/john/1": (3, True, "Gardiner’s first St John Passion"),
            "bach/mass_b_minor/0": (3, True, "Gardiner’s first B-minor Mass"),
            "bach/art_of_fugue/0": (2, False, "Gould’s only commercial organ recording"),
            "bach/art_of_fugue/3": (3, True, "The Emersons play the Art of Fugue"),
        }
        for rid, (stars, reference, snippet) in expected.items():
            wid = "/".join(rid.split("/")[:2])
            html = _page(wid)
            cat = _embedded_catalogue(html)
            rec = next(r for r in cat["works"][0]["recordings"] if r["id"] == rid)
            ed = rec["editorial"]
            self.assertEqual(ed["stars"], stars, rid)
            self.assertEqual(ed["reference"], reference, rid)
            self.assertIn(snippet, ed["text"], rid)
            self.assertEqual(ed["quotes"], [], rid)
            self.assertEqual(ed["author"]["id"], "cmrc", rid)
            self.assertIsNone(rec.get("divergence"), rid)
            self.assertIn("function signed(r)", html)


class TestHubChipFromAssessed(unittest.TestCase):
    def test_goldberg_chip_is_three_assessed_not_five_queued(self):
        cid, name, dates, works = site.composer_by_id("bach")
        html = site.composer_hub(cid, name, dates, works)
        row = _hub_row(html, "bach_goldberg")
        self.assertIn("3 assessed", row)
        self.assertNotIn("queued", row)
        self.assertIn("../works/bach_goldberg.html", row)
        self.assertIn("open work", row)
        if not _lux_token("Perahia"):
            self.assertNotIn("Perahia", html)
        self.assertNotIn("bach/goldberg/3", html)
        self.assertIn("Glenn Gould", html)
        self.assertIn("Columbia, 1955", html)
        self.assertIn("CBS, 1981", html)
        self.assertIn("András Schiff", html)
        self.assertIn("Decca, 1982", html)

    def test_hub_assessed_list_names_soloist_not_only_ensemble(self):
        cid, name, dates, works = site.composer_by_id("bach")
        html = site.composer_hub(cid, name, dates, works)
        start = html.index('class="rec-list"')
        rec_list = html[start:html.index("</ul>", start)]
        self.assertIn("Rachel Podger", rec_list)
        self.assertIn("Rachel Podger — Brecon Baroque", rec_list)
        self.assertNotRegex(
            rec_list,
            r'bach_violin_concertos\.html#[^"]+">Brecon Baroque<',
        )
        self.assertIn("Pierre Fournier", rec_list)
        self.assertIn("Nathan Milstein", rec_list)
        self.assertIn("András Schiff", rec_list)
        if not _lux_token("Perahia"):
            self.assertNotIn("Perahia", rec_list)
        self.assertIn("Trevor Pinnock — The English Concert", rec_list)

    def test_enabled_works_chip_from_assessed_ids_not_queue(self):
        cid, name, dates, works = site.composer_by_id("bach")
        html = site.composer_hub(cid, name, dates, works)
        expected = {
            "bach_brandenburg": ("3 assessed", "bach_brandenburg.html"),
            "bach_cello_suites": ("1 assessed", "bach_cello_suites.html"),
            "bach_violin_concertos": ("1 assessed", "bach_violin_concertos.html"),
            "bach_sonatas_partitas": ("2 assessed", "bach_sonatas_partitas.html"),
            "bach_matthew": ("2 assessed", "bach_matthew.html"),
            "bach_john": ("1 assessed", "bach_john.html"),
            "bach_mass_b_minor": ("1 assessed", "bach_mass_b_minor.html"),
            "bach_art_of_fugue": ("2 assessed", "bach_art_of_fugue.html"),
            "bach_wtc": ("1 assessed", "bach_wtc.html"),
            "bach_harpsichord_concertos": ("2 assessed", "bach_harpsichord_concertos.html"),
            "bach_suites": ("2 assessed", "bach_suites.html"),
        }
        for anchor, (_chip, page) in expected.items():
            wid = anchor.replace("_", "/", 1)
            row = _hub_row(html, anchor)
            expected_n = len(site.done.get(wid, []))
            self.assertGreaterEqual(expected_n, 1, anchor)
            self.assertIn(f"{expected_n} assessed", row, anchor)
            self.assertNotIn("queued", row, anchor)
            self.assertIn(f"../works/{page}", row, anchor)
            self.assertIn("open work", row, anchor)

    def test_held_works_stay_queued_without_pages(self):
        cid, name, dates, works = site.composer_by_id("bach")
        html = site.composer_hub(cid, name, dates, works)
        for wid in HELD_EMPTY:
            anchor = wid.replace("/", "_")
            row = _hub_row(html, anchor)
            self.assertIn("queued", row, wid)
            self.assertNotIn("assessed", row, wid)
            self.assertNotIn(f"{anchor}.html", html, wid)

    def test_handel_hub_chips_follow_assessed_not_queue(self):
        cid, name, dates, works = site.composer_by_id("handel")
        html = site.composer_hub(cid, name, dates, works)
        expected = {
            "handel_messiah": ("3 assessed", "handel_messiah.html"),
            "handel_water_music": ("2 assessed", "handel_water_music.html"),
            "handel_giulio_cesare": ("2 assessed", "handel_giulio_cesare.html"),
        }
        for anchor, (_chip, page) in expected.items():
            wid = anchor.replace("_", "/", 1)
            row = _hub_row(html, anchor)
            expected_n = len(site.done.get(wid, []))
            self.assertGreaterEqual(expected_n, 1, anchor)
            self.assertIn(f"{expected_n} assessed", row, anchor)
            self.assertNotIn("queued", row, anchor)
            self.assertIn(f"../works/{page}", row, anchor)
            self.assertIn("open work", row, anchor)
        for wid in HANDEL_HELD:
            anchor = wid.replace("/", "_")
            row = _hub_row(html, anchor)
            self.assertIn("queued", row, wid)
            self.assertNotIn("assessed", row, wid)
            self.assertNotIn(f"{anchor}.html", html, wid)
        start = html.index('class="rec-list"')
        rec_list = html[start:html.index("</ul>", start)]
        self.assertEqual(rec_list.count("<li>"), 7)
        self.assertIn("John Eliot Gardiner", rec_list)
        self.assertIn("Charles Mackerras", rec_list)
        self.assertIn("William Christie", rec_list)
        self.assertIn("Trevor Pinnock", rec_list)
        self.assertIn("Nikolaus Harnoncourt", rec_list)
        self.assertIn("René Jacobs", rec_list)
        self.assertIn("Janet Baker", rec_list)
        self.assertNotIn("Colin Davis", rec_list)
        self.assertNotIn("Neville Marriner", rec_list)
        self.assertNotIn("Anne Sofie von Otter", rec_list)
        idx = site.build_index(depth=1, composer_id="handel")
        messiah = next(item for item in idx if item["label"] == "Messiah")
        self.assertIn("3 assessed", messiah["sub"])
        self.assertNotIn("queued", messiah["sub"])
        self.assertIn("handel_messiah.html", messiah["href"])

    def test_search_index_uses_assessed_count(self):
        idx = site.build_index(depth=1, composer_id="bach")
        gold = next(item for item in idx if item["label"] == "Goldberg Variations")
        self.assertIn("3 assessed", gold["sub"])
        self.assertNotIn("queued", gold["sub"])
        self.assertIn("bach_goldberg.html", gold["href"])
        cello = next(item for item in idx if item["label"] == "Cello Suites")
        self.assertIn("1 assessed", cello["sub"])
        self.assertIn("bach_cello_suites.html", cello["href"])
        rec_labels = [item["label"] for item in idx if item["kind"] == "recording"]
        joined = " ".join(rec_labels)
        self.assertIn("Glenn Gould", joined)
        self.assertIn("Pierre Fournier", joined)
        self.assertIn("Rachel Podger", joined)
        self.assertIn("Schiff", joined)
        if not _lux_token("Perahia"):
            self.assertNotIn("Perahia", joined)

    def test_hub_stays_bach_only(self):
        cid, name, dates, works = site.composer_by_id("bach")
        html = site.composer_hub(cid, name, dates, works).lower()
        self.assertNotIn("tosca", html)
        self.assertNotIn("dmitri shostakovich", html)
        self.assertNotIn("symphony no. 5", html)


class TestTemplateIdentityPath(unittest.TestCase):
    def test_identity_entry_does_not_render_scored_furniture(self):
        tpl = (ROOT / "site/template.html").read_text(encoding="utf-8")
        start = tpl.index("function identityLine(r)")
        entry = tpl.index("function entry(r)")
        work = tpl.index("function workSection(w)")
        identity = tpl[start:entry]
        for token in ("scorebox", "sources(", "Référence", "★"):
            self.assertNotIn(token, identity, token)
        self.assertIn("signed(", identity)
        self.assertIn("factStrip(", identity)
        self.assertNotIn("editions(", identity)
        self.assertNotIn("Editions and transfers", identity)
        self.assertIn('if(r.card==="identity") return identityLine(r)', tpl[entry:work])
        self.assertIn("recs.every(r=>r.card===\"identity\")", tpl[work:])
        self.assertIn("${recs.map(identityLine).join(\"\")}", tpl[work:])
        signed = tpl[tpl.index("function signed(r)"):tpl.index("function factStrip(r)")]
        refs_fn = tpl[tpl.index("function consultedRefs(e)"):tpl.index("function matrixOverall")]
        self.assertIn("consultedRefs(", signed)
        self.assertIn(">References<", refs_fn)
        self.assertIn("function consultedRefs(e)", tpl)
        self.assertIn("function matrixStrip(m)", tpl)
        self.assertIn("function howScored(m)", tpl)
        body_start = signed.index('class="body"')
        matrix_at = signed.index("matrixStrip(")
        how_at = signed.index("howScored(")
        refs_at = signed.index("consultedRefs(")
        self.assertGreater(matrix_at, body_start)
        self.assertGreater(how_at, matrix_at)
        self.assertGreater(refs_at, how_at)


class TestAssessedEditionsRefsFactStrip(unittest.TestCase):
    """Payload editions, consulted refs, and Brandenburg-lite facts on identity cards."""

    EMERSON_MBID = "1d748095-0c33-4fd7-b925-9e50849f101d"
    OTHER_MBID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    CONSULTED_KINDS = {
        "discography", "review", "label", "reference", "award",
    }
    GOULD_1955 = "2a7844fb-13b9-437a-8f68-c018c53f5f72"
    PINNOCK_MBID = "b0255dd1-324d-4608-92e5-1638831c77b8"
    HARNONCOURT_MBID = "c5286a10-3d04-402c-8f3e-65435a039e7c"
    RICHTER_MBID = "ed4c4834-026d-4a09-a7e9-f2efc9e44f77"

    def test_all_public_cards_carry_a_cover_mbid_and_fact_strip(self):
        recs = {
            r["id"]: r
            for w in ident.public_identity_works(_seed())
            for r in w["recordings"]
        }
        for rid in PUBLIC_IDENTITY_IDS:
            self.assertIn(rid, recs, rid)
            rec = recs[rid]
            eds = rec.get("editions") or []
            self.assertTrue(eds, rid)
            if rid in {"handel/messiah/1", "bach/suites/0", "bach/suites/1", "puccini/tosca/1", "shostakovich/sym5/6"}:
                self.assertFalse(any(e.get("mbid") for e in eds), rid)
                if rid not in {"puccini/tosca/1", "shostakovich/sym5/6"}:
                    self.assertTrue(any(e.get("catno") for e in eds), rid)
            else:
                self.assertTrue(any(e.get("mbid") for e in eds), rid)
            for ed in eds:
                self.assertNotIn("sound", ed, rid)
                self.assertNotIn("verdict", ed, rid)
                self.assertNotIn("transfer", ed, rid)
            strip = rec.get("fact_strip") or {}
            self.assertTrue(strip.get("label") or strip.get("venue") or strip.get("sessions"), rid)
            self.assertNotIn("seed_year_note", strip, rid)
            self.assertNotIn("cover_face", strip, rid)
            ed = rec["editorial"]
            if rid in BACH_BATCH_ASSESSED:
                if rid in _lux_ids():
                    self.assertEqual(ed.get("provenance"), "lux-researched", rid)
                else:
                    self.assertIsNone(ed, rid)
                continue
            self.assertIsNotNone(ed, rid)
            consulted = ed.get("consulted") or []
            if rid in BRANDENBURG_ASSESSED:
                self.assertEqual(consulted, [], rid)
                continue
            self.assertGreaterEqual(len(consulted), 1, rid)
            self.assertLessEqual(len(consulted), 8, rid)
            for item in consulted:
                self.assertTrue(item.get("title"), rid)
                self.assertRegex(item.get("url") or "", r"^https?://")
                self.assertIn(item.get("kind"), self.CONSULTED_KINDS, rid)

    def test_brandenburg_preferred_covers_and_fact_strip(self):
        recs = {
            r["id"]: r
            for w in ident.public_identity_works(_seed())
            for r in w["recordings"]
        }
        pinnock = recs["bach/brandenburg/0"]
        harn = recs["bach/brandenburg/1"]
        richter = recs["bach/brandenburg/4"]
        self.assertEqual(pinnock["editions"][0]["mbid"], self.PINNOCK_MBID)
        self.assertEqual(harn["editions"][0]["mbid"], self.HARNONCOURT_MBID)
        self.assertEqual(richter["editions"][0]["mbid"], self.RICHTER_MBID)
        self.assertNotEqual(harn["editions"][0]["mbid"], "c11b8758-00d4-4868-bccf-2d830dc4ce0a")
        self.assertEqual(pinnock["published"], "Archiv, 1982")
        self.assertEqual(harn["published"], "Teldec, 1964")
        self.assertEqual(richter["published"], "Archiv, 1967")
        self.assertEqual(pinnock["fact_strip"]["venue"], "Henry Wood Hall, London")
        self.assertEqual(harn["fact_strip"]["venue"], "Palais Schönburg, Vienna")
        self.assertEqual(harn["fact_strip"]["sessions"], "April 1964")
        self.assertEqual(richter["fact_strip"]["sessions"], "January 1967")
        self.assertEqual(pinnock["editorial"]["author"]["id"], "cmrc")
        self.assertTrue(pinnock["editorial"]["reference"])
        self.assertFalse(harn["editorial"]["reference"])
        self.assertFalse(richter["editorial"]["reference"])

    def test_emerson_lock_uses_only_the_caa_200_release(self):
        recs = {
            r["id"]: r
            for w in ident.public_identity_works(_seed())
            for r in w["recordings"]
        }
        emerson = recs["bach/art_of_fugue/3"]
        mbids = [e["mbid"] for e in emerson["editions"]]
        self.assertEqual(mbids, [self.EMERSON_MBID])
        mb_release = [
            item["url"] for item in emerson["editorial"]["consulted"]
            if "musicbrainz.org/release/" in item["url"]
        ]
        self.assertEqual(len(mb_release), 1)
        self.assertEqual(
            mb_release[0],
            f"https://musicbrainz.org/release/{self.EMERSON_MBID}",
        )

    def test_pages_render_caa_covers_refs_and_fact_strip(self):
        gold = _page("bach/goldberg")
        cat = _embedded_catalogue(gold)
        g0 = next(r for r in cat["works"][0]["recordings"] if r["id"] == "bach/goldberg/0")
        self.assertEqual(g0["editions"][0]["mbid"], self.GOULD_1955)
        self.assertIn("coverartarchive.org/release/${coverId}/front-500", gold)
        self.assertIn(">References<", gold)
        self.assertIn("Columbia Masterworks", gold)
        self.assertIn("Columbia 30th Street Studio", gold)
        self.assertIn("June 1955", gold)
        identity_fn = gold[gold.index("function identityLine(r)"):gold.index("function entry(r)")]
        self.assertNotIn("editions(", identity_fn)
        self.assertNotIn("Editions and transfers", identity_fn)

        aof = _page("bach/art_of_fugue")
        aof_cat = _embedded_catalogue(aof)
        emerson = next(
            r for r in aof_cat["works"][0]["recordings"] if r["id"] == "bach/art_of_fugue/3"
        )
        self.assertEqual(emerson["editions"][0]["mbid"], self.EMERSON_MBID)
        self.assertIn(
            f"https://musicbrainz.org/release/{self.EMERSON_MBID}",
            aof,
        )
        self.assertIn("American Academy of Arts and Letters", aof)
        self.assertIn("January–February 2003", aof)
        identity_fn = aof[aof.index("function identityLine(r)"):aof.index("function entry(r)")]
        self.assertNotIn("editions(", identity_fn)
        # Verdict text is unchanged; refs sit outside the prose paragraph.
        self.assertIn("The Emersons play the Art of Fugue as a modern string quartet", aof)
        start = aof.index('class="body"')
        end = aof.index('class="sig"', start)
        self.assertNotIn(">References<", aof[start:end])

    def test_signed_fields_other_than_consulted_are_untouched(self):
        matrix_ids = {
            "bach/goldberg/0",
            "bach/goldberg/1",
            "bach/goldberg/4",
            "bach/cello_suites/1",
            "bach/violin_concertos/4",
            "bach/sonatas_partitas/0",
            "bach/sonatas_partitas/1",
            "bach/matthew/0",
            "bach/matthew/1",
            "bach/john/1",
            "bach/mass_b_minor/0",
            "bach/art_of_fugue/0",
            "bach/art_of_fugue/3",
            "bach/brandenburg/0",
            "bach/brandenburg/1",
            "bach/brandenburg/4",
        }
        expected = {
            "bach/goldberg/0": (3, True, 4, "The 1955 Goldberg is still the shock"),
            "bach/goldberg/1": (3, False, 4, "Gould’s 1981 remake is a late architecture"),
            "bach/goldberg/4": (2, False, 4, "Schiff’s first studio Goldberg"),
            "bach/cello_suites/1": (3, True, 4, "Fournier’s Archiv studio cycle"),
            "bach/violin_concertos/4": (3, True, 4, "Podger and Brecon Baroque"),
            "bach/sonatas_partitas/0": (3, False, 4, "Milstein’s stereo remake"),
            "bach/sonatas_partitas/1": (3, True, 4, "Podger’s complete gut-strung cycle"),
            "bach/matthew/0": (3, False, 4, "Klemperer’s Philharmonia Matthew Passion"),
            "bach/matthew/1": (3, True, 4, "Gardiner’s 1988 Archiv Matthew Passion"),
            "bach/john/1": (3, True, 4, "Gardiner’s first St John Passion"),
            "bach/mass_b_minor/0": (3, True, 4, "Gardiner’s first B-minor Mass"),
            "bach/art_of_fugue/0": (2, False, 4, "Gould’s only commercial organ recording"),
            "bach/art_of_fugue/3": (3, True, 4, "The Emersons play the Art of Fugue"),
            "bach/brandenburg/0": (3, True, 1, "Pinnock’s 1982 English Concert Brandenburgs"),
            "bach/brandenburg/1": (3, False, 1, "Harnoncourt’s first Concentus Musicus cycle"),
            "bach/brandenburg/4": (3, False, 1, "The modern Munich pole of this argument."),
        }
        recs = {
            r["id"]: r
            for w in ident.public_identity_works(_seed())
            for r in w["recordings"]
        }
        for rid, (stars, reference, revision, snippet) in expected.items():
            ed = recs[rid]["editorial"]
            self.assertEqual(ed["stars"], stars, rid)
            self.assertEqual(ed["reference"], reference, rid)
            self.assertEqual(ed["revision"], revision, rid)
            self.assertEqual(
                ed["date"],
                "2026-09-08" if rid in matrix_ids else "2026-09-07",
                rid,
            )
            self.assertIn(snippet, ed["text"], rid)

    def test_identity_editions_rejects_any_other_emerson_mbid(self):
        with self.assertRaises(ValueError):
            ident.identity_editions({
                "id": "bach/art_of_fugue/3",
                "editions": [{"id": "bad", "mbid": self.OTHER_MBID}],
            })


class TestBrandenburgPublicHtml(unittest.TestCase):
    def test_page_is_the_assessed_cut_without_engine_furniture(self):
        html = _page("bach/brandenburg")
        self.assertIn("Brandenburg Concertos", html)
        self.assertIn("Trevor Pinnock", html)
        self.assertIn("Archiv, 1982", html)
        self.assertIn("Henry Wood Hall", html)
        self.assertIn("Nikolaus Harnoncourt", html)
        self.assertIn("Teldec, 1964", html)
        self.assertIn("Palais Schönburg", html)
        self.assertIn("Karl Richter", html)
        self.assertIn("Archiv, 1967", html)
        self.assertIn("January 1967", html)
        self.assertIn("bach/brandenburg/0", html)
        self.assertIn("bach/brandenburg/1", html)
        self.assertIn("bach/brandenburg/4", html)
        self.assertNotIn("bach_brandenburg_pinnock", html)
        cat = _embedded_catalogue(html)
        self.assertEqual([w["id"] for w in cat["works"]], ["bach/brandenburg"])
        recs = cat["works"][0]["recordings"]
        self.assertEqual([r["id"] for r in recs], list(BRANDENBURG_ASSESSED))
        rec_ids = {r["id"] for r in recs}
        self.assertNotIn("bach/brandenburg/2", rec_ids)
        self.assertNotIn("bach/brandenburg/3", rec_ids)
        self.assertNotIn("bach/brandenburg/5", rec_ids)
        for rec in recs:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])
            self.assertEqual(rec["editorial"]["author"]["id"], "cmrc")
        by_id = {r["id"]: r for r in recs}
        self.assertTrue(by_id["bach/brandenburg/0"]["editorial"]["reference"])
        self.assertFalse(by_id["bach/brandenburg/1"]["editorial"]["reference"])
        self.assertFalse(by_id["bach/brandenburg/4"]["editorial"]["reference"])
        self.assertIn("Pinnock’s 1982 English Concert Brandenburgs", html)
        self.assertIn("Harnoncourt’s first Concentus Musicus cycle", html)
        richter = by_id["bach/brandenburg/4"]["editorial"]["text"]
        self.assertTrue(
            richter.endswith("The modern Munich pole of this argument."),
            richter[-80:],
        )
        self.assertNotIn("Three stars", html)
        self.assertNotIn("Gardiner", html)
        identity_fn = html[html.index("function identityLine(r)"):html.index("function entry(r)")]
        self.assertNotIn("scorebox", identity_fn)
        self.assertNotIn("Référence", identity_fn)
        self.assertNotIn("★", identity_fn)
        self.assertNotIn("editions(", identity_fn)
        work_fn = html[html.index("function workSection(w)"):html.index("function renderWorkDirectory")]
        self.assertIn("identityLine", work_fn)
        blob = json.dumps(cat)
        self.assertNotIn("2.853", blob)
        self.assertNotIn("2.814", blob)
        self.assertNotIn('"candidates"', blob)
        self.assertIn("Avie remake", html)
        self.assertNotIn("Avie, 2007", html)
        mbids = [r["editions"][0]["mbid"] for r in recs]
        self.assertEqual(
            mbids,
            [
                TestAssessedEditionsRefsFactStrip.PINNOCK_MBID,
                TestAssessedEditionsRefsFactStrip.HARNONCOURT_MBID,
                TestAssessedEditionsRefsFactStrip.RICHTER_MBID,
            ],
        )
        self.assertIn("coverartarchive.org/release/${coverId}/front-500", html)


class TestHandelWeek1PublicHtml(unittest.TestCase):
    """Identity lock + Critic-signed entries; scout held rows are not cards."""

    GARDINER = "0362c231-a9d9-4a52-bf84-00f0e5835d22"
    CHRISTIE = "733acdf1-f905-468f-ac76-9b169eac5f1f"
    PINNOCK_WM = "740bce03-6fdc-4225-95f2-3ce22cec1e60"
    HARN_WM = "b1afcfed-3c69-4a8c-9933-b30862ef914b"
    HARN_COVER = "aeb8de04-d04b-4b79-90ca-a857c8961583"
    JACOBS = "f52d0506-c1e1-4f99-9402-fda14908143c"
    MACKERRAS_ENO = "ebb73671-da20-451c-a13a-e6b36b843ca3"

    def test_messiah_is_the_three_assessed_without_judgement(self):
        html = _page("handel/messiah")
        cat = _embedded_catalogue(html)
        self.assertEqual([w["id"] for w in cat["works"]], ["handel/messiah"])
        recs = cat["works"][0]["recordings"]
        self.assertEqual(
            [r["id"] for r in recs],
            ["handel/messiah/2", "handel/messiah/1", "handel/messiah/3"],
        )
        by_id = {r["id"]: r for r in recs}
        self.assertEqual(by_id["handel/messiah/2"]["director"], "John Eliot Gardiner")
        self.assertEqual(by_id["handel/messiah/2"]["published"], "Philips, 1983")
        self.assertEqual(by_id["handel/messiah/2"]["editions"][0]["mbid"], self.GARDINER)
        self.assertEqual(by_id["handel/messiah/1"]["director"], "Charles Mackerras")
        self.assertEqual(by_id["handel/messiah/1"]["published"], "EMI/HMV, 1967")
        self.assertNotIn("mbid", by_id["handel/messiah/1"]["editions"][0])
        self.assertEqual(by_id["handel/messiah/3"]["published"], "Harmonia Mundi, 1994")
        self.assertEqual(by_id["handel/messiah/3"]["editions"][0]["mbid"], self.CHRISTIE)
        self.assertIn("Kingsway Hall", html)
        self.assertIn("November 1982", html)
        self.assertIn("December 1993", html)
        rec_blob = json.dumps(recs)
        self.assertNotIn("handel/messiah/0", rec_blob)
        self.assertNotIn("Colin Davis", rec_blob)
        self.assertNotIn("CDM 7690402", html)
        self.assertNotIn("412 267-2", html)
        for rec in recs:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])
            self.assertEqual(rec["editorial"]["author"]["id"], "cmrc")
        self.assertTrue(by_id["handel/messiah/2"]["editorial"]["reference"])
        self.assertFalse(by_id["handel/messiah/1"]["editorial"]["reference"])
        self.assertIn("Gardiner’s Philips Messiah remains the digital period-instrument classic", html)
        identity_fn = html[html.index("function identityLine(r)"):html.index("function entry(r)")]
        self.assertNotIn("scorebox", identity_fn)
        self.assertNotIn("Référence", identity_fn)
        self.assertNotIn("★", identity_fn)
        self.assertNotIn("editions(", identity_fn)
        blob = json.dumps(cat)
        self.assertNotIn('"candidates"', blob)
        rows = cat["works"][0]["scout"]
        self.assertEqual([c["recording"] for c in rows], [
            "handel/messiah/2", "handel/messiah/1", "handel/messiah/3", "handel/messiah/0",
        ])
        self.assertEqual(rows[3]["status"], "held")
        self.assertIn("Davis / LSO Chorus / LSO / Philips 1966", rows[3]["identity"])
        self.assertIn("Davis / LSO Chorus / LSO / Philips 1966", html)
        work_fn = html[html.index("function workSection(w)"):html.index("function renderWorkDirectory")]
        self.assertIn("candidatesConsidered(w)", work_fn)

    def test_water_music_locks_pinnock_face_and_harnoncourt_year(self):
        html = _page("handel/water_music")
        cat = _embedded_catalogue(html)
        recs = cat["works"][0]["recordings"]
        self.assertEqual(
            [r["id"] for r in recs],
            ["handel/water_music/0", "handel/water_music/2"],
        )
        pinnock, harn = recs
        self.assertEqual(pinnock["published"], "Archiv Produktion, 1983")
        self.assertEqual(pinnock["editions"][0]["catno"], "410 525-2")
        self.assertEqual(pinnock["editions"][0]["mbid"], self.PINNOCK_WM)
        self.assertEqual(harn["published"], "Telefunken/Teldec, 1978")
        self.assertEqual(harn["editions"][0]["mbid"], self.HARN_WM)
        self.assertEqual(harn["editions"][0]["cover_mbid"], self.HARN_COVER)
        self.assertEqual(harn["editions"][0]["catno"], "8.42368")
        self.assertIn("Henry Wood Hall", html)
        self.assertIn("Water Music ONLY", html)
        rec_blob = json.dumps(recs)
        self.assertNotIn("415 129-2", rec_blob)
        self.assertNotIn("handel/water_music/1", rec_blob)
        self.assertNotIn("handel/water_music/3", rec_blob)
        self.assertNotIn("Neville Marriner", rec_blob)
        for rec in recs:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])
        self.assertTrue(pinnock["editorial"]["reference"])
        self.assertIn("Pinnock’s English Concert Water Music", html)
        water_scout = cat["works"][0]["scout"]
        self.assertEqual(water_scout[2]["recording"], "handel/water_music/1")
        self.assertEqual(water_scout[2]["status"], "held")
        self.assertIn(
            "Marriner / Academy of St Martin in the Fields",
            water_scout[2]["identity"],
        )
        self.assertIn("Marriner / Academy of St Martin in the Fields", html)

    def test_giulio_cesare_is_jacobs_italian_and_mackerras_english(self):
        html = _page("handel/giulio_cesare")
        cat = _embedded_catalogue(html)
        recs = cat["works"][0]["recordings"]
        self.assertEqual(
            [r["id"] for r in recs],
            ["handel/giulio_cesare/1", "handel/giulio_cesare/0"],
        )
        jacobs, mack = recs
        self.assertEqual(jacobs["director"], "René Jacobs")
        self.assertEqual(jacobs["published"], "Harmonia Mundi, 1991")
        self.assertEqual(jacobs["editions"][0]["mbid"], self.JACOBS)
        self.assertIn("Jennifer Larmore", jacobs["soloists"])
        self.assertNotIn("Drew Minter", jacobs["soloists"])
        self.assertEqual(mack["director"], "Charles Mackerras")
        self.assertEqual(mack["published"], "EMI, 1985")
        self.assertEqual(mack["editions"][0]["mbid"], self.MACKERRAS_ENO)
        self.assertIn("Janet Baker", mack["soloists"])
        self.assertIn("English Julius Caesar", html)
        self.assertIn("Abbey Road", html)
        self.assertIn("Cologne", html)
        self.assertNotIn("handel/giulio_cesare/2", html)
        self.assertNotIn("handel/giulio_cesare/3", html)
        self.assertNotIn("Anne Sofie von Otter", html)
        self.assertNotIn("Drew Minter", html)
        rec_blob = json.dumps(recs)
        self.assertNotIn("handel/giulio_cesare/2", rec_blob)
        self.assertNotIn("handel/giulio_cesare/3", rec_blob)
        self.assertNotIn("Anne Sofie von Otter", rec_blob)
        for rec in recs:
            _assert_no_aggregate(self, rec, rec["id"])
            self.assertIsNotNone(rec.get("editorial"), rec["id"])
            self.assertNotIn("stars", rec)
        self.assertTrue(jacobs["editorial"]["reference"])
        self.assertIn("Jacobs’s Concerto Köln Giulio Cesare", html)
        cesare_scout = cat["works"][0]["scout"]
        self.assertEqual([c["recording"] for c in cesare_scout], [
            "handel/giulio_cesare/1", "handel/giulio_cesare/0",
        ])
        self.assertTrue(all(c["status"] == "promoted-to-cut" for c in cesare_scout))


class TestBachBatch1Identity(unittest.TestCase):
    """Facts-only cut. No stars, prose, or matrix. Two suite MBIDs stay empty."""

    GOULD_COMPLETE = "60ae8385-dc02-4921-afaf-8c8561152158"
    GOULD_BOOK_I = "8c26ae05-caf0-45cb-a0d3-6109e9f57fd0"
    GOULD_BOOK_II = "bf83a8a2-375f-4a54-9cfe-1ebfb441a211"
    PINNOCK_HC = "2b888bed-06e1-461e-87c0-541e2ab492c3"
    PINNOCK_HC_RG = "a47e5b22-b37c-49d3-b1a3-a186be334f6f"
    LEONHARDT = "11962aa7-3711-4c74-bc68-a83af61be92d"
    LEONHARDT_RG = "b94cc2c4-ca20-41ff-ad44-e5b97e89d9e8"
    FORBIDDEN_SUITES_MBID = "b55330fc-1a37-4963-93c4-e88a422f6ef0"

    def test_assessed_cut_is_the_five_and_holds_stay_bare(self):
        seed = _seed()
        wtc = _work(seed, "bach/wtc")
        hc = _work(seed, "bach/harpsichord_concertos")
        suites = _work(seed, "bach/suites")
        self.assertIn("bach/wtc/1", wtc["assessed"])
        _assert_human_cut(self, hc["assessed"], ["bach/harpsichord_concertos/0", "bach/harpsichord_concertos/2"])
        _assert_human_cut(self, suites["assessed"], ["bach/suites/0", "bach/suites/1"])
        held = {
            "bach/wtc/0": ("Glenn Gould", "Columbia", "1955"),
            "bach/wtc/2": ("Wanda Landowska", "RCA", "1940s"),
            "bach/wtc/3": ("András Schiff", "Decca", "1980s"),
            "bach/wtc/4": ("Angela Hewitt", "Hyperion", "2000s"),
            "bach/harpsichord_concertos/1": ("", "Teldec", "1960s"),
            "bach/harpsichord_concertos/3": ("Murray Perahia", "Sony", "1980s"),
            "bach/harpsichord_concertos/4": ("András Schiff", "Deutsche Grammophon", "1990s"),
            "bach/suites/2": ("", "Archiv", "1994"),
            "bach/suites/3": ("", "Archiv", "1960s"),
            "bach/suites/4": ("", "L'Oiseau-Lyre", "1980s"),
        }
        by_id = {}
        for work in (wtc, hc, suites):
            for cand in work["candidates"]:
                by_id[cand["id"]] = cand
        for rid in BACH_BATCH_HELD:
            if rid in wtc["assessed"] + hc["assessed"] + suites["assessed"]:
                continue
            cand = by_id[rid]
            soloists, label, year = held[rid]
            self.assertEqual(cand.get("soloists") or "", soloists, rid)
            self.assertEqual(cand["label"], label, rid)
            self.assertEqual(cand["year"], year, rid)
            self.assertNotIn("editions", cand, rid)
            self.assertNotIn("fact_strip", cand, rid)
            self.assertIsNone(cand.get("mbid"), rid)
        schiff = by_id["bach/harpsichord_concertos/4"]
        self.assertEqual(schiff["director"], "Karl Richter")
        self.assertEqual(schiff["ensemble"], "Münchener Bach-Orchester")
        self.assertEqual(by_id["bach/harpsichord_concertos/1"]["director"], "Nikolaus Harnoncourt")
        self.assertEqual(
            by_id["bach/harpsichord_concertos/1"]["ensemble"],
            "Concentus Musicus Wien",
        )
        self.assertEqual(by_id["bach/harpsichord_concertos/3"]["director"], "")
        self.assertEqual(
            by_id["bach/harpsichord_concertos/3"]["ensemble"],
            "English Chamber Orchestra",
        )
        gardiner = by_id["bach/suites/2"]
        self.assertEqual(gardiner["director"], "John Eliot Gardiner")
        self.assertEqual(gardiner["ensemble"], "English Baroque Soloists")
        blob = json.dumps(seed)
        self.assertNotIn(self.FORBIDDEN_SUITES_MBID, blob)
        self.assertNotIn("423 492-2", json.dumps(by_id["bach/suites/0"]["editions"]))

    def test_pages_are_identity_cards_without_a_signed_entry(self):
        works = {w["id"]: w for w in ident.public_identity_works(_seed())}
        for wid in ("bach/wtc", "bach/harpsichord_concertos", "bach/suites"):
            self.assertIn(wid, works, wid)
        wtc = works["bach/wtc"]["recordings"]
        hc = works["bach/harpsichord_concertos"]["recordings"]
        suites = works["bach/suites"]["recordings"]
        self.assertIn("bach/wtc/1", [r["id"] for r in wtc])
        _assert_human_cut(self, [r["id"] for r in hc], ["bach/harpsichord_concertos/0", "bach/harpsichord_concertos/2"])
        _assert_human_cut(self, [r["id"] for r in suites], ["bach/suites/0", "bach/suites/1"])

        gould = next(r for r in wtc if r["id"] == "bach/wtc/1")
        self.assertEqual(gould["soloists"], "Glenn Gould, piano")
        self.assertEqual(gould["published"], "Columbia/CBS, 1962–1971")
        self.assertEqual(
            [e["mbid"] for e in gould["editions"]],
            [self.GOULD_COMPLETE, self.GOULD_BOOK_I, self.GOULD_BOOK_II],
        )
        self.assertEqual(gould["editions"][0]["catno"], "SX4K 60150")
        self.assertEqual(gould["fact_strip"]["sessions"], "Book I 1962–1965; Book II 1966–1971")
        self.assertEqual(gould["fact_strip"]["venue"], "CBS 30th Street; Eaton's Auditorium")
        if gould["id"] not in _lux_ids():
            self.assertIsNone(gould["editorial"])
        else:
            self.assertEqual(gould["editorial"]["provenance"], "lux-researched")
        _assert_no_aggregate(self, gould, gould["id"])

        hc_by_id = {r["id"]: r for r in hc}
        pinnock = hc_by_id["bach/harpsichord_concertos/0"]
        leonhardt = hc_by_id["bach/harpsichord_concertos/2"]
        self.assertEqual(pinnock["published"], "Archiv, 1979–1981")
        self.assertEqual(pinnock["editions"][0]["mbid"], self.PINNOCK_HC)
        self.assertEqual(pinnock["editions"][0]["release_group_mbid"], self.PINNOCK_HC_RG)
        self.assertEqual(pinnock["editions"][0]["catno"], "471 754-2")
        self.assertNotIn("Avie", pinnock["published"])
        if pinnock["id"] not in _lux_ids():
            self.assertIsNone(pinnock["editorial"])
        else:
            self.assertEqual(pinnock["editorial"]["provenance"], "lux-researched")
        self.assertEqual(leonhardt["published"], "Telefunken/Teldec, 1967–1968")
        self.assertNotIn("Deutsche Harmonia Mundi", json.dumps(leonhardt))
        self.assertEqual(leonhardt["editions"][0]["mbid"], self.LEONHARDT)
        self.assertEqual(leonhardt["editions"][0]["release_group_mbid"], self.LEONHARDT_RG)
        self.assertEqual(leonhardt["editions"][0]["catno"], "4509-97452-2")
        self.assertIn("Herbert Tachezi", leonhardt["soloists"])
        self.assertIn("Bennebroek", leonhardt["fact_strip"]["venue"])
        if leonhardt["id"] not in _lux_ids():
            self.assertIsNone(leonhardt["editorial"])
        else:
            self.assertEqual(leonhardt["editorial"]["provenance"], "lux-researched")
        _assert_no_aggregate(self, pinnock, pinnock["id"])
        _assert_no_aggregate(self, leonhardt, leonhardt["id"])

        suites_by_id = {r["id"]: r for r in suites}
        suite_p = suites_by_id["bach/suites/0"]
        suite_h = suites_by_id["bach/suites/1"]
        self.assertEqual(suite_p["published"], "Archiv, 1978–1979")
        self.assertEqual(suite_p["editions"][0]["catno"], "2533 411")
        self.assertNotIn("mbid", suite_p["editions"][0])
        self.assertEqual(suite_p["fact_strip"]["sessions"], "June 1978; Suite no. 4 on 3 August 1979")
        self.assertEqual(
            suite_p["fact_strip"]["contents_note"],
            "First LP of Suites nos. 1 and 3, Archiv 2533 411 (1979).",
        )
        if suite_p["id"] not in _lux_ids():
            self.assertIsNone(suite_p["editorial"])
        else:
            self.assertEqual(suite_p["editorial"]["provenance"], "lux-researched")
        self.assertEqual(suite_h["published"], "Telefunken, 1966")
        self.assertEqual(suite_h["editions"][0]["catno"], "SAWT 9509/10-A")
        self.assertNotIn("mbid", suite_h["editions"][0])
        self.assertEqual(suite_h["fact_strip"]["venue"], "Casino Zögernitz")
        self.assertEqual(
            suite_h["fact_strip"]["contents_note"],
            "First issue Telefunken Das Alte Werk SAWT 9509/10-A (℗ 1967).",
        )
        if suite_h["id"] not in _lux_ids():
            self.assertIsNone(suite_h["editorial"])
        else:
            self.assertEqual(suite_h["editorial"]["provenance"], "lux-researched")
        _assert_no_aggregate(self, suite_p, suite_p["id"])
        _assert_no_aggregate(self, suite_h, suite_h["id"])

        for html_id, banned in (
            ("bach/wtc", ("bach/wtc/0", "Wanda Landowska", "Angela Hewitt", "1955")),
            ("bach/harpsichord_concertos", (
                "bach/harpsichord_concertos/1",
                "bach/harpsichord_concertos/3",
                "bach/harpsichord_concertos/4",
                "Murray Perahia",
                "Karl Richter",
                "Deutsche Harmonia Mundi",
            )),
            ("bach/suites", (
                "bach/suites/2",
                "John Eliot Gardiner",
                "423 492-2",
                self.FORBIDDEN_SUITES_MBID,
                "439 780-2",
            )),
        ):
            html = _page(html_id)
            # The suites note names the wrong faces so they are not the edition.
            if html_id == "bach/suites":
                cat = _embedded_catalogue(html)
                eds = [
                    e for r in cat["works"][0]["recordings"] for e in r["editions"]
                ]
                blob = json.dumps(eds)
                self.assertNotIn("423 492-2", blob)
                self.assertNotIn("439 780-2", blob)
                self.assertNotIn(self.FORBIDDEN_SUITES_MBID, blob)
                self.assertNotIn("mbid", blob)
                self.assertNotIn("423 492-2", html)
                self.assertNotIn("439 780-2", html)
                self.assertNotIn("No later remake", html)
                self.assertIn("Archiv 2533 411 (1979)", html)
                self.assertIn("SAWT 9509/10-A", html)
            else:
                cat = _embedded_catalogue(html)
                assessed_ids = {r["id"] for r in cat["works"][0]["recordings"]}
                rec_blob = json.dumps(cat["works"][0]["recordings"])
                for token in banned:
                    if token in assessed_ids or token in rec_blob:
                        continue
                    self.assertNotIn(token, html, f"{html_id} leaked {token}")
            if html_id != "bach/suites":
                continue
            for token in ("bach/suites/2", "John Eliot Gardiner"):
                self.assertNotIn(token, html, token)


if __name__ == "__main__":
    unittest.main()
