"""Fixtures for the frozen facet crosswalk and its bridge report."""

import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "scripts/blind_loop"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fx = load("facets")
pool = load("pool")


class CrosswalkTest(unittest.TestCase):
    def test_known_phrases(self):
        cases = [("life_stage", "all marine life stages caught (juvenile, immature, maturing), pooled", "mixed"),
                 ("life_stage", "fish in their first ocean winter (went to sea in 2021)", "juvenile_marine"),
                 ("age_class", "all ages pooled (aged and unaged)", "all_ages"),
                 ("age_class", "ocean age 1 = ADF&G European age x.1 (1.1 and 2.1)", "ocean_age_1"),
                 ("age_class", "1.2", "european_age"),
                 ("origin", "wild and hatchery combined, not distinguished", "mixed"),
                 ("origin", "reporting group BC_WA (British Columbia and Washington pooled)", "other"),
                 ("sex", "both sexes pooled", "both"),
                 ("sex", "females only", "female"),
                 ("year_basis", "calendar year of capture (winter-spring survey of 2019)", "catch_year"),
                 ("year_basis", "expedition year 2019", "survey_year"),
                 ("year_basis", "derived brood year", "brood_year"),
                 ("estimate_type", "census count of fish (sample catch; not an abundance estimate)", "observed_count"),
                 ("estimate_type", "nominal catch per unit effort, not standardised for depth layer", "cpue_or_density"),
                 ("estimate_type", "mean of in-situ CTD temperature", "physical_measurement"),
                 ("statistical_modifier", "total", "sum"),
                 ("statistical_modifier", "unweighted mean across stations; bound = observed minimum and maximum", "mean"),
                 ("statistical_modifier", "ratio of totals (sum of fish / sum of tow-hours)", "other")]
        for facet, text, value in cases:
            self.assertEqual(fx.crosswalk(facet, text), value, (facet, text))

    def test_list_values_pass_through(self):
        for facet, values in fx.LISTS.items():
            for v in values:
                self.assertEqual(fx.crosswalk(facet, v), v)
                self.assertEqual(fx.crosswalk(facet, v.replace("_", " ").upper()), v)

    def test_every_rule_yields_a_list_value(self):
        for facet, rules in fx.RULES.items():
            for _, value in rules:
                self.assertIn(value, fx.LISTS[facet])

    def test_unmapped_is_not_unknown_or_not_applicable(self):
        self.assertEqual(fx.crosswalk("life_stage", "unknown"), "unknown")
        self.assertEqual(fx.crosswalk("life_stage", "not applicable"), "not_applicable")
        self.assertEqual(fx.crosswalk("life_stage", "swimming around"), fx.UNMAPPED)
        self.assertEqual(fx.crosswalk("life_stage", ""), fx.UNMAPPED)
        self.assertEqual(fx.crosswalk("age_class", None), fx.UNMAPPED)
        self.assertEqual(fx.crosswalk("age_class", "freshwater and ocean ages read from scales"), fx.UNMAPPED)


