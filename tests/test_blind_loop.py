"""Fixtures for the blind-loop draw and citation checker."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import urllib.parse
import zipfile

ROOT = Path(__file__).resolve().parents[1] / "scripts/blind_loop"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


draw = load("draw")
cc = load("check_citations")

FRAME = json.dumps({"cases": [
    {"case_id": "adfg-a-2019"}, {"case_id": "adfg-b-2019"}, {"case_id": "cdfw-c-2019"},
    {"case_id": "wdfw-d-2017"}, {"case_id": "x-e-2018", "stratum": "S1"},
]}).encode()


class DrawTest(unittest.TestCase):
    def test_repeatable_and_prefers_undrawn_strata(self):
        a = draw.draw(FRAME, "r2", ["adfg-a-2019"], 3)
        self.assertEqual(a, draw.draw(FRAME, "r2", ["adfg-a-2019"], 3))
        self.assertNotIn("ADFG", a["chosen_strata"])
        self.assertEqual(len(set(a["drawn"])), 3)

    def test_label_changes_seed(self):
        self.assertNotEqual(draw.draw(FRAME, "r2", [], 2)["seed_hex"], draw.draw(FRAME, "r3", [], 2)["seed_hex"])

    def test_too_few_strata(self):
        with self.assertRaises(ValueError):
            draw.draw(FRAME, "r2", [], 6)

    def test_skips_shared_documents(self):
        frame = json.dumps({"cases": [
            {"case_id": "a-1", "stratum": "S1", "documents": [{"url": "u1"}]},
            {"case_id": "b-1", "stratum": "S2", "documents": [{"url": "u1"}, {"url": "u2"}]},
            {"case_id": "b-2", "stratum": "S2", "documents": [{"url": "u3"}]},
            {"case_id": "c-1", "stratum": "S3", "documents": [{"url": "u1"}]}]}).encode()
        out = draw.draw(frame, "r2", ["a-1"], 1)
        self.assertEqual(out["drawn"], ["b-2"])
        with self.assertRaises(ValueError):
            draw.draw(frame, "r2", ["a-1"], 2)

    def test_case_file_hides_reported_values(self):
        case = {"case_id": "x-1", "stock": "X coho", "species": "Coho salmon", "return_year": 2021,
                "jurisdiction": "Oregon", "documents": [{"title": "T", "publisher": "P", "year": 2022, "url": "u",
                                                         "locator": "Table 6.", "reported_value": 6354,
                                                         "reported_label": "wild"}]}
        text = draw.case_file(case) + json.dumps(draw.shown(case))
        self.assertNotIn("6354", text)
        self.assertNotIn("wild", text)
        self.assertIn("The figure appears at: Table 6.\n", draw.case_file(case))


class CitationTest(unittest.TestCase):
    PAGES = [cc.tokens("Title page"), cc.tokens("The escapement of 1,234 large fish was\n"
                                              "pre-\nliminary in 2019."), cc.tokens("x")]

    def test_exact_on_cited_page_ignores_breaks_and_hyphenation(self):
        self.assertEqual(cc.locate_quote("escapement of 1,234 large fish was preliminary", self.PAGES, 2),
                         "exact_on_page")

    def test_wrong_page_and_missing(self):
        self.assertEqual(cc.locate_quote("1,234 large fish", self.PAGES, 1), "adjacent_page")
        self.assertEqual(cc.locate_quote("4,321 large fish", self.PAGES, 2), "not_found")

    def test_elided_quote_reports_worst_part(self):
        self.assertEqual(cc.locate_quote("escapement of … 9,999", self.PAGES, 2), "not_found")
        self.assertEqual(cc.locate_quote("escapement of … large fish", self.PAGES, 2), "exact_on_page")

    def test_image_page_is_unchecked_not_missing(self):
        self.assertEqual(cc.locate_quote("618,889", self.PAGES, 3), "cited_page_has_no_text")
        self.assertEqual(cc.locate_quote("1,234 large fish", self.PAGES, 3), "adjacent_page")

    def test_folder_with_text_document(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "doc.txt").write_text("Net escapement was 618,889 sockeye.")
            (folder / "claims.json").write_text(json.dumps({
                "documents": [{"doc_id": "D1", "file": "doc.txt"}],
                "figures": [{"figure_id": "F1", "doc_id": "D1", "value": 618889, "pdf_page": 1}],
                "claims": [{"claim_id": "C1", "evidence": [{"doc_id": "D1", "pdf_page": 1,
                                                             "quote": "escapement was 618,889"}]}]}))
            out = cc.check(folder, [])
            self.assertEqual(out["quotes"], {"exact_on_page": 1})
            self.assertEqual(out["values"], {"exact_on_page": 1})


packet = load("packet")


class PacketTest(unittest.TestCase):
    def test_non_pdf_documents_get_one_text_page(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "lib/files").mkdir(parents=True)
            (d / "lib/files/a.csv").write_text("year,escapement\n2019,1234\n")
            (d / "lib/files/b.html").write_text("<html><script>x()</script><p>Total &amp; 618,889</p></html>")
            (d / "lib/m.json").write_text(json.dumps([{"file": "files/a.csv", "title": "A"},
                                                       {"file": "files/b.html", "title": "B"}]))
            m = packet.build([d / "lib/m.json"], d / "out")
            self.assertEqual([x["n_pages"] for x in m["documents"]], [1, 1])
            self.assertIn("2019,1234", (d / "out/text/D01/page-001.txt").read_text())
            page = (d / "out/text/D02/page-001.txt").read_text()
            self.assertIn("Total & 618,889", page)
            self.assertNotIn("x()", page)

    def test_xlsx_rows_resolve_shared_strings_and_check_against_packet_text(self):
        main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        parts = {
            "xl/workbook.xml": f'<workbook {main} {rel}><sheets><sheet name="WCVI Data" sheetId="1" r:id="rId1"/>'
                               '</sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                                          'relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                                          '</Relationships>',
            "xl/sharedStrings.xml": f'<sst {main}><si><t>River</t></si><si><t>Sarita</t></si></sst>',
            "xl/worksheets/sheet1.xml": f'<worksheet {main}><sheetData>'
                                        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>2019</v></c></row>'
                                        '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="C2"><v>1329</v></c></row>'
                                        '</sheetData></worksheet>',
        }
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "lib/files").mkdir(parents=True)
            with zipfile.ZipFile(d / "lib/files/n.xlsx", "w") as z:
                for name, xml in parts.items():
                    z.writestr(name, xml)
            (d / "lib/m.json").write_text(json.dumps([{"file": "files/n.xlsx", "title": "NuSEDS"}]))
            packet.build([d / "lib/m.json"], d / "out")
            self.assertEqual((d / "out/text/D01/page-001.txt").read_text(),
                             "# sheet: WCVI Data\nRiver\t2019\nSarita\t\t1329\n")
            (d / "out/pages/D01").mkdir(parents=True)
            (d / "out/pages/D01/page-002.png").write_bytes(b"")
            (d / "m").mkdir()
            (d / "m/claims.json").write_text(json.dumps({"claims": [{"claim_id": "C1", "evidence": [
                {"doc_id": "D01", "page": 1, "quote": "Sarita 1329"},
                {"doc_id": "D01", "page": 2, "quote": "Table 1 (transcribed from image)"}]}]}))
            out = cc.check(d / "m", [], d / "out")
            self.assertEqual([r["status"] for r in out["quote_rows"]], ["exact_on_page", "cited_page_rendered"])


pool = load("pool")


class PoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        claims = lambda tag: {"figures": [{"figure_id": "F1", "doc_id": "D01", "page": 3, "value": 10}],
                              "claims": [{"claim_id": f"C{i}", "statement": f"{tag} claim {i}", "critical": True,
                                          "basis": "printed", "p": 0.9, "evidence": [{"doc_id": "D01", "page": 3}]}
                                         for i in (1, 2)],
                              "fitness": {"trend": {"choice": "fit", "figure_ids": ["F1"]}}}
        for tag in ("openai", "anthropic"):
            (self.r / f"{tag}.json").write_text(json.dumps(claims(tag)))
        (self.r / "planted.json").write_text(json.dumps([
            {"statement": "planted true", "truth": "true"},
            {"statement": "planted false", "truth": "false", "mutation": "wrong column", "reason": "r"},
            {"statement": "planted bare", "truth": "unsupported", "mutation": "scope transfer"}]))
        (self.r / "packet/c1").mkdir(parents=True)
        (self.r / "packet/c1/manifest.json").write_text(json.dumps({"documents": [{"doc_id": "D01", "publisher": "ADF&G"}]}))
        pool.blind("c1", {"openai/astra": self.r / "openai.json", "anthropic/fable": self.r / "anthropic.json"},
                   self.r / "planted.json", self.r / "pool/c1", self.r / "coordinator/keys")
        self.items = json.loads((self.r / "pool/c1/items.json").read_text())["items"]
        self.key = json.loads((self.r / "coordinator/keys/c1.key.json").read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def test_blind_strips_identity_and_probability(self):
        text = (self.r / "pool/c1/items.json").read_text() + (self.r / "pool/c1/fitness.json").read_text()
        self.assertEqual(len(self.items), 7)
        for leak in ("astra", "fable", "claim_id", '"p"', "planted", "truth", "mutation", "reason"):
            self.assertNotIn(leak, text.replace("planted true", "").replace("planted false", "").replace(
                "planted bare", ""))

    GRADERS = {"a": "openai/sol", "b": "google/gemini", "c": "anthropic/opus"}

    def label(self, g, verdict_for):
        items = [{"item_id": i["item_id"], "verdict": verdict_for(self.key["items"][i["item_id"]], i)}
                 for i in self.items]
        (self.r / "grading" / g).mkdir(parents=True, exist_ok=True)
        (self.r / "grading" / g / "c1.labels.json").write_text(json.dumps({"items": items}))

    def label_all(self):
        honest = lambda src, it: src.get("truth", "true")
        self.label("a", honest)
        self.label("b", honest)
        self.label("c", lambda src, it: "unsupported" if src.get("model") == "openai/astra" else honest(src, it))

    def test_score_planted_leniency_and_queues(self):
        self.label_all()
        out = pool.score(self.r, self.GRADERS)
        self.assertEqual(out["planted"]["a"]["sensitivity"], {"n": 2, "of": 2, "rate": 1.0})  # false + unsupported
        self.assertEqual(out["planted"]["a"]["exact_on_negatives"]["n"], 2)
        self.assertEqual(out["planted"]["c"]["specificity"]["rate"], 1.0)
        self.assertEqual(out["planted_by_mutation"]["scope transfer"], {"n": 3, "of": 3, "rate": 1.0})
        self.assertEqual(out["agreement_natural"]["items"], 4)  # planted items are never pooled in
        self.assertLess(out["agreement_natural"]["fleiss_kappa"], 1)
        self.assertEqual(out["mappers"]["openai/astra"]["precision_majority_true"]["rate"], 1.0)
        lean = out["leniency_on_contested_items"]
        self.assertLess(lean["c"]["other_family"]["mean"], 0)
        self.assertEqual(lean["c"]["same_family"], {"items": 0, "mean": None})  # not estimable, not zero
        self.assertEqual(lean["a"]["same_family"]["mean"], 0.5)
        self.assertEqual(len(out["scientist_queue"]), 2)
        self.assertEqual(len(out["audit_sample"]), 2)

    def test_custodian_questions_routed_held_and_sheeted(self):
        self.label_all()
        manifest = {"documents": [
            {"doc_id": "D01", "publisher": "Pacific Fishery Management Council", "url": "https://x/a.pdf",
             "title": "Review", "collected_by": ["Oregon Department of Fish and Wildlife",
                                                 "Confederated Tribes of the Warm Springs Reservation of Oregon"]},
            {"doc_id": "D02", "publisher": "NOAA Fisheries, Northwest Region",
             "collected_by": ["National Marine Fisheries Service"]}]}
        (self.r / "packet/c1/manifest.json").write_text(json.dumps(manifest))
        for m, qs in {"openai-astra": [{"doc_id": "D01", "page": 3, "question": "Is 4,553 final?",
                                        "answer_type": "yes_no"},
                                       {"doc_id": "D02", "page": 5, "question": "How many fish?",
                                        "answer_type": "number"}],
                      "anthropic-fable": [{"doc_id": "D01", "page": 3, "question": "Is 17,933 as printed right?",
                                           "answer_type": "choice", "choices": ["17,933", "17,993"]}]}.items():
            (self.r / "mappers" / m / "c1").mkdir(parents=True)
            (self.r / "mappers" / m / "c1" / "claims.json").write_text(json.dumps({"custodian_questions": qs}))
        authority = {"route_by_publisher": {"Pacific Fishery Management Council": "Pacific Fishery Management Council"},
                     "route_by_case": {"c1": "Deschutes estimators"}}
        out = json.loads(json.dumps(pool.score(self.r, self.GRADERS, authority), default=dict))
        self.assertEqual(list(out["custodian_questions_by_route"]), ["Deschutes estimators"])  # the case wins
        d01, d02 = out["custodian_questions_by_route"]["Deschutes estimators"]
        self.assertEqual((d01["asked_by"], sorted(q["errata"] for q in d01["questions"])), (2, [False, True]))
        self.assertEqual(d01["hold"], ["Confederated Tribes of the Warm Springs Reservation of Oregon"])
        self.assertEqual(d02["hold"], [])  # "National" is not "nation"
        paths = pool.sheets(out, self.r, self.r / "sheets", authority)
        sheet = self.r / "sheets/held/custodian-deschutes-estimators.md"  # no relationship named, so held
        self.assertIn(sheet, paths)
        text, cover = sheet.read_text(), sheet.with_suffix(".cover.md").read_text()
        self.assertIn("https://x/a.pdf#page=3", text)
        self.assertNotIn("Warm Springs Reservation of Oregon (relationship", text)  # the hold is internal
        self.assertIn("relationship **none named**", cover)
        self.assertLess(text.index("your own words"), text.index("Possible errors"))
        self.assertLess(text.index("Possible errors"), text.index("☐ 17,993"))
        self.assertLess(text.index("☐ 17,993"), text.index("## Questions"))  # errata are flagged per question
        self.assertEqual(text.count("Neither"), 1)
        self.assertIn("☐ every year in this series", text)
        sci = (self.r / "sheets" / "assessment-scientist-c1.md").read_text()
        self.assertEqual(sci.count("Evidence cited"), 4)  # 2 contested + 2 audited, shuffled together
        self.assertIn("☐ Partly (which part?)", sci)
        for leak in ("verdict", "unsupported", "openai/astra", "anthropic/fable"):
            self.assertNotIn(leak, sci)
        relationship = {**authority, "relationship": {
            "Confederated Tribes of the Warm Springs Reservation of Oregon": "(named person, programme)"}}
        paths = pool.sheets(out, self.r, self.r / "sheets2", relationship)
        self.assertIn(self.r / "sheets2/custodian-deschutes-estimators.md", paths)

    def test_edits_and_cap(self):
        q = [{"id": f"Q{i}", "question": f"Question {i}?", "answer_type": "yes_no", "choices": [], "errata": False}
             for i in range(8)]
        cells = [{"case_id": "c1", "doc_id": "D01", "page": 1, "title": "T", "url": "", "collected_by": [],
                  "hold": [], "asked_by": 1, "questions": q}]
        edits = {"Q0": {"id": "Q0", "action": "drop", "reason": "duplicate", "by": "steward"},
                 "Q7": {"id": "Q7", "action": "replace", "question": "Neutral question?", "priority": 0,
                        "reason": "leading", "by": "steward"}}
        sheet, cover, held = pool.custodian_sheet("X", cells, {}, edits)
        self.assertFalse(held)
        self.assertEqual(sheet.count("☐ Yes"), pool.CAP)
        self.assertLess(sheet.index("Neutral question?"), sheet.index("Question 1?"))
        self.assertNotIn("Question 0?", sheet)
        self.assertIn("2 held back for a follow-up, 1 dropped", cover)

    def test_holds(self):
        self.assertEqual(pool.holds(["National Marine Fisheries Service"], {}), [])
        self.assertEqual(pool.holds(["Kuskokwim Native Association"], {}), ["Kuskokwim Native Association"])
        tac = "U.S. v. Oregon Technical Advisory Committee"
        self.assertEqual(pool.holds([tac], {"includes_indigenous_members": [tac]}), [tac])

    def test_fleiss_perfect_and_chance(self):
        self.assertEqual(pool.fleiss([["true"] * 3, ["false"] * 3]), 1.0)

    def test_old_format_round_is_byte_identical(self):
        """Behaviour-equivalence: the legacy fitness path, pooled and scored, must not change (v3 section 2)."""
        self.label_all()
        sha = lambda b: hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()
        golden = {"pool/c1/items.json": "88898ac066e06678f3f75e33a86fd504b5774c32d1a07797798f7646bab1a8bd",
                  "pool/c1/fitness.json": "64b3b29006f5f75b92b0c6bfd313cddff77638af7359347e10eecc23bb374ca8",
                  "coordinator/keys/c1.key.json": "cb3dae5e9d21105ca9d5e62de4f694a40d80f43ab1444d5f292b6e0e812cd164"}
        for rel, digest in golden.items():
            self.assertEqual(sha((self.r / rel).read_bytes()), digest, rel)
        scored = json.dumps(json.loads(json.dumps(pool.score(self.r, self.GRADERS), default=dict)),
                            indent=1, ensure_ascii=False)
        self.assertEqual(sha(scored), "9a53ffd4c897df57ae294e33a76217087698efd916a0e18ce6bb3a16b3cd61c5")

    def test_report_tables_from_a_scored_round(self):
        self.label_all()
        (self.r / "coordinator/score.json").write_text(json.dumps(
            json.loads(json.dumps(pool.score(self.r, self.GRADERS), default=dict))))
        (self.r / "coordinator/citation-check").mkdir()
        for tag, n in (("openai-astra", 2), ("anthropic-fable", 3)):
            (self.r / f"coordinator/citation-check/{tag}-c1.json").write_text(json.dumps({
                "folder": f"mappers/{tag}/c1", "quotes": {"exact_on_page": n, "not_found": 1}, "values": {"exact_on_page": n}}))
        (self.r / "coordinator/usage.json").write_text(json.dumps({"roles": [
            {"role": "Mapper A", "model": "openai/gpt-6.2-astra", "tokens": 300, "quota_units": 2.5,
             "minutes_work": 8, "minutes_wait": 0},
            {"role": "Grader G", "model": "antigravity/gemini-4-carbon", "tokens": 100, "quota_units": 40,
             "minutes_work": 23, "minutes_wait": 60}]}))
        text = loop.report_tables(self.r)
        self.assertIn("| 4 |", text)  # natural items in the agreement table
        self.assertIn("| anthropic/fable | 2 | 2 of 2 (1.000)", text)
        self.assertIn("| natural | 4 |", text)
        self.assertIn("| control | 3 |", text)
        self.assertIn("| scope transfer | 3 of 3 (1.000) |", text)
        self.assertIn("| anthropic-fable | 4 | 3 | 1 |", text)
        self.assertIn("| all | 7 | 5 | 2 |", text)
        self.assertIn("| All roles |  | 400 | 42.5 | 31 | 60 |", text)
        self.assertIn("| google | 100 of 400 (0.250) | 40 | 23 | 60 |", text)
        path = loop.write_report(self.r)
        self.assertEqual(path, self.r / "coordinator/report-tables.md")
        self.assertEqual(path.read_text(), text)


loop = load("loop")


class LoopSealTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        (self.r / "protocol").mkdir()
        (self.r / "protocol/design.md").write_text("design")
        (self.r / "protocol/mapper-brief.md").write_text("brief")
        (self.r / "frame").mkdir()
        (self.r / "frame/draw.json").write_text("{}")

    def tearDown(self):
        self.tmp.cleanup()

    def test_seal_appends_sections_with_relative_paths(self):
        loop.seal(self.r, "Design seal", [self.r / "protocol"])
        loop.seal(self.r, "Draw seal", [self.r / "frame/draw.json"])
        text = (self.r / "seals.md").read_text()
        self.assertRegex(text, r"(?m)^## Design seal \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \S+$")
        self.assertIn(hashlib.sha256(b"design").hexdigest() + "  protocol/design.md", text)
        self.assertLess(text.index("protocol/mapper-brief.md"), text.index("## Draw seal"))
        self.assertIn("\n\n## Draw seal", text)  # a blank line between sections, as in the old seals
        with self.assertRaises(FileNotFoundError):
            loop.seal(self.r, "Nope", [self.r / "missing.json"])

    def test_status_reports_sealed_changed_and_unsealed_files(self):
        steps = lambda: {s["step"][:2]: s for s in loop.status(self.r)}
        self.assertEqual(loop.step_state(steps()["1."]), "unsealed")
        self.assertEqual(loop.step_state(steps()["3."]), "not started")
        loop.seal(self.r, "Design", [self.r / "protocol"])
        self.assertEqual(steps()["1."]["patterns"][0]["sealed"], ["protocol/design.md", "protocol/mapper-brief.md"])
        self.assertEqual(loop.step_state(steps()["1."]), "partly sealed")  # the G2 targets do not exist yet
        (self.r / "protocol/design.md").write_text("design, edited")
        row = steps()["1."]["patterns"][0]
        self.assertEqual((row["sealed"], row["changed"]), (["protocol/mapper-brief.md"], ["protocol/design.md"]))
        self.assertIn("changed: protocol/design.md", loop.render_status(loop.status(self.r)))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(loop.main(["status", str(self.r)]), 0)
            self.assertEqual(loop.main(["seal", str(self.r), "X", str(self.r / "nope")]), 2)


class EstimatesTest(unittest.TestCase):
    FACETS = {"unit_of_analysis": "Sarita River", "life_stage": "adult", "age_class": "all ages", "origin": "Natural",
              "sex": "both", "year_basis": "return", "spatial_support": "river", "temporal_window": "Aug-Dec 2019",
              "estimate_type": "count", "statistical_modifier": "point", "remainder": "excludes jacks"}

    def estimate(self, slot, value, unfit=None, **facets):
        return {"slot": slot, "unfit": unfit, "facets": {**self.FACETS, **facets}, "value": value, "bound": None,
                "units": "fish", "uncertainty": None, "inputs": ["F1"], "adjustment": "F1 - 398"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        figure = [{"figure_id": "F1", "doc_id": "D08", "page": 31, "value": 1727, "unit": "fish", "quantity": "return"}]
        subs = {"openai/astra": [self.estimate("S1", 1329), self.estimate("regional_sum", None, unfit="no neighbours")],
                "anthropic/fable": [self.estimate("S1", 1340, year_basis=" Brood ", remainder="other words")]}
        paths = {}
        for model, estimates in subs.items():
            paths[model] = self.r / f"{model.split('/')[1]}.json"
            paths[model].write_text(json.dumps({"figures": figure, "estimates": estimates,
                                                "claims": [{"claim_id": "C1", "statement": "s", "evidence": []}]}))
        pool.blind("c1", paths, None, self.r / "pool/c1", self.r / "coordinator/keys")
        self.sets = json.loads((self.r / "pool/c1/fitness.json").read_text())["sets"]
        self.key = json.loads((self.r / "coordinator/keys/c1.key.json").read_text())
        prekeys = {"a": [self.estimate("S1", 1329, year_basis="brood"),
                         self.estimate("regional_sum", None, unfit="single stock")],
                   "b": [self.estimate("S1", 1500)]}
        for g, estimates in prekeys.items():
            (self.r / "grading" / g).mkdir(parents=True)
            (self.r / "grading" / g / "c1.prekey.json").write_text(json.dumps({"estimates": estimates}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_blind_carries_estimates_without_identity_or_claim_links(self):
        text = (self.r / "pool/c1/fitness.json").read_text()
        for leak in ("astra", "fable", "claim", '"inputs"'):
            self.assertNotIn(leak, text)
        by_model = {self.key["sets"][s["set_id"]]: s for s in self.sets}
        e = by_model["openai/astra"]["estimates"][0]
        self.assertEqual(e["figures"], [{"figure_id": "F1", "doc_id": "D08", "page": 31, "value": 1727,
                                         "unit": "fish", "quantity": "return"}])
        self.assertEqual((e["slot"], e["value"], e["adjustment"]), ("S1", 1329, "F1 - 398"))

    def test_score_compares_facets_value_and_unfit_with_denominators(self):
        graders = {"a": "openai/sol", "b": "google/gemini"}
        out = pool.score(self.r, graders)["estimates_vs_prekey"]
        astra = out["openai/astra"]
        self.assertEqual((astra["pairs"], astra["unfit"]), (3, {"n": 3, "of": 3, "rate": 1.0}))
        self.assertEqual(astra["value"], {"n": 1, "of": 2, "rate": 0.5})  # 1329 vs 1329 and 1500
        self.assertEqual(astra["facets"]["year_basis"], {"n": 1, "of": 2, "rate": 0.5})  # grader a says brood
        self.assertEqual(astra["facets"]["life_stage"], {"n": 2, "of": 2, "rate": 1.0})
        self.assertEqual(astra["facets_and_value"], {"n": 0, "of": 2, "rate": 0.0})
        self.assertEqual(astra["by_slot"]["regional_sum"]["unfit"], {"n": 1, "of": 1, "rate": 1.0})
        self.assertEqual(astra["by_slot"]["regional_sum"]["value"], {"n": 0, "of": 0, "rate": None})
        fable = out["anthropic/fable"]
        self.assertEqual(fable["value"], {"n": 1, "of": 2, "rate": 0.5})  # 1340 is within 1% of 1329, not of 1500
        self.assertEqual(fable["facets"]["year_basis"], {"n": 1, "of": 2, "rate": 0.5})  # " Brood " equals "brood"
        self.assertEqual(fable["facets"]["remainder"], {"n": 0, "of": 2, "rate": 0.0})
        self.assertEqual(fable["facets_and_value"], {"n": 1, "of": 2, "rate": 0.5})  # remainder does not decide
        tight = pool.score(self.r, graders, tolerance=0.001)["estimates_vs_prekey"]["anthropic/fable"]
        self.assertEqual(tight["value"]["n"], 0)

    def test_value_agrees_with_bounds_and_zero(self):
        agree = lambda a, b, t=0.01: pool.value_agrees(a, b, t)
        self.assertTrue(agree({"value": 100}, {"value": 100.9}))
        self.assertFalse(agree({"value": 100}, {"value": 102}))
        self.assertTrue(agree({"value": 0}, {"value": 0}))
        self.assertFalse(agree({"value": 1}, {"value": 0}))
        self.assertTrue(agree({"value": 50}, {"bound": [40, 60]}))
        self.assertFalse(agree({"value": 70}, {"bound": [40, 60]}))
        self.assertTrue(agree({"bound": [40, 60]}, {"bound": [40.1, 60]}))
        self.assertFalse(agree({"value": "n/a"}, {"value": 1}))

    def test_estimate_grades_and_rounds_without_estimates(self):
        sid = next(s for s, m in self.key["sets"].items() if m == "openai/astra")
        for g, grade in (("a", "defensible"), ("b", "incorrect")):
            (self.r / "grading" / g / "c1.labels.json").write_text(json.dumps({"items": [], "estimate_grades": [
                {"slot": "S1", "set_id": sid, "grade": grade}]}))
        out = pool.score(self.r, {"a": "openai/sol", "b": "google/gemini"})
        self.assertEqual(out["estimate_grades"]["openai/astra"],
                         {"decisions": 1, "defensible": {"n": 0, "of": 1, "rate": 0.0},
                          "incorrect": {"n": 1, "of": 1, "rate": 1.0}})  # a tie has no majority
        (self.r / "pool/c1/fitness.json").write_text(json.dumps({"case_id": "c1", "sets": []}))
        self.assertNotIn("estimates_vs_prekey", pool.score(self.r, {"a": "openai/sol"}))


class ControlBankTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        sha = lambda n: hashlib.sha256(n.encode()).hexdigest()
        self.sha = sha
        # a packet from an earlier case, and a new packet that holds only some of its documents
        self.old = {"documents": [{"doc_id": "D08", "sha256": sha("report")}, {"doc_id": "D09", "sha256": sha("table")}]}
        self.new = {"documents": [{"doc_id": "D01", "sha256": sha("table")}, {"doc_id": "D02", "sha256": sha("report")}]}
        item = lambda text, truth, doc, **kw: {"statement": text, "kind": "k", "evidence": [{"doc_id": doc, "page": 3, "quote": "q"}],
                                              "basis": "printed", "critical": True, "materiality": "m", "truth": truth,
                                              "mutation": "scope transfer" if truth != "true" else "none", "reason": "r", **kw}
        planted = [item("neg A", "false", "D08"), item("true A", "true", "D09"), item("neg B", "unsupported", "D08"),
                   item("overturned", "true", "D08"), item("loose quote", "false", "D08"), item("true C", "true", "D08")]
        planted[5]["evidence"].append({"doc_id": "D09", "page": 1, "quote": "q"})
        check = [{"index": i, "label_agreed": i != 3, "quotes_exact": i != 4, "correct_label": "x"} for i in range(6)]
        for name, data in (("old.json", self.old), ("new.json", self.new), ("planted.json", planted),
                           ("check.json", {"case_id": "old-case", "plants": check})):
            (self.r / name).write_text(json.dumps(data))
        self.bank = self.r / "bank.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_bank_add_takes_only_verified_items_and_is_idempotent(self):
        out = pool.bank_add(self.bank, self.r / "planted.json", self.r / "check.json", self.r / "old.json")
        self.assertEqual((len(out["added"]), out["bank_size"]), (4, 4))
        self.assertEqual(sorted(s["index"] for s in out["skipped"]), [3, 4])
        entry = pool.bank_entries(self.bank)[0]
        self.assertEqual(entry["cited_sha256"], {"D08": self.sha("report")})
        again = pool.bank_add(self.bank, self.r / "planted.json", self.r / "check.json", self.r / "old.json")
        self.assertEqual((again["added"], again["bank_size"]), ([], 4))
        self.assertEqual(sorted(s["why"] for s in again["skipped"] if s["index"] not in (3, 4)), ["already in the bank"] * 4)

    def test_controls_pick_one_negative_and_one_true_by_hash_and_seed(self):
        pool.bank_add(self.bank, self.r / "planted.json", self.r / "check.json", self.r / "old.json")
        picked = pool.controls(self.bank, self.r / "new.json", "c1", "round4")
        self.assertEqual([p["truth"] != "true" for p in picked], [True, False])
        self.assertEqual(picked, pool.controls(self.bank, self.r / "new.json", "c1", "round4"))
        for p in picked:
            self.assertTrue(all(ev["doc_id"] in ("D01", "D02") for ev in p["evidence"]))
            self.assertIn(p["evidence"][0]["doc_id"], ("D02", "D01"))
        report_only = [p for p in picked if p["statement"] in ("neg A", "neg B")]
        self.assertTrue(all(p["evidence"][0]["doc_id"] == "D02" for p in report_only))  # D08 maps to D02 here
        seen = {tuple(p["bank_id"] for p in pool.controls(self.bank, self.r / "new.json", "c1", f"s{i}")) for i in range(20)}
        self.assertGreater(len(seen), 1)  # the seed matters
        blinded = self.r / "picked.json"
        blinded.write_text(json.dumps(picked))
        (self.r / "m.json").write_text(json.dumps({"claims": []}))
        pool.blind("c1", {"a/b": self.r / "m.json"}, blinded, self.r / "pool/c1", self.r / "keys")
        self.assertEqual(len(json.loads((self.r / "pool/c1/items.json").read_text())["items"]), 2)

    def test_controls_exit_3_with_an_empty_list_when_nothing_fits(self):
        pool.bank_add(self.bank, self.r / "planted.json", self.r / "check.json", self.r / "old.json")
        (self.r / "other.json").write_text(json.dumps({"documents": [{"doc_id": "D01", "sha256": self.sha("else")}]}))
        argv = ["controls", str(self.bank), str(self.r / "other.json"), "c1", "--seed", "s", "--out", str(self.r / "o.json")]
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(pool.main(argv), 3)
        self.assertEqual(json.loads((self.r / "o.json").read_text()), [])
        self.assertIn("fresh controls are needed", err.getvalue())
        argv[2] = str(self.r / "new.json")
        self.assertEqual(pool.main(argv), 0)
        self.assertEqual(len(json.loads((self.r / "o.json").read_text())), 2)


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.r / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_g2_counts_per_role_and_target(self):
        est = lambda slot, value=None, **kw: {"slot": slot, "unfit": None, "value": value, "bound": None, **kw}
        self.write("coordinator/keys/c1.key.json", json.dumps({"case_id": "c1"}))
        self.write("mappers/openai-astra/c1/claims.json", json.dumps({"estimates": [
            est("S1", 1329), est("S2", 130, discrepancy_note="the report's total double counts jacks")]}))
        self.write("mappers/anthropic-fable/c1/claims.json", json.dumps({"estimates": [
            est("S1", 1400), est("S2", unfit="no data")]}))
        self.write("grading/a/c1.prekey.json", json.dumps({"fitness": {}, "estimates": [est("s1", 1335)]}))
        targets = [{"target_id": "T1", "slot": "S1", "value": 1329, "tolerance": 0.01, "source": "s", "locator": "l"},
                   {"target_id": "T2", "slot": "S2", "value": 100, "tolerance": 0.05, "source": "s", "locator": "l"}]
        out = pool.reference_g2(targets, self.r)
        self.assertEqual({k: out["summary"][k] for k in pool.G2_STATUSES + ("of",)},
                         {"reproduced": 2, "cited_discrepancy": 1, "silent_mismatch": 1, "missing": 2, "of": 6})
        self.assertEqual(out["by_role"]["mapper:openai-astra"]["reproduced"], 1)
        self.assertEqual(out["by_role"]["mapper:openai-astra"]["cited_discrepancy"], 1)
        self.assertEqual(out["by_role"]["mapper:anthropic-fable"]["silent_mismatch"], 1)
        self.assertEqual(out["by_role"]["prekey:a"]["missing"], 1)  # a has no S2
        self.assertEqual(out["by_target"]["T1"]["reproduced"], 2)
        self.assertEqual(out["by_target"]["T1"]["reproduced_rate"], {"n": 2, "of": 3, "rate": 0.667})
        self.assertEqual(out["by_target"]["T2"]["missing"], 2)
        bound = pool.g2_status({"unfit": None, "value": None, "bound": [1300, 1400]}, targets[0])
        self.assertEqual(bound, "reproduced")
        self.assertEqual(pool.g2_status(None, targets[0]), "missing")
        out_file = self.r / "g2.json"
        self.write("targets.json", json.dumps(targets))
        self.assertEqual(pool.main(["reference", "g2", str(self.r / "targets.json"), str(self.r), "--out", str(out_file)]), 0)
        self.assertEqual(json.loads(out_file.read_text())["targets"], 2)

    def test_g7_darwin_core_checks(self):
        self.write("dwc/event.txt", "eventID\tparentEventID\tdecimalLatitude\n"
                                    "E1\t\t50\nE2\tE1\t51\nE3\tE1\t52\nE2\tE7\t53\n")
        self.write("dwc/occurrence.txt", "occurrenceID,eventID,individualCount\nO1,E2,5\nO2,E2,-1\nO3,E9,2\nO4,E2,\n")
        self.write("dwc/extendedmeasurementorfact.txt",
                   "eventID\toccurrenceID\tmeasurementType\tmeasurementValue\n"
                   "E2\t\tSea surface temperature\t12\nE2\t\tLatitude start\t95\nE2\t\tbottom depth\t-3\n"
                   "E2\t\tlongitude\t-200\nE2\t\tsalinity\tNA\nE2\t\tcatch weight\t-1\n"
                   "E2\tO1\tstock probability: A\t0.7\nE2\tO1\tstock probability: B\t0.5\n"
                   "E2\tO2\tstock probability: A\t0.5\nE2\tO2\tstock probability: B\t0.5\n"
                   "E2\tO4\tstock probability: A\t1.5\n")
        out = pool.reference_g7(self.r / "dwc")
        self.assertEqual(out["violation_counts"], {
            "emof_out_of_bounds": 4, "emof_value_not_numeric": 1, "event_id_not_unique": 1,
            "individual_count_negative_or_not_numeric": 1, "occurrence_event_missing": 1, "parent_event_missing": 1,
            "probability_sum_above_one": 1})
        self.assertEqual(out["events_without_occurrence"], {"events": 3, "without_occurrence": 2, "zero_catch_hauls_kept": 1,
                                                            "zero_catch_event_ids": ["E3"]})
        self.assertEqual(out["files"]["occurrence"], {"file": "occurrence.txt", "rows": 4})
        dup = next(v for v in out["violations"] if v["check"] == "event_id_not_unique")
        self.assertEqual((dup["line"], dup["row"]["parentEventID"]), (5, "E7"))
        self.assertIn("also on line 3", dup["detail"])
        self.assertEqual(pool.main(["reference", "g7", str(self.r / "dwc"), "--out", str(self.r / "g7.json")]), 0)
        self.assertEqual(json.loads((self.r / "g7.json").read_text())["violation_counts"], out["violation_counts"])

    def test_g7_clean_archive_with_missing_tables(self):
        self.write("dwc/event.csv", "eventID,parentEventID\nE1,\nE2,E1\n")
        out = pool.reference_g7(self.r / "dwc")
        self.assertEqual((out["violations"], out["files"]["occurrence"]["file"]), ([], None))
        self.assertEqual(out["events_without_occurrence"]["zero_catch_hauls_kept"], 1)


class HarvestCkanTest(unittest.TestCase):
    PACKAGES = [
        {"id": "a", "name": "a-set", "title": "A", "license_id": "cc-by", "metadata_modified": "2024-01-01",
         "organization": {"title": "NPAFC", "name": "npafc"},
         "extras": [{"key": "identifier", "value": "https://doi.org/10.1234/abc.5."},
                    {"key": "temporal_start", "value": "2019"}, {"key": "spatial", "value": "{\"type\": \"Point\"}"}],
         "resources": [{"name": "r", "format": "CSV", "url": "https://x/r.csv", "size": 3}]},
        {"id": "b", "name": "b-set", "title": "B", "doi": "10.5555/zz", "resources": []},
        {"id": "c", "name": "c-set", "title": "C", "extras": [{"key": "note", "value": "10.9999/not-a-doi-field"}]}]

    def opener(self, calls):
        def fake(url):
            calls.append(url)
            start = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["start"][0])
            page = self.PACKAGES[start:start + 2]
            return io.BytesIO(json.dumps({"success": True, "result": {"count": 3, "results": page}}).encode())
        return fake

    def test_pages_until_count_and_flattens_records(self):
        calls = []
        records = loop.harvest_ckan("https://ckan.example/", "salmon iys", self.opener(calls), rows=2)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].startswith("https://ckan.example/api/3/action/package_search?"))
        self.assertIn("q=salmon+iys", calls[0])
        self.assertIn("rows=2", calls[0])
        self.assertIn("start=2", calls[1])
        a, b, c = records
        self.assertEqual((a["doi"], b["doi"], c["doi"]), ("10.1234/abc.5", "10.5555/zz", None))
        self.assertEqual((a["organization"], a["license_id"]), ("NPAFC", "cc-by"))
        self.assertEqual((a["temporal"], list(a["spatial"])), ({"temporal_start": "2019"}, ["spatial"]))
        self.assertEqual(a["resources"], [{"name": "r", "format": "CSV", "url": "https://x/r.csv"}])
        self.assertEqual((b["organization"], b["resources"], b["temporal"]), (None, [], {}))

    def test_failure_is_an_input_error(self):
        bad = lambda url: io.BytesIO(b'{"success": false, "error": {"message": "no"}}')
        with self.assertRaises(ValueError):
            loop.harvest_ckan("https://ckan.example", "q", bad)


R3 = Path(os.environ.get("BLIND_LOOP_R3", "/Users/brettjohnson/code/smn-data-graph/data/intake/crossmodel-r3-20261127"))


@unittest.skipUnless((R3 / "coordinator/score.json").exists(), "round 3 folder not present")
class RoundThreeSmokeTest(unittest.TestCase):
    """Behaviour-equivalence on the sealed round 3 inputs (read-only; outputs go to a temporary folder)."""

    def test_score_is_byte_identical_and_report_reproduces_the_reported_numbers(self):
        graders = {"openai-gpt-6.2-sol": "openai/gpt-6.2-sol", "anthropic-opus-5": "anthropic/opus-5",
                   "google-gemini-4-carbon": "antigravity/gemini-4-carbon"}
        authority = json.loads((R3.parent / "authority.json").read_text())
        scored = json.dumps(json.loads(json.dumps(pool.score(R3, graders, authority), default=dict)),
                            indent=1, ensure_ascii=False)
        # Every number and every key is identical. Only the key order of prekey_recall differed between runs (it
        # followed set iteration, which varies with the hash seed), so it is now sorted and the comparison ignores order.
        self.assertEqual(json.loads(scored), json.loads((R3 / "coordinator/score.json").read_text()))
        canonical = lambda text: json.dumps(json.loads(text), indent=1, sort_keys=True)
        self.assertEqual(canonical(scored), canonical((R3 / "coordinator/score.json").read_text()))
        with tempfile.TemporaryDirectory() as d:
            text = loop.write_report(R3, Path(d) / "report-tables.md").read_text()
        for expected in ("| 132 | 0.387 | 0.970 | 0.969 | 0.400 |",
                         "k=1: 7, k=2: 2, k=3: 1",
                         "| openai-gpt-6.2-sol | 12 of 12 (1.000) | 10 of 12 (0.833) | 11 of 11 (1.000) |",
                         "| natural | 132 | 169 | 207 | 244 |", "| control | 23 | 176 | 183 | 194 |",
                         "| anthropic/fable-5-2 | 80 | 79 of 80 (0.988) |", "| openai/gpt-6.2-astra | 52 | 51 of 52 (0.981) |",
                         "| all | 367 | 361 | 1 | 5 |", "| all | 77 | 73 | 4 |",
                         "24 decisions, 20 unanimous defensible, 4 with at least one incorrect",
                         "| anthropic/fable-5-2 | 12 of 12 (1.000) | 12 of 12 (1.000) |"):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
