#!/usr/bin/env python3
"""Orchestrate one blind-loop round: seal files, show progress, write report tables, harvest catalogues.

seal ROUND LABEL PATH...: append "## LABEL <local time and zone>" and one "sha256  path" line per file to
ROUND/seals.md. A path is written relative to ROUND (a folder seals every file under it, in sorted order).

status ROUND: list the procedure steps of protocol section 3. For each step, show how many of its expected
files exist and how many are sealed. A file is sealed when its current SHA-256 appears in seals.md; a file
whose path was sealed under a different hash is reported as changed since it was sealed.

report ROUND: write ROUND/coordinator/report-tables.md from coordinator/score.json, coordinator/citation-check/*.json,
the pool items with their keys (natural versus control item lengths) and an optional coordinator/usage.json
({"roles": [{"role", "model", "tokens", "quota_units", "minutes_work", "minutes_wait"}]}). Numbers only, each with
its denominator; predictions and prose are written by hand. --out writes the tables elsewhere (a smoke check on a
sealed round).

harvest-ckan BASE_URL QUERY OUT.json: page through a CKAN api/3/action/package_search (rows=100) and write a flat
list of records: id, name, title, doi, license_id, organization, metadata_modified, temporal and spatial extras,
and resources [{name, format, url}].

Exit codes: 0 done, 2 missing or malformed input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request

SEAL_LINE = re.compile(r"^([0-9a-f]{64})  (.+)$")

# Protocol section 3: (step, patterns of the files it should leave in the round folder).
STEPS = [
    ("1. Seal the design, briefs, predictions, tools and G2 targets",
     ["protocol/*.md", "coordinator/g2-targets.json"]),
    ("2. Harvest, draw, seal the draw and the case files",
     ["frame/draw.json", "cases/*/case.md", "cases/*/frame-entry.json"]),
    ("3. Gap searches and frozen packets", ["librarians/*/*.json", "packet/*/manifest.json"]),
    ("4. Mappers and pre-keys", ["mappers/*/*/claims.json", "grading/*/*.prekey.json"]),
    ("5. Controls from the bank", ["coordinator/controls/*.json"]),
    ("6. Pools and keys", ["pool/*/items.json", "pool/*/fitness.json", "coordinator/keys/*.key.json"]),
    ("7. Labels, scores, citation checks, G2, G7 and report tables",
     ["grading/*/*.labels.json", "coordinator/score.json", "coordinator/citation-check/*.json",
      "coordinator/g2.json", "coordinator/g7.json", "coordinator/report-tables.md"]),
    ("8. Review: report, retrospective, signature", ["REPORT.md", "RETROSPECTIVE.md"]),
    ("9. Ideas register", []),
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def expand(round_dir: Path, paths: list[Path]) -> list[Path]:
    files = []
    for p in paths:
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.is_file())
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(p)
    return files


def seal(round_dir: Path, label: str, paths: list[Path]) -> list[str]:
    """Append one seal section to seals.md and return the lines written."""
    files = expand(round_dir, paths)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S %Z")
    lines = [f"## {label} {stamp}", *(f"{sha256(f)}  {os.path.relpath(f, round_dir)}" for f in files)]
    seals = round_dir / "seals.md"
    existing = seals.read_text() if seals.exists() else ""
    gap = "" if not existing else "\n" if existing.endswith("\n") else "\n\n"
    seals.write_text(existing + gap + "\n".join(lines) + "\n")
    return lines


def sealed_hashes(round_dir: Path) -> dict[str, set[str]]:
    """Every sealed hash in seals.md, with the paths it was sealed under."""
    seals = round_dir / "seals.md"
    out: dict[str, set[str]] = {}
    for line in seals.read_text().splitlines() if seals.exists() else []:
        m = SEAL_LINE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add(m.group(2))
    return out


def status(round_dir: Path) -> list[dict]:
    sealed = sealed_hashes(round_dir)
    sealed_paths = {p for paths in sealed.values() for p in paths}
    steps = []
    for title, patterns in STEPS:
        rows = []
        for pattern in patterns:
            files = sorted(f for f in round_dir.glob(pattern) if f.is_file())
            state = {"sealed": [], "changed": [], "unsealed": []}
            for f in files:
                rel, digest = os.path.relpath(f, round_dir), sha256(f)
                state["sealed" if digest in sealed else "changed" if rel in sealed_paths else "unsealed"].append(rel)
            rows.append({"pattern": pattern, "files": len(files), **state})
        steps.append({"step": title, "patterns": rows})
    return steps


def step_state(step: dict) -> str:
    rows = step["patterns"]
    if not rows:
        return "recorded by hand"
    files, sealed = sum(r["files"] for r in rows), sum(len(r["sealed"]) for r in rows)
    if not files:
        return "not started"
    return "sealed" if sealed == files and all(r["files"] for r in rows) else "partly sealed" if sealed else "unsealed"


def render_status(steps: list[dict]) -> str:
    lines = []
    for step in steps:
        lines.append(f"{step['step']}: {step_state(step)}")
        for r in step["patterns"]:
            note = f", {len(r['changed'])} changed since sealed" if r["changed"] else ""
            lines.append(f"  {r['pattern']}: {r['files']} files, {len(r['sealed'])} sealed{note}")
            lines += [f"    changed: {p}" for p in r["changed"]]
    return "\n".join(lines)


def frac(d: dict | None) -> str:
    """A {n, of, rate} count as 'n of N (rate)'."""
    if not d or d.get("of") is None:
        return "n/a"
    return f"{d['n']} of {d['of']}" + (f" ({d['rate']:.3f})" if d.get("rate") is not None else "")


def num(x, digits: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def table(header: list[str], rows: list[list]) -> list[str]:
    cells = lambda r: "| " + " | ".join(str(c) for c in r) + " |"
    return [cells(header), cells(["---"] * len(header)), *(cells(r) for r in rows), ""]


def family(model: str) -> str:
    return model.split("/", 1)[0].replace("antigravity", "google")


def quartiles(lengths: list[int]) -> list[float] | None:
    return statistics.quantiles(lengths, n=4, method="exclusive") if len(lengths) >= 2 else None


def item_lengths(round_dir: Path) -> dict[str, list[int]]:
    """Statement lengths in characters, natural versus control (planted) items, from the pools and their keys."""
    out: dict[str, list[int]] = {"natural": [], "control": []}
    for kp in sorted((round_dir / "coordinator/keys").glob("*.key.json")):
        key = json.loads(kp.read_text())
        items = json.loads((round_dir / "pool" / key["case_id"] / "items.json").read_text())["items"]
        for it in items:
            planted = key["items"][it["item_id"]]["source"] == "planted"
            out["control" if planted else "natural"].append(len(it.get("statement") or ""))
    return out


def citation_totals(round_dir: Path) -> dict[str, dict[str, dict[str, int]]]:
    """Quote and value statuses summed over the citation-check files, per mapper folder and in all."""
    out: dict[str, dict[str, dict[str, int]]] = {}
    for p in sorted((round_dir / "coordinator/citation-check").glob("*.json")):
        c = json.loads(p.read_text())
        parts = Path(c["folder"]).parts
        mapper = parts[-2] if len(parts) >= 2 else p.stem
        for scope in (mapper, "all"):
            for kind in ("quotes", "values"):
                bucket = out.setdefault(scope, {"quotes": {}, "values": {}})[kind]
                for status_, n in c.get(kind, {}).items():
                    bucket[status_] = bucket.get(status_, 0) + n
    return out


def citation_rows(totals: dict[str, dict[str, dict[str, int]]], kind: str) -> tuple[list[str], list[list]]:
    columns = sorted({s for t in totals.values() for s in t[kind]}, key=lambda s: (s != "exact_on_page", s))
    rows = [[scope, sum(t[kind].values()), *(t[kind].get(s, 0) for s in columns)]
            for scope, t in sorted(totals.items(), key=lambda kv: (kv[0] == "all", kv[0]))]
    return ["Mapper folder", "Total", *columns], rows


def usage_tables(usage: dict) -> list[str]:
    roles = usage.get("roles", [])
    keys = ("tokens", "quota_units", "minutes_work", "minutes_wait")
    total = lambda rs, k: sum(r.get(k) or 0 for r in rs)
    rows = [[r.get("role"), r.get("model"), *(r.get(k) if r.get(k) is not None else "n/a" for k in keys)] for r in roles]
    rows.append(["All roles", "", *(total(roles, k) for k in keys)])
    lines = table(["Role", "Model", "Tokens", "Quota units", "Minutes work", "Minutes wait"], rows)
    grand = total(roles, "tokens")
    share = lambda n: f"{n} of {grand} ({n / grand:.3f})" if grand else "n/a"
    by_family = []
    for f in sorted({family(r.get("model") or "") for r in roles}):
        rs = [r for r in roles if family(r.get("model") or "") == f]
        by_family.append([f, share(total(rs, "tokens")), total(rs, "quota_units"), total(rs, "minutes_work"),
                          total(rs, "minutes_wait")])
    return lines + ["By family", ""] + table(
        ["Family", "Tokens (share of all roles)", "Quota units", "Minutes work", "Minutes wait"], by_family)


def estimate_lines(score: dict) -> list[str]:
    """Stated estimates against the pre-keys, and the graders' estimate grades, when the score has them."""
    lines: list[str] = []
    evp = score.get("estimates_vs_prekey")
    if evp:
        facets = sorted({f for m in evp.values() for f in m.get("facets", {})})
        tol = ", ".join(sorted({str(v.get("tolerance")) for v in evp.values()}))
        lines += [f"## Stated estimates against the pre-keys (relative value tolerance {tol})", ""]
        lines += table(["Mapper", "Pairs", "Unfit agreement", "Value agreement", "Value and structured facets", *facets],
                       [[m, v.get("pairs"), frac(v.get("unfit")), frac(v.get("value")), frac(v.get("facets_and_value")),
                         *(frac(v.get("facets", {}).get(f)) for f in facets)] for m, v in sorted(evp.items())])
    grades = score.get("estimate_grades")
    if grades:
        lines += ["## Estimate grades", ""]
        lines += table(["Mapper", "Estimates graded", "Majority defensible", "Any grader incorrect"],
                       [[m, g.get("decisions"), frac(g.get("defensible")), frac(g.get("incorrect"))]
                        for m, g in sorted(grades.items())])
    return lines


