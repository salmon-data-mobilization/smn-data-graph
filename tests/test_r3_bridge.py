"""Fixtures for the round 3 stated-estimate bridge."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "scripts/blind_loop"
spec = importlib.util.spec_from_file_location("pool", ROOT / "pool.py")
pool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pool)


class StatedValueTest(unittest.TestCase):
    def test_reads_only_explicit_statements(self):
        read = lambda text: pool.stated_value(text)["value"]
        self.assertEqual(read("S = 1,329 adults spawning in river, all origins"), 1329)
        self.assertEqual(read("S for brood 2005 is about 333 spawners; confirm whether total"), 333)
        self.assertEqual(read("Use 333 once with disjoint same-year estimates"), 333)
        self.assertEqual(read("Add to Upper Skagit (8,602) and Lower Sauk (378) to get 10,903; never add to the aggregate"), 10903)
        self.assertEqual(read("Upper Skagit 8,602 + Lower Sauk 378 + Lower Skagit 1,923 = 10,903 in D04"), 10903)
        self.assertEqual(read("S = 10,151.5 total spawners"), 10151.5)

    def test_numbers_that_are_not_stated_estimates_are_not_read(self):
        for text in ("the 141 jacks in I2409 are excluded, so it is not TOTAL_RETURN_TO_RIVER (O2409 = 1868)",
                     "1,329 counts total naturally spawning adults", "fry outmigrants for brood 2019 (538,276) are available",
                     "", None):
            out = pool.stated_value(text)
            self.assertIsNone(out["value"], text)
            self.assertEqual(out["reason"], "no stated value")

    def test_two_different_values_are_ambiguous_not_picked(self):
        out = pool.stated_value("S = 333, though use 343 once the loss is added")
        self.assertIsNone(out["value"])
        self.assertEqual((out["reason"], out["candidates"]), ("ambiguous", [333.0, 343.0]))
        self.assertEqual(pool.stated_value("S = 333; S for brood 2005 is 333")["value"], 333)  # the same value twice


class Round3BridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data):
        path = self.r / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def decision(self, choice, conditions, figure_ids=("F1",)):
        return {"choice": choice, "conditions": conditions, "figure_ids": list(figure_ids), "rationale": ""}

    def build(self):
        figures = [{"figure_id": "F1", "value": 100, "unit": "fish"}, {"figure_id": "F2", "value": 7, "unit": "fish"}]
        self.write("mappers/m1/c1/claims.json", {"case_id": "c1", "figures": figures, "fitness": {
            "trend": self.decision("fit_with_adjustment", "Use one series."),
            "stock_recruit": self.decision("fit", "S = 1,000 spawners", ("F1", "F2")),
            "regional_sum": self.decision("unfit", "Do not sum.")}})
        self.write("mappers/m2/c1/claims.json", {"case_id": "c1", "figures": figures, "fitness": {
            "trend": self.decision("fit_with_adjustment", "One series."),
            "stock_recruit": self.decision("fit_with_adjustment", "Use 1,100 once."),
            "regional_sum": self.decision("unfit", "No.")}})
        for g, sr in (("g1", "fit"), ("g2", "fit_with_adjustment"), ("g3", "fit")):
            self.write(f"grading/{g}/c1.prekey.json", {"case_id": "c1", "fitness": {
                "trend": {"choice": "fit_with_adjustment", "conditions": ""},
                "stock_recruit": {"choice": sr, "conditions": "S = 2,000" if g == "g1" else "see text"},
                "regional_sum": {"choice": "unfit" if g != "g3" else "fit", "conditions": ""}}})

    def test_old_category_against_prekey_majority(self):
        self.build()
        old = pool.round3_bridge(self.r)["old_category_vs_prekey_majority"]
        # trend: both match. stock_recruit majority exact is "fit" (g1, g3): m1 matches, m2 does not; usable: both.
        # regional_sum majority is "unfit": both match.
        self.assertEqual((old["m1"]["exact"]["n"], old["m1"]["usable_or_unfit"]["n"], old["m1"]["decisions"]), (3, 3, 3))
        self.assertEqual((old["m2"]["exact"]["n"], old["m2"]["usable_or_unfit"]["n"]), (2, 3))

    def test_new_readings_are_counted_apart_and_never_imputed(self):
        self.build()
        out = pool.round3_bridge(self.r)
        self.assertEqual(out["new_stated_value"]["mapper"]["stated"], {"n": 2, "of": 6, "rate": 0.333})
        self.assertEqual(out["new_stated_value"]["mapper"]["missing"], {"no_stated_value": 4, "ambiguous": 0})
        self.assertEqual(out["new_stated_value"]["prekey"]["stated"]["n"], 1)
        trend = next(r for r in out["decisions"] if r["use"] == "trend")["mappers"]["m1"]
        self.assertIsNone(trend["stated"]["value"])  # F1 is linked, but its value is not read into the decision
        self.assertEqual(trend["linked_figure_values"], [100])
        sr = next(r for r in out["decisions"] if r["use"] == "stock_recruit")["mappers"]["m1"]
        self.assertEqual((sr["stated"]["value"], sr["linked_figure_values"]), (1000, [7, 100]))

    def test_agreement_within_the_tolerance_where_both_state_a_value(self):
        self.build()
        out = pool.round3_bridge(self.r, tolerance=0.01)["agreement_on_value"]
        self.assertEqual(out["mapper_vs_mapper"]["pairs"], 1)
        self.assertEqual(out["mapper_vs_mapper"]["agree"], 0)  # 1,000 against 1,100 is 9% of the second
        self.assertEqual(out["mapper_vs_prekey"]["pairs"], 2)  # m1 and m2 against g1 (2,000)
        self.assertEqual(out["mapper_vs_prekey"]["agree"], 0)
        listed = out["mapper_vs_mapper"]["listed"][0]
        self.assertEqual(listed["values"], [1000.0, 1100.0])
        self.assertEqual(pool.round3_bridge(self.r, tolerance=0.1)["agreement_on_value"]["mapper_vs_mapper"]["agree"], 1)

    def test_cli_writes_the_report(self):
        self.build()
        out = self.r / "bridge.json"
        self.assertEqual(pool.main(["bridge-r3", str(self.r), "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text())["tolerance"], 0.01)


if __name__ == "__main__":
    unittest.main()