class MatchTest(unittest.TestCase):
    def test_equal_values_match_unless_other_or_unmapped(self):
        self.assertTrue(fx.facets_match("origin", "wild", "Wild"))
        self.assertTrue(fx.facets_match("origin", "unknown", "unknown"))
        self.assertTrue(fx.facets_match("origin", "not applicable", "not_applicable"))
        self.assertFalse(fx.facets_match("origin", "wild", "hatchery"))
        self.assertFalse(fx.facets_match("origin", "BC_WA", "BC_WA"))  # two `other` values never match by label
        self.assertFalse(fx.facets_match("origin", "other", "other"))
        self.assertFalse(fx.facets_match("origin", "", ""))  # unmapped both
        self.assertFalse(fx.facets_match("origin", "swimming", "swimming"))
        self.assertFalse(fx.facets_match("origin", "unknown", "not applicable"))

    def test_different_phrasings_of_one_value_match(self):
        self.assertTrue(fx.facets_match("life_stage", "all stages caught", "ocean-phase juvenile and immature fish pooled"))
        self.assertTrue(fx.facets_match("estimate_type", "observed catch count", "census count of the retained catch"))

    def test_european_age_strings_must_agree_when_both_are_given(self):
        self.assertTrue(fx.facets_match("age_class", "european_age", "european_age"))
        self.assertTrue(fx.facets_match("age_class", "european_age", "european_age", "ages 1.2", "age 1.2 only"))
        self.assertFalse(fx.facets_match("age_class", "european_age", "european_age", "age 1.2", "age 2.2"))
        self.assertTrue(fx.facets_match("age_class", "european_age", "european_age", "age 4_2", "age 1.2"))
        self.assertEqual(fx.age_strings("6.589 and 2022-02-05"), set())

    def test_spatial_parts_match_on_bounds_region_and_vessels(self):
        a = "Gulf of Alaska grid fished by R/V Professor Kaganovskiy, roughly 47.6-56.7 N, 128-148 W"
        self.assertEqual(fx.facet_value("spatial_support", a), {
            "lat_bounds": [47.6, 56.7], "lon_bounds": [-148.0, -128.0], "region": "gulf_of_alaska",
            "vessels": ["kaganovsk"], "restricted": False})
        self.assertTrue(fx.facets_match("spatial_support", a, "Gulf of Alaska, tows between 47.6-56.7 N and 128.4-147.6 W"))
        self.assertFalse(fx.facets_match("spatial_support", a, "Gulf of Alaska, 40.0-56.7 N and 128.4-147.6 W"))
        self.assertFalse(fx.facets_match("spatial_support", "surveyed Gulf of Alaska", "Pan-Pacific: NPAFC zones 2-5"))
        self.assertFalse(fx.facets_match("spatial_support", "Pan-Pacific: NPAFC zones 2-5",
                                         "Pan-Pacific: NPAFC zones 2-5; restricted to the 8 of 10 stations with a CTD cast"))
        self.assertEqual(fx.facet_value("spatial_support", "the usual grid"), fx.UNMAPPED)
        self.assertEqual(fx.facet_value("spatial_support", "Pan-Pacific, the Franklin's tows are in the Gulf of Alaska")["region"],
                         "north_pacific")

    def test_temporal_parts_match_on_years_dates_and_months(self):
        self.assertTrue(fx.facets_match("temporal_window", "winter 2022", "2022-02-05 to 2022-04-18 (UTC)"))
        self.assertTrue(fx.facets_match("temporal_window", "February to April 2022", "trawl events 2022-02-05 to 2022-04-18"))
        self.assertFalse(fx.facets_match("temporal_window", "2022-02-05 to 2022-04-18", "2022-02-10 to 2022-04-18"))
        self.assertFalse(fx.facets_match("temporal_window", "winter 2019", "winter 2020"))
        self.assertEqual(fx.facet_value("temporal_window", "the winter survey"), fx.UNMAPPED)

    def test_unit_parts_match_on_kind_and_species(self):
        self.assertTrue(fx.facets_match("unit_of_analysis", "fish", "individual fish caught, summed over all events"))
        self.assertTrue(fx.facets_match("unit_of_analysis", "sockeye fish retained", "fish"))  # species on one side only
        self.assertFalse(fx.facets_match("unit_of_analysis", "sockeye fish retained", "pink fish retained"))
        self.assertFalse(fx.facets_match("unit_of_analysis", "fish", "trawl station (one value per station)"))
        self.assertFalse(fx.facets_match("unit_of_analysis", "fish per hour of surface tow", "fish"))
        self.assertEqual(fx.facet_value("unit_of_analysis", "aged assigned sockeye"), fx.UNMAPPED)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data):
        path = self.r / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def est(self, slot, **facets):
        return {"slot": slot, "unfit": None, "value": 1, "facets": facets}

    def build(self):
        self.write("coordinator/keys/c1.key.json", {"case_id": "c1"})
        self.write("mappers/m1/c1/claims.json", {"estimates": [
            self.est("S1", origin="wild and hatchery combined", sex="", year_basis="capture year"),
            self.est("S2", origin="BC_WA"), {"slot": "S3", "unfit": "no data", "facets": {"origin": "wild"}}]})
        self.write("mappers/m2/c1/claims.json", {"estimates": [
            self.est("S1", origin="hatchery and wild pooled", sex="", year_basis="calendar year of capture")]})
        self.write("grading/g1/c1.prekey.json", {"estimates": [
            self.est("s1", origin="wild and hatchery combined", sex="", year_basis="expedition year 2019"),
            self.est("S2", origin="BC_WA"), self.est("S3", origin="wild")]})

    def test_old_and_new_matches_and_coverage(self):
        self.build()
        out = pool.facet_bridge(self.r, frozen_commit="abc123")
        self.assertEqual(out["pairs"], {"mapper_vs_prekey": 3, "mapper_vs_mapper": 1})  # S3 is unfit on the mapper
        origin = out["all_pairs"]["origin"]
        # old: m1/g1 S1 and S2 match, m2/g1 S1 differs, m1/m2 S1 differs; new: both S1 pairs with g1 or m2 match
        self.assertEqual((origin["pairs"], origin["old_match"], origin["new_match"]), (4, 2, 3))
        self.assertEqual((origin["gained"], origin["lost_excluding_both_empty"]), (2, 1))  # BC_WA is `other`
        sex = out["all_pairs"]["sex"]
        self.assertEqual((sex["both_stated"], sex["old_match"], sex["old_match_both_empty"], sex["new_match"]), (0, 4, 4, 0))
        year = out["all_pairs"]["year_basis"]
        self.assertEqual((year["both_stated"], year["new_match"]), (3, 1))  # capture vs capture; survey differs
        self.assertEqual(out["by_pairing"]["mapper_vs_mapper"]["origin"]["pairs"], 1)
        cov = out["coverage"]["origin"]
        self.assertEqual((cov["total"], cov["mapped"], cov["of_which_other"], cov["empty"]), (6, 6, 2, 0))
        self.assertEqual(out["coverage"]["sex"]["empty"], 6)
        self.assertEqual(out["crosswalk"]["frozen_in_commit"], "abc123")

    def test_crosswalk_hash_is_the_git_blob_hash(self):
        path = self.r / "x.txt"
        path.write_bytes(b"hello\n")
        self.assertEqual(pool.git_blob_hash(path), "ce013625030ba8dba906f756967f9e9ca394464a")
        path = ROOT / "facets.py"
        self.assertEqual(pool.git_blob_hash(path), hashlib.sha1(b"blob %d\0" % path.stat().st_size + path.read_bytes()).hexdigest())

    def test_cli_writes_the_report(self):
        self.build()
        out = self.r / "bridge.json"
        self.assertEqual(pool.main(["facets", str(self.r), "--frozen-commit", "abc", "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text())["crosswalk"]["frozen_in_commit"], "abc")


if __name__ == "__main__":
    unittest.main()