def report_tables(round_dir: Path) -> str:
    score = json.loads((round_dir / "coordinator/score.json").read_text())
    usage_path = round_dir / "coordinator/usage.json"
    L: list[str] = [f"# Report tables: {round_dir.name}", "",
                    "Numbers only, from `coordinator/score.json`, `coordinator/citation-check/`, the pools with their "
                    "keys and `coordinator/usage.json`. Predictions and prose are written by hand.", ""]
    a = score["agreement_natural"]
    L += ["## Graders on natural items", ""]
    L += table(["Items", "Fleiss kappa", "Raw agreement", "AC1", "Specific agreement on not true"],
               [[a["items"], num(a.get("fleiss_kappa")), num(a.get("raw_agreement")), num(a.get("ac1")),
                 num(a.get("specific_agreement_not_true"))]])
    flags = a.get("flagged_by_at_least", {})
    L += [f"Flagged by at least k graders, of {a['items']} items: " + ", ".join(f"k={k}: {n}" for k, n in flags.items()), ""]
    L += table(["Case", "Items", "Fleiss kappa", "Raw agreement", "Specific agreement on not true", "Flagged by at least 1, 2, 3"],
               [[c, v["items"], num(v.get("fleiss_kappa")), num(v.get("raw_agreement")),
                 num(v.get("specific_agreement_not_true")), ", ".join(str(n) for n in v.get("flagged_by_at_least", {}).values())]
                for c, v in score["agreement_natural_by_case"].items()])
    L += ["Leniency on contested items (mean verdict minus the others', with the number of items)", ""]
    L += table(["Grader", "Same family", "Other family"],
               [[g, f"{num(v['same_family']['mean'], 2)} (n={v['same_family']['items']})",
                 f"{num(v['other_family']['mean'], 2)} (n={v['other_family']['items']})"]
                for g, v in score["leniency_on_contested_items"].items()])
    L += ["## Controls (planted items, reported apart from natural items)", ""]
    L += table(["Grader", "Negatives caught", "Exact labels on negatives", "True items accepted"],
               [[g, frac(v["sensitivity"]), frac(v["exact_on_negatives"]), frac(v["specificity"])]
                for g, v in score["planted"].items()])
    L += table(["Mutation type", "Labels caught (all graders)"],
               [[m, frac(v)] for m, v in score["planted_by_mutation"].items()])
    lengths = item_lengths(round_dir)
    L += ["## Item lengths (characters)", ""]
    L += table(["Items", "N", "Q1", "Median", "Q3"],
               [[k, len(v), *(f"{x:.0f}" for x in (quartiles(v) or [float("nan")] * 3))] for k, v in lengths.items()])
    L += ["## Mappers (agreement with AI grader votes, not accuracy)", ""]
    L += table(["Mapper", "Items", "Majority true", "Majority false", "Majority unsupported", "No majority", "Overclaims",
                "Brier", "AUC, low p vs flag"],
               [[m, v["items"], frac(v["precision_majority_true"]), frac(v["majority_false"]),
                 frac(v["majority_unsupported"]), frac(v["no_majority"]), frac(v["overclaim"]), num(v["brier"]),
                 f"{num(v['p_vs_any_flag']['auc_low_p'])} ({v['p_vs_any_flag']['flagged']} flagged of {v['p_vs_any_flag']['of']})"]
                for m, v in score["mappers"].items()])
    L += ["Majority verdict by basis tag", ""]
    L += table(["Mapper", "Majority verdict", "Basis tag", "Items"],
               [[m, *k.split("|", 1), n] for m, v in score["mappers"].items() for k, n in v["majority_by_basis"].items()])
    L += ["## Fitness (v2 categories)", ""]
    fs = score["fitness_summary"]
    L += [f"Fitness grades: {fs['decisions']} decisions, {fs['unanimous_defensible']} unanimous defensible, "
          f"{fs['any_incorrect']} with at least one incorrect. Pre-key splits: {len(score['prekey_fitness_splits'])}.", ""]
    L += table(["Mapper", "Exact vs pre-key majority", "Usable or unfit vs pre-key majority"],
               [[m, frac(v["exact"]), frac(v["usable_or_unfit"])] for m, v in score["fitness_choice_vs_prekey_majority"].items()])
    L += estimate_lines(score)
    L += ["## Recall of pre-key facts", ""]
    mappers = sorted({m for v in score["prekey_recall"].values() for m in v})
    L += table(["Grader", *mappers], [[g, *(frac(v.get(m)) for m in mappers)] for g, v in score["prekey_recall"].items()])
    totals = citation_totals(round_dir)
    for kind in ("quotes", "values"):
        L += [f"## Citations, {kind} (scripted)", ""]
        header, rows = citation_rows(totals, kind)
        L += table(header, rows)
    routes = score["custodian_questions_by_route"]
    L += ["## Queues", "",
          f"Critical items contested or with a non-true majority: {len(score['scientist_queue'])}. "
          f"Audit sample of unanimous accepts: {len(score['audit_sample'])}. Custodian routes: {len(routes)}, with "
          f"{sum(len(c['questions']) for cells in routes.values() for c in cells)} questions.", ""]
    if usage_path.exists():
        L += ["## Cost and time", ""] + usage_tables(json.loads(usage_path.read_text()))
    return "\n".join(L).rstrip() + "\n"


