"""Fixtures for the packet's data-file summaries."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1] / "scripts/blind_loop"
spec = importlib.util.spec_from_file_location("packet", ROOT / "packet.py")
packet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packet)

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def write_xlsx(path: Path, sheets: dict[str, list[list[str]]]) -> None:
    """A workbook of inline-string sheets (numbers as text are fine: the summaries read text)."""
    parts = {"xl/workbook.xml": f'<workbook {MAIN} {REL}><sheets>' + "".join(
                 f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheets, 1)) + '</sheets></workbook>',
             "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                           + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>'
                                                     for i in range(1, len(sheets) + 1)) + '</Relationships>'}
    for i, rows in enumerate(sheets.values(), 1):
        body = "".join(f'<row r="{r}">' + "".join(f'<c r="{chr(65 + c)}{r}" t="inlineStr"><is><t>{v}</t></is></c>'
                                                   for c, v in enumerate(row) if v != "") + "</row>"
                       for r, row in enumerate(rows, 1))
        parts[f"xl/worksheets/sheet{i}.xml"] = f"<worksheet {MAIN}><sheetData>{body}</sheetData></worksheet>"
    with zipfile.ZipFile(path, "w") as z:
        for name, xml in parts.items():
            z.writestr(name, xml)


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "lib/files").mkdir(parents=True)
        files = self.d / "lib/files"
        (files / "events.csv").write_text("eventID,station,cruise,year\nE1,S1,K,2019.0\nE2,S1,K,2019\nE3,S2,K,2020\n\nE4,S3,L,2020\n")
        (files / "catch.csv").write_text("catchID,eventID,species,\nC1,E1,sockeye,a\nC2,E1,pink,b\nC3,E3,pink,c\nC4,,chum,d\n")
        write_xlsx(files / "stations.xlsx", {"Stations": [["station", "lat", "cruise"], ["S1", "50.1", "K"], ["S2", "51.2", "K"],
                                                            ["S3", "52.3", "L"]],
                                              "Notes": [["note"], ["x"]]})
        (files / "page.html").write_text("<p>no table</p>")
        (self.d / "lib/m.json").write_text(json.dumps([{"file": f"files/{n}", "title": n} for n in
                                                       ("events.csv", "catch.csv", "stations.xlsx", "page.html")]))
        self.m = packet.build([self.d / "lib/m.json"], self.d / "out")
        self.ids = {x["title"]: x["doc_id"] for x in self.m["documents"]}

    def tearDown(self):
        self.tmp.cleanup()

    def summary(self, title):
        return json.loads((self.d / "out/summaries" / f"{self.ids[title]}.json").read_text())

    def test_columns_rows_and_candidate_keys(self):
        t = self.summary("events.csv")["tables"][0]
        self.assertEqual((t["rows"], [c["name"] for c in t["columns"]]), (4, ["eventID", "station", "cruise", "year"]))  # the blank row is not data
        self.assertEqual(t["candidate_keys"], ["eventID"])
        station = next(c for c in t["columns"] if c["name"] == "station")
        self.assertEqual((station["non_null"], station["distinct"]), (4, 3))
        catch = self.summary("catch.csv")["tables"][0]
        self.assertEqual([c["name"] for c in catch["columns"]], ["catchID", "eventID", "species", "col4"])  # blank header
        self.assertEqual(catch["candidate_keys"], ["catchID", "col4"])  # eventID has a null: not a key
        event_col = next(c for c in catch["columns"] if c["name"] == "eventID")
        self.assertEqual((event_col["non_null"], event_col["distinct"]), (3, 2))

    def test_join_cardinality_in_both_directions(self):
        events = {j["other_doc_id"] + ":" + j["column"]: j for j in self.summary("events.csv")["tables"][0]["joins"]}
        catch_join = events[f"{self.ids['catch.csv']}:eventID"]
        self.assertEqual((catch_join["cardinality"], catch_join["shared_values"], catch_join["inner_join_rows"]),
                         ("one_to_many", 2, 3))  # E1 matches two catch rows, E3 one; E2 and E4 none
        self.assertEqual((catch_join["keyed"], catch_join["fan_out"]), (True, False))
        flipped = {j["column"]: j for j in self.summary("catch.csv")["tables"][0]["joins"]}["eventID"]
        self.assertEqual((flipped["cardinality"], flipped["inner_join_rows"]), ("many_to_one", 3))
        station = {(j["other_doc_id"], j["column"]): j for j in self.summary("events.csv")["tables"][0]["joins"]}
        s = station[(self.ids["stations.xlsx"], "station")]
        self.assertEqual((s["cardinality"], s["shared_values"], s["inner_join_rows"]), ("many_to_one", 3, 4))

    def test_many_to_many_is_a_fan_out(self):
        cruise = next(j for j in self.summary("events.csv")["tables"][0]["joins"]
                      if j["column"] == "cruise" and j["other_doc_id"] == self.ids["stations.xlsx"])
        self.assertEqual((cruise["cardinality"], cruise["fan_out"], cruise["inner_join_rows"]), ("many_to_many", True, 3 * 2 + 1 * 1))
        self.assertFalse(cruise["keyed"])

    def test_whole_numbers_compare_across_files(self):
        write_xlsx(self.d / "lib/files/years.xlsx", {"Y": [["year", "n"], ["2019", "1"], ["2020", "2"]]})
        (self.d / "lib/m.json").write_text(json.dumps([{"file": "files/events.csv", "title": "events.csv"},
                                                       {"file": "files/years.xlsx", "title": "years.xlsx"}]))
        m = packet.build([self.d / "lib/m.json"], self.d / "out2")
        ids = {x["title"]: x["doc_id"] for x in m["documents"]}
        year = next(j for j in json.loads((self.d / "out2/summaries" / f"{ids['events.csv']}.json").read_text())["tables"][0]["joins"]
                    if j["column"] == "year")
        self.assertEqual((year["shared_values"], year["cardinality"]), (2, "many_to_one"))  # "2019.0" is 2019

    def test_sheets_are_separate_tables_and_other_documents_have_none(self):
        stations = self.summary("stations.xlsx")
        self.assertEqual([(t["table"], t["rows"]) for t in stations["tables"]], [("Stations", 3), ("Notes", 1)])
        self.assertEqual(stations["tables"][0]["candidate_keys"], ["station", "lat"])
        self.assertEqual(stations["tables"][1]["joins"], [])
        self.assertFalse((self.d / "out/summaries" / f"{self.ids['page.html']}.json").exists())
        by_title = {x["title"]: x for x in self.m["documents"]}
        self.assertEqual(by_title["events.csv"]["summary"], f"summaries/{self.ids['events.csv']}.json")
        self.assertNotIn("summary", by_title["page.html"])

    def test_a_rebuild_does_not_duplicate_tables(self):
        packet.build([self.d / "lib/m.json"], self.d / "out")
        self.assertEqual(len(self.summary("stations.xlsx")["tables"]), 2)

    def test_tab_separated_files(self):
        (self.d / "lib/files/t.tsv").write_text("a\tb\n1\t2\n3\t4\n")
        (self.d / "lib/m.json").write_text(json.dumps([{"file": "files/t.tsv", "title": "t.tsv"}]))
        m = packet.build([self.d / "lib/m.json"], self.d / "out3")
        t = json.loads((self.d / "out3/summaries/D01.json").read_text())["tables"][0]
        self.assertEqual(([c["name"] for c in t["columns"]], t["rows"], t["candidate_keys"]), (["a", "b"], 2, ["a", "b"]))


if __name__ == "__main__":
    unittest.main()
