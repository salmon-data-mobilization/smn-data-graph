"""Fixtures for the cohort calendar: brood years, age notation and stage windows."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / "scripts/cohort/calendar.py"
spec = importlib.util.spec_from_file_location("cohort_calendar", PATH)  # not "calendar": that is the standard library's
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)


class BroodYearTest(unittest.TestCase):
    def test_known_cases(self):
        self.assertEqual(cal.brood_year("2019-02-20", 2, 1, "european"), 2015)  # sockeye 1.2, second ocean winter
        self.assertEqual(cal.brood_year("2020-03-01", 1, 1, "european"), 2017)  # sockeye 1.1, first ocean winter
        self.assertEqual(cal.brood_year("2022-02-15", 1, 0, "european"), 2020)  # pink, one ocean winter

    def test_november_and_december_belong_to_the_winter_that_ends_next_year(self):
        self.assertEqual(cal.winter_year("2018-11-20"), 2019)
        self.assertEqual(cal.winter_year("2019-04-30"), 2019)
        self.assertEqual(cal.winter_year("2019-07-15"), 2019)
        self.assertEqual(cal.brood_year("2018-12-05", 2, 1, "european"), 2015)

    def test_gilbert_rich_subscript_is_freshwater_years_counting_emergence(self):
        self.assertEqual(cal.brood_year("2019-02-20", 2, 2, "gilbert_rich"), 2015)  # 4_2 is 1.2
        with self.assertRaises(ValueError):
            cal.brood_year("2019-02-20", 2, 1, "american")
        with self.assertRaises(ValueError):
            cal.brood_year("2019-02-20", 0, 1)
        with self.assertRaises(ValueError):
            cal.brood_year("2019-02-20", 2, 0, "gilbert_rich")


class AgeNotationTest(unittest.TestCase):
    def test_conversions_round_trip(self):
        self.assertEqual(cal.european_to_gilbert_rich(1, 2), (4, 2))
        self.assertEqual(cal.european_to_gilbert_rich(2, 2), (5, 3))
        self.assertEqual(cal.european_to_gilbert_rich(0, 2), (3, 1))
        for f in range(4):
            for w in range(1, 5):
                self.assertEqual(cal.gilbert_rich_to_european(*cal.european_to_gilbert_rich(f, w)), (f, w))
        with self.assertRaises(ValueError):
            cal.gilbert_rich_to_european(1, 3)

    def test_parse_either_notation(self):
        self.assertEqual(cal.parse_age("1.2"), (1, 2))
        self.assertEqual(cal.parse_age("4_2"), (1, 2))
        self.assertEqual(cal.parse_age(" 3_1 "), (0, 2))
        with self.assertRaises(ValueError):
            cal.parse_age("42")
        self.assertEqual(cal.format_age(1, 2), "1.2 (4_2)")


class StageWindowsTest(unittest.TestCase):
    def test_sockeye_1_2_from_brood_2015(self):
        stages = {s["stage"]: s for s in cal.stage_windows("sockeye", 2015, 1, 2)}
        self.assertEqual(list(stages), ["spawning", "incubation", "freshwater rearing", "smolt outmigration",
                                        "ocean winter 1", "ocean winter 2", "return"])
        self.assertEqual(stages["spawning"]["start"], "2015-08-15")
        self.assertEqual(stages["incubation"]["end"], "2016-05-15")
        self.assertEqual((stages["freshwater rearing"]["start"], stages["freshwater rearing"]["end"]),
                         ("2016-05-01", "2017-04-30"))
        self.assertEqual(stages["smolt outmigration"]["start"], "2017-05-01")
        self.assertEqual((stages["ocean winter 2"]["start"], stages["ocean winter 2"]["end"], stages["ocean winter 2"]["winter_year"]),
                         ("2018-11-01", "2019-04-30", 2019))
        self.assertEqual(stages["return"]["start"][:4], "2019")

    def test_pink_goes_straight_to_sea(self):
        stages = {s["stage"]: s for s in cal.stage_windows("pink", 2020, 0, 1)}
        self.assertNotIn("freshwater rearing", stages)
        self.assertEqual(stages["smolt outmigration"]["start"], "2021-03-15")
        self.assertEqual(stages["ocean winter 1"]["winter_year"], 2022)
        self.assertEqual(stages["return"]["end"], "2022-10-15")

    def test_untabled_species_and_ages_are_rejected(self):
        with self.assertRaises(ValueError):
            cal.stage_windows("chum", 2015, 0, 3)
        with self.assertRaises(ValueError):
            cal.stage_windows("pink", 2020, 1, 1)
        with self.assertRaises(ValueError):
            cal.stage_windows("sockeye", 2015, 1, 0)


class OverlapTest(unittest.TestCase):
    def test_sockeye_cohorts_at_sea_in_each_winter(self):
        rows = cal.overlap("sockeye", [2019, 2020, 2022], ["1.1", "1.2", "1.3", "2.2", "2.3"])
        pick = lambda winter, age, k: next(r for r in rows if (r["winter"], r["age"], r["ocean_winter"]) == (winter, age, k))
        second = pick(2019, "1.2 (4_2)", 2)
        self.assertEqual((second["brood_year"], second["entry_year"], second["return_year"]), (2015, 2017, 2019))
        self.assertEqual((pick(2019, "1.2 (4_2)", 1)["brood_year"], pick(2019, "1.2 (4_2)", 1)["return_year"]), (2016, 2020))
        self.assertEqual(pick(2020, "1.1 (3_2)", 1)["brood_year"], 2017)
        self.assertEqual(len(rows), 3 * (1 + 2 + 3 + 2 + 3))  # one row per ocean winter of each age, in each winter

    def test_pink(self):
        rows = cal.overlap("pink", [2022], ["0.1"])
        self.assertEqual([(r["brood_year"], r["return_year"]) for r in rows], [(2020, 2022)])

    def test_cli_prints_each_winter_and_rejects_bad_input(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cal.main(["overlap", "--species", "sockeye", "--winters", "2019,2022", "--ages", "1.1,4_2"])
            bad = cal.main(["overlap", "--species", "chum", "--winters", "2019", "--ages", "0.3"])
        text = out.getvalue()
        self.assertEqual((code, bad), (0, 2))
        self.assertIn("winter 2019\n  age 1.1 (3_2), ocean winter 1: brood 2016, entered sea 2018, returns 2019", text)
        self.assertIn("age 1.2 (4_2), ocean winter 2: brood 2015, entered sea 2017, returns 2019", text)
        self.assertIn("winter 2022", text)
        self.assertIn("no windows for 'chum'", err.getvalue())


class CrosswalkTest(unittest.TestCase):
    def test_brood_year_to_entry_and_return_years(self):
        out = cal.crosswalk(1, 2, brood=2015)
        self.assertEqual((out["entry_year"], out["return_year"], out["brood_year"]), (2017, 2019, 2015))
        self.assertEqual(out["age"], {"european": "1.2", "gilbert_rich": "4_2", "gilbert_rich_subscript": "4\u2082", "total_age": 4})
        self.assertFalse(out["ambiguous"])
        out = cal.crosswalk(0, 1, brood=2020)  # pink, or a sea-type sockeye: 3_1 style
        self.assertEqual((out["entry_year"], out["return_year"]), (2021, 2022))

    def test_gilbert_rich_both_ways(self):
        self.assertEqual(cal.crosswalk(2, 2, brood=2014)["age"]["gilbert_rich"], "5_3")
        self.assertEqual(cal.crosswalk(*cal.parse_age("5_3"), brood=2014)["age"]["european"], "2.2")
        self.assertEqual(cal.crosswalk(*cal.parse_age("4_2"), brood=2015)["age"]["gilbert_rich_subscript"], "4\u2082")
        self.assertEqual(cal.crosswalk(*cal.parse_age("4_2"), brood=2015)["age"]["european"], "1.2")

    def test_one_one_caught_in_march_2022_counts_the_winter_in_progress(self):
        out = cal.crosswalk(1, 1, capture_year=2022, month=3)
        self.assertEqual((out["brood_year"], out["entry_year"], out["return_year"]), (2019, 2021, 2022))
        self.assertEqual(out["annulus"], "counted")
        self.assertTrue(out["ambiguous"])  # the reader's convention is not stated
        self.assertEqual(out["flags"], ["winter_in_progress"])
        self.assertEqual((out["alternative"]["brood_year"], out["alternative"]["entry_year"],
                          out["alternative"]["return_year"]), (2018, 2020, 2021))

    def test_a_stated_convention_settles_the_case(self):
        counted = cal.crosswalk(1, 1, capture_year=2022, month=3, annulus="counted")
        self.assertEqual((counted["brood_year"], counted["ambiguous"], "alternative" in counted), (2019, False, False))
        not_counted = cal.crosswalk(1, 1, capture_year=2022, month=3, annulus="not_counted")
        self.assertEqual((not_counted["brood_year"], not_counted["entry_year"], not_counted["ambiguous"]), (2018, 2020, False))

    def test_only_november_to_april_is_ambiguous(self):
        for month in range(1, 13):
            out = cal.crosswalk(1, 1, capture_year=2022, month=month)
            self.assertEqual(out["ambiguous"], month in (11, 12, 1, 2, 3, 4), month)
        july = cal.crosswalk(1, 1, capture_year=2022, month=7)
        self.assertEqual((july["brood_year"], july["entry_year"], july["return_year"]), (2019, 2021, 2022))
        self.assertIsNone(july["annulus"])

    def test_november_and_december_belong_to_the_winter_that_ends_next_year(self):
        out = cal.crosswalk(1, 1, capture_year=2021, month=11)
        self.assertEqual((out["brood_year"], out["entry_year"], out["return_year"], out["ambiguous"]), (2019, 2021, 2022, True))
        self.assertEqual(cal.crosswalk(1, 1, capture_year=2021, month=11, annulus="not_counted")["brood_year"], 2018)

    def test_agrees_with_brood_year_for_every_month(self):
        for month in range(1, 13):
            for f, w in ((0, 1), (1, 1), (1, 2), (2, 3)):
                self.assertEqual(cal.crosswalk(f, w, capture_year=2022, month=month, annulus="counted")["brood_year"],
                                 cal.brood_year(f"2022-{month:02d}-15", w, f, "european"), (month, f, w))

    def test_forward_and_back_agree_for_every_month_and_convention(self):
        for brood in (2015, 2019):
            for f, w in ((0, 1), (1, 1), (1, 2), (2, 2)):
                for month in range(1, 13):
                    for annulus in cal.ANNULUS:
                        fwd = cal.crosswalk(f, w, brood=brood, month=month, annulus=annulus)
                        back = cal.crosswalk(f, w, capture_year=fwd["capture_year"], month=month, annulus=annulus)
                        self.assertEqual((back["brood_year"], back["entry_year"], back["return_year"]),
                                         (brood, brood + f + 1, brood + f + 1 + w), (brood, f, w, month, annulus))

    def test_invalid_input(self):
        for kwargs in ({"brood": 2015, "capture_year": 2022, "month": 3}, {}, {"capture_year": 2022},
                       {"brood": 2015, "month": 13}, {"brood": 2015, "annulus": "maybe"}):
            with self.assertRaises(ValueError, msg=kwargs):
                cal.crosswalk(1, 1, **kwargs)
        with self.assertRaises(ValueError):
            cal.crosswalk(1, 0, brood=2015)

    def test_cli(self):
        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return cal.main(["crosswalk", *argv]), out.getvalue(), err.getvalue()
        code, out, _ = run("--age", "1.1", "--capture", "2022-03")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["brood_year"], 2019)
        code, out, _ = run("--freshwater", "2", "--ocean", "2", "--brood", "2014", "--annulus", "counted")
        self.assertEqual((code, json.loads(out)["age"]["gilbert_rich"]), (0, "5_3"))
        self.assertEqual(json.loads(run("--age", "5_3", "--brood", "2014")[1])["age"]["european"], "2.2")
        self.assertEqual(run("--age", "1.1")[0], 2)
        self.assertEqual(run("--age", "1.1", "--brood", "2019", "--capture", "2022-03")[0], 2)
        self.assertEqual(run("--age", "1.1", "--capture", "March 2022")[0], 2)
        self.assertEqual(run("--brood", "2019")[0], 2)


if __name__ == "__main__":
    unittest.main()