def write_report(round_dir: Path, out: Path | None = None) -> Path:
    out = out or round_dir / "coordinator/report-tables.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report_tables(round_dir))
    return out


DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)


def find_doi(pkg: dict, extras: dict[str, str]) -> str | None:
    """A bare DOI from the package's own field, a 'doi' extra, or an identifier extra."""
    candidates = [pkg.get("doi"), *(v for k, v in extras.items() if "doi" in k.lower() or "identifier" in k.lower())]
    for c in candidates:
        m = DOI.search(str(c or ""))
        if m:
            return m.group(0).rstrip(".,;")
    return None


def ckan_record(pkg: dict) -> dict:
    extras = {e.get("key", ""): e.get("value", "") for e in pkg.get("extras") or [] if isinstance(e, dict)}
    org = pkg.get("organization") or {}
    return {"id": pkg.get("id"), "name": pkg.get("name"), "title": pkg.get("title"), "doi": find_doi(pkg, extras),
            "license_id": pkg.get("license_id"), "organization": org.get("title") or org.get("name"),
            "metadata_modified": pkg.get("metadata_modified"),
            "temporal": {k: v for k, v in extras.items() if "temporal" in k.lower()},
            "spatial": {k: v for k, v in extras.items() if "spatial" in k.lower()},
            "resources": [{"name": r.get("name"), "format": r.get("format"), "url": r.get("url")}
                          for r in pkg.get("resources") or []]}


