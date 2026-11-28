#!/usr/bin/env python3
"""Freeze a case's document packet: manifest, page-level text and images of sparse pages.

Reads one or more librarian manifests (JSON lists of documents, each with a
local "file" path), merges them by SHA-256, copies each document into
<out>/docs/, and writes <out>/text/<doc_id>/page-NNN.txt for every PDF page.
Any other document (CSV, HTML, XLSX, TXT) becomes a single page-001.txt.
Pages whose text is much sparser than is usual for their document (usually
scanned tables), and pages of interest that carry a large embedded image (a
table pasted in as a picture), are also rendered to
<out>/pages/<doc_id>/page-NNN.png and listed in "rendered_pages".
Each CSV, TSV and XLSX document also gets <out>/summaries/<doc_id>.json: per table (an XLSX sheet counts as one) the
columns with their non-null and distinct counts, the row count, the candidate key columns (every row non-null and
distinct), and, for each column name that another file's table shares, the join cardinality (one_to_one, one_to_many,
many_to_one, many_to_many, from the uniqueness of the non-null values on each side), how many values they share and
the rows an inner join would give (keyed: unique on at least one side). The first row of a table is its header. Many-to-many joins fan out; the summary
only reports them.
Writes <out>/manifest.json and prints its SHA-256. The packet is meant to be
read without network access. Exit codes: 0 written, 2 missing or malformed input.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import html
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

FIELDS = ("title", "publisher", "year", "url", "rights", "collected_by", "relevance", "pages_of_interest")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pdf_pages(path: Path) -> list[str]:
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True)
    pages = out.stdout.split("\f") if out.returncode == 0 else []
    return pages[:-1] if pages and not pages[-1].strip() else pages


def image_pages(path: Path) -> set[int]:
    """Pages with an embedded image of at least 300 by 150 pixels, such as a table pasted in as a picture."""
    out = subprocess.run(["pdfimages", "-list", str(path)], capture_output=True, text=True)
    pages = set()
    for line in out.stdout.splitlines()[2:]:
        f = line.split()
        if len(f) > 4 and f[0].isdigit() and f[3].isdigit() and f[4].isdigit() \
                and int(f[3]) >= 300 and int(f[4]) >= 150:
            pages.add(int(f[0]))
    return pages


XL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def column(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n


def xlsx_sheets(path: Path) -> list[tuple[str, list[list[str]]]]:
    """Each sheet's name and rows, with shared strings resolved and empty cells kept in place (a row is only as long
    as its last cell). Dates stay as Excel serial numbers."""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(XL + "si"):
                shared.append("".join(t.text or "" for t in si.iter(XL + "t")))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        sheets = []
        for sheet in ET.fromstring(z.read("xl/workbook.xml")).iter(XL + "sheet"):
            target = rels[sheet.get(REL_ID)].lstrip("/")
            rows: list[list[str]] = []
            with z.open(target if target.startswith("xl/") else "xl/" + target) as f:
                for _, row in ET.iterparse(f):
                    if row.tag != XL + "row":
                        continue
                    cells: list[str] = []
                    for c in row.iter(XL + "c"):
                        v = c.find(XL + "v")
                        if c.get("t") == "s" and v is not None:
                            value = shared[int(v.text)]
                        elif c.get("t") == "inlineStr":
                            value = "".join(t.text or "" for t in c.iter(XL + "t"))
                        else:
                            value = v.text if v is not None and v.text else ""
                        at = column(c.get("r", "")) - 1 if c.get("r") else len(cells)
                        cells.extend([""] * (at - len(cells)))
                        cells.append(value)
                    rows.append(cells)
                    row.clear()
            sheets.append((sheet.get("name"), rows))
    return sheets


def xlsx_text(path: Path) -> str:
    """Each sheet as a "# sheet: NAME" line, then one tab-separated line per row."""
    lines = []
    for name, rows in xlsx_sheets(path):
        lines.append(f"# sheet: {name}")
        lines.extend("\t".join(cells) for cells in rows)
    return "\n".join(lines) + "\n"


def other_text(path: Path) -> str:
    """A non-PDF document as one page of text: XLSX by sheet and row, HTML without tags, anything else
    (CSV, TXT) as it is."""
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return xlsx_text(path)
    text = path.read_text(errors="replace")
    if suffix in (".html", ".htm"):
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", text)))
    return text


def render(path: Path, page: int, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    stem = dest.with_suffix("")
    subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-r", "110", "-png", "-singlefile",
                    str(path), str(stem)], capture_output=True)


TABLE_SUFFIXES = (".csv", ".tsv", ".xlsx")


def read_tables(path: Path) -> list[tuple[str, list[list[str]]]]:
    """A document's tables as (name, rows): one per XLSX sheet, or the whole of a CSV or TSV file (tab-separated
    when its first line has more tabs than commas)."""
    if path.suffix.lower() == ".xlsx":
        return xlsx_sheets(path)
    text = path.read_text(errors="replace")
    first = text.split("\n", 1)[0]
    csv.field_size_limit(2**31 - 1)
    delimiter = "\t" if first.count("\t") > first.count(",") else ","
    return [("", list(csv.reader(text.splitlines(), delimiter=delimiter)))]


def normal(value: str) -> str:
    """A cell for comparing across files: trimmed, and a whole number written without a decimal part ("2019.0")."""
    v = value.strip()
    try:
        x = float(v)
    except ValueError:
        return v
    return str(int(x)) if math.isfinite(x) and x == int(x) and abs(x) < 1e15 else v


def table_columns(rows: list[list[str]]) -> tuple[list[str], list[list[str]], int]:
    """Header names (blank ones become colN, repeats get _2, _3), the normalised values of each column, and the
    number of data rows; rows that are entirely empty are not data."""
    header = rows[0] if rows else []
    data = [r for r in rows[1:] if any(c.strip() for c in r)]
    names: list[str] = []
    for i, h in enumerate(header):
        name = base = h.strip() or f"col{i + 1}"
        k = 2
        while name in names:
            name, k = f"{base}_{k}", k + 1
        names.append(name)
    return names, [[normal(r[i]) if i < len(r) else "" for r in data] for i in range(len(names))], len(data)


def cardinality(left_unique: bool, right_unique: bool) -> str:
    return {(True, True): "one_to_one", (True, False): "one_to_many", (False, True): "many_to_one",
            (False, False): "many_to_many"}[(left_unique, right_unique)]


def join_stats(left: list[str], right: list[str]) -> dict:
    a, b = Counter(v for v in left if v), Counter(v for v in right if v)
    shared = a.keys() & b.keys()
    lu, ru = all(n == 1 for n in a.values()), all(n == 1 for n in b.values())
    return {"cardinality": cardinality(lu, ru), "left_unique": lu, "right_unique": ru,
            "left_distinct": len(a), "right_distinct": len(b), "shared_values": len(shared),
            "inner_join_rows": sum(a[v] * b[v] for v in shared), "keyed": lu or ru, "fan_out": not lu and not ru}


def summaries(out: Path, docs: list[dict]) -> None:
    """Write summaries/<doc_id>.json for every CSV, TSV and XLSX document (see the module note)."""
    tables = []
    for d in docs:
        path = out / d["file"]
        if path.suffix.lower() in TABLE_SUFFIXES:
            for name, rows in read_tables(path):
                names, columns, n = table_columns(rows)
                tables.append({"doc_id": d["doc_id"], "table": name, "names": names, "columns": columns, "rows": n})
    shutil.rmtree(out / "summaries", ignore_errors=True)  # derived output: no stale documents from an earlier build
    by_doc: dict[str, list[dict]] = {}
    for t in tables:
        info = []
        for name, values in zip(t["names"], t["columns"]):
            non_null = [v for v in values if v]
            info.append({"name": name, "non_null": len(non_null), "distinct": len(set(non_null))})
        joins = []
        for o in tables:
            if o["doc_id"] == t["doc_id"]:
                continue
            theirs = {n.lower(): i for i, n in enumerate(o["names"])}
            for i, name in enumerate(t["names"]):
                if name.lower() in theirs:
                    joins.append({"column": name, "other_column": o["names"][theirs[name.lower()]],
                                  "other_doc_id": o["doc_id"], "other_table": o["table"],
                                  **join_stats(t["columns"][i], o["columns"][theirs[name.lower()]])})
        by_doc.setdefault(t["doc_id"], []).append(
            {"table": t["table"], "rows": t["rows"], "columns": info,
             "candidate_keys": [c["name"] for c in info if t["rows"] and c["non_null"] == c["distinct"] == t["rows"]],
             "joins": joins})
    for doc_id, doc_tables in by_doc.items():
        (out / "summaries").mkdir(exist_ok=True)
        (out / "summaries" / f"{doc_id}.json").write_text(
            json.dumps({"doc_id": doc_id, "tables": doc_tables}, indent=1, ensure_ascii=False))
    for d in docs:
        if d["doc_id"] in by_doc:
            d["summary"] = f"summaries/{d['doc_id']}.json"


def build(manifests: list[Path], out: Path) -> dict:
    merged: dict[str, dict] = {}
    for m in manifests:
        base = m.parent
        for doc in json.loads(m.read_text()):
            src = (base / doc["file"]).resolve()
            digest = sha256(src)
            entry = merged.setdefault(digest, {"sha256": digest, "found_by": [], "src": src})
            entry["found_by"].append(m.parent.name)
            for f in FIELDS:
                if doc.get(f) and not entry.get(f):
                    entry[f] = doc[f]
    docs = sorted(merged.values(), key=lambda d: (str(d.get("publisher", "")), str(d.get("year", "")),
                                                   str(d.get("title", ""))))
    (out / "docs").mkdir(parents=True, exist_ok=True)
    for i, d in enumerate(docs, 1):
        d["doc_id"] = f"D{i:02d}"
        src = d.pop("src")
        dest = out / "docs" / f"{d['doc_id']}{src.suffix.lower()}"
        shutil.copyfile(src, dest)
        d["file"] = str(dest.relative_to(out))
        if src.suffix.lower() == ".pdf":
            pages = pdf_pages(dest)
            usual = sorted(len(p) for p in pages)[len(pages) // 2] if pages else 0
            sparse, rendered = [], []
            pictured = image_pages(dest) & set(d.get("pages_of_interest") or [])
            for n, text in enumerate(pages, 1):
                tdir = out / "text" / d["doc_id"]
                tdir.mkdir(parents=True, exist_ok=True)
                (tdir / f"page-{n:03d}.txt").write_text(text)
                if len(text.strip()) < 0.25 * max(usual, 400):
                    sparse.append(n)
                if n in sparse or n in pictured:
                    render(dest, n, out / "pages" / d["doc_id"] / f"page-{n:03d}.png")
                    rendered.append(n)
            d["n_pages"] = len(pages)
            d["image_only_pages"] = sparse
            d["rendered_pages"] = rendered
        else:
            tdir = out / "text" / d["doc_id"]
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "page-001.txt").write_text(other_text(dest))
            d["n_pages"], d["image_only_pages"] = 1, []
        d["found_by"] = sorted(set(d["found_by"]))
    summaries(out, docs)
    manifest = {"documents": docs}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
    return manifest


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("out", type=Path, help="packet folder for one case")
    p.add_argument("manifests", type=Path, nargs="+", help="librarian manifest files")
    a = p.parse_args(argv)
    try:
        build(a.manifests, a.out)
    except (OSError, json.JSONDecodeError, KeyError) as e:
        print(f"input error: {e}", file=sys.stderr)
        return 2
    print(sha256(a.out / "manifest.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
