#!/usr/bin/env python3
"""Orchestrate one blind-loop round: seal files, show progress, and (later subcommands) write report tables.

seal ROUND LABEL PATH...: append "## LABEL <local time and zone>" and one "sha256  path" line per file to
ROUND/seals.md. A path is written relative to ROUND (a folder seals every file under it, in sorted order).

status ROUND: list the procedure steps of protocol section 3. For each step, show how many of its expected
files exist and how many are sealed. A file is sealed when its current SHA-256 appears in seals.md; a file
whose path was sealed under a different hash is reported as changed since it was sealed.

Exit codes: 0 done, 2 missing or malformed input.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import sys
import time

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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seal", help="append a seal section to ROUND/seals.md")
    s.add_argument("round_dir", type=Path)
    s.add_argument("label")
    s.add_argument("paths", type=Path, nargs="+")
    t = sub.add_parser("status", help="show each procedure step's files and whether they are sealed")
    t.add_argument("round_dir", type=Path)
    a = p.parse_args(argv)
    try:
        if a.cmd == "seal":
            print("\n".join(seal(a.round_dir, a.label, a.paths)))
        else:
            print(render_status(status(a.round_dir)))
    except OSError as e:
        print(f"input error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