def urlopen(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "smn-blind-loop-harvest"})
    return urllib.request.urlopen(request, timeout=60)


def harvest_ckan(base: str, query: str, opener=urlopen, rows: int = 100) -> list[dict]:
    """Every package matching the query, page by page, as flat records. opener(url) returns a readable context manager."""
    records, start = [], 0
    while True:
        params = urllib.parse.urlencode({"q": query, "rows": rows, "start": start})
        url = f"{base.rstrip('/')}/api/3/action/package_search?{params}"
        with opener(url) as resp:
            body = json.loads(resp.read())
        if not body.get("success"):
            raise ValueError(f"CKAN reported failure for {url}: {body.get('error')}")
        page = body["result"]["results"]
        records += [ckan_record(p) for p in page]
        start += len(page)
        if not page or start >= body["result"].get("count", 0):
            return records


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seal", help="append a seal section to ROUND/seals.md")
    s.add_argument("round_dir", type=Path)
    s.add_argument("label")
    s.add_argument("paths", type=Path, nargs="+")
    t = sub.add_parser("status", help="show each procedure step's files and whether they are sealed")
    t.add_argument("round_dir", type=Path)
    r = sub.add_parser("report", help="write the report tables for a scored round")
    r.add_argument("round_dir", type=Path)
    r.add_argument("--out", type=Path, help="write here instead of ROUND/coordinator/report-tables.md")
    h = sub.add_parser("harvest-ckan", help="list a CKAN catalogue's packages for a query")
    h.add_argument("base_url")
    h.add_argument("query")
    h.add_argument("out", type=Path)
    a = p.parse_args(argv)
    try:
        if a.cmd == "seal":
            print("\n".join(seal(a.round_dir, a.label, a.paths)))
        elif a.cmd == "status":
            print(render_status(status(a.round_dir)))
        elif a.cmd == "report":
            print(write_report(a.round_dir, a.out))
        else:
            records = harvest_ckan(a.base_url, a.query)
            a.out.write_text(json.dumps(records, indent=1, ensure_ascii=False))
            print(f"{len(records)} records written to {a.out}")
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as e:
        print(f"input error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
