"""Fixtures for the cohort calendar: brood years, age notation and stage windows."""

import contextlib
import importlib.util
import io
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


if __name__ == "__main__":
    unittest.main()
