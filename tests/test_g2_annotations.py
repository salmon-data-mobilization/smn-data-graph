"""Fixtures for the G2 dispute annotations."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "scripts/blind_loop"
spec = importlib.util.spec_from_file_location("pool", ROOT / "pool.py")
pool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pool)


def target(tid, value, case="c1", **kw):
    return {"target_id": tid, "slot": tid, "value": value, "tolerance": 0.02, "case_id": case, **kw}


class AnnotationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        self.write("coordinator/keys/c1.key.json", {"case_id": "c1"})

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data):
        path = self.r / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def roles(self, **values):
        """Mapper and pre-key estimates by slot: {slot: [value per role]}; None is no estimate for that role."""
        for i, role in enumerate(("m1", "m2", "g1")):
            ests = [{"slot": slot, "unfit": None, "value": vs[i], "bound": None}
                    for slot, vs in values.items() if vs[i] is not None]
            self.write(f"{'mappers' if role[0] == 'm' else 'grading'}/{role}/c1" + ("/claims.json" if role[0] == "m" else ".prekey.json"),
                       {"case_id": "c1", "estimates": ests})

    def test_consensus_against_target(self):
        self.roles(A=[234, 234, 235], B=[234, 234, 224], C=[234, 234, None], D=[234, 260, 234], E=[100, 100, 100])
        targets = [target(t, 224) for t in "ABCD"] + [target("E", 100)]
        notes = pool.reference_g2(targets, self.r, annotate=True)["annotations"]
        self.assertEqual(notes["A"]["annotations"], ["consensus_against_target"])  # 234 and 235 are within 2% of each other
        self.assertNotIn("B", notes)  # one role reproduces the target
        self.assertNotIn("C", notes)  # one role has no value
        self.assertNotIn("D", notes)  # the roles disagree with each other
        self.assertNotIn("E", notes)  # all reproduce
        self.assertEqual(notes["A"]["consensus"], {"case_id": "c1", "roles": 3, "values": [234, 234, 235], "target": 224})

    def test_internal_inconsistency_from_a_share(self):
        self.roles(A=[234, 234, 234], B=[1, 1, 1], C=[2, 2, 2], D=[3, 3, 3])
        failing = {"kind": "share", "numerator_cell": "A", "denominator_cells": ["A", "B", "C", "D"], "printed": 0.414}
        holding = {"kind": "share", "numerator_cell": "B", "denominator_cells": ["A", "B", "C", "D"], "printed": 0.004}
        targets = [target("A", 224, consistency=failing), target("B", 1, consistency=holding), target("C", 2), target("D", 3)]
        notes = pool.reference_g2(targets, self.r, annotate=True)["annotations"]
        self.assertEqual(notes["A"]["annotations"], ["consensus_against_target", "target_internal_inconsistency"])
        self.assertEqual(notes["A"]["consistency"]["recomputed"], 224 / 230)
        self.assertEqual(notes["B"]["annotations"], [])  # 1/230 = 0.0043 rounds to the printed 0.004
        self.assertTrue(notes["B"]["consistency"]["holds"])

    def test_internal_inconsistency_from_a_total(self):
        self.roles(T=[10, 10, 10])
        parts = [target("P1", 4), target("P2", 5)]
        bad = pool.reference_g2([target("T", 10, consistency={"kind": "total", "total_cell": "T",
                                                              "component_cells": ["P1", "P2"]}), *parts],
                                self.r, annotate=True)["annotations"]
        self.assertEqual(bad["T"]["annotations"], ["target_internal_inconsistency"])  # 4 + 5 is not 10
        ok = pool.reference_g2([target("T", 9, consistency={"kind": "total", "total_cell": "T",
                                                            "component_cells": ["P1", "P2"]}), *parts],
                               self.r, annotate=True)["annotations"]
        self.assertTrue(ok["T"]["consistency"]["holds"])

    def test_counts_are_identical_with_and_without_annotations(self):
        self.roles(A=[234, 234, 234], B=[1, 1, 1], C=[2, 2, None], D=[3, 9, 3])
        check = {"kind": "share", "numerator_cell": "A", "denominator_cells": ["A", "B", "C", "D"], "printed": 0.414}
        targets = [target("A", 224, consistency=check), target("B", 1), target("C", 2), target("D", 3)]
        plain = pool.reference_g2(targets, self.r)
        annotated = pool.reference_g2(targets, self.r, annotate=True)
        self.assertNotIn("annotations", plain)
        self.assertTrue(annotated["annotations"])
        del annotated["annotations"]
        self.assertEqual(annotated, plain)  # summary, by_role, by_target and every row, class by class
        self.assertEqual(plain["summary"]["silent_mismatch"] + plain["summary"]["reproduced"]
                         + plain["summary"]["cited_discrepancy"] + plain["summary"]["missing"], plain["summary"]["of"])
        self.assertTrue(all(r["status"] == "silent_mismatch" for r in plain["rows"] if r["target_id"] == "A"))

    def test_bad_checks_are_input_errors(self):
        self.roles(A=[1, 1, 1])
        with self.assertRaises(KeyError):
            pool.reference_g2([target("A", 1, consistency={"kind": "total", "total_cell": "A", "component_cells": ["Z"]})],
                              self.r, annotate=True)
        with self.assertRaises(ValueError):
            pool.reference_g2([target("A", 1, consistency={"kind": "total", "total_cell": "A", "component_cells": ["B"]}),
                               target("B", None)], self.r, annotate=True)  # B has no printed value
        with self.assertRaises(ValueError):
            pool.reference_g2([target("A", 1, consistency={"kind": "mystery"})], self.r, annotate=True)

    def test_cli_annotate_flag(self):
        self.roles(A=[234, 234, 234])
        self.write("targets.json", [target("A", 224)])
        out = self.r / "g2.json"
        self.assertEqual(pool.main(["reference", "g2", str(self.r / "targets.json"), str(self.r), "--annotate",
                                    "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text())["annotations"]["A"]["annotations"], ["consensus_against_target"])
        self.write("bad.json", [target("A", 224, consistency={"kind": "mystery"})])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pool.main(["reference", "g2", str(self.r / "bad.json"), str(self.r), "--annotate"]), 2)


if __name__ == "__main__":
    unittest.main()
