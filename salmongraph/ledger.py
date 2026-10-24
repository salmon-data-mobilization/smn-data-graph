"""The run ledger: evidence for "describe once, integrate cheaply" (ADR-0001 D12).

One row per dataset per run, published with each release
(``dist/corpus-<version>/ledger.csv``). Unlike build outputs, the ledger
records wall time and cost: it is a log of what happened. Those values are
**inputs** (a run's recorded timestamps and usage), never read from the
clock here.

**No shared appends** (design review E12). Each row is first written as its
own JSON record, ``runs/<run_id>/ledger-<dataset>.json`` (committed), so
parallel runs never write the same file. ``runs/ledger.csv`` is derived from
those records, sorted by ``(run_id, dataset)``, and rewritten atomically:
:func:`compile_ledger` gives the same bytes from the same records, and
:func:`append_run` writes a record and recompiles. A ledger CSV row with no
record behind it is refused rather than dropped.

**Comparable measures** (E12). :func:`row_from_run` builds a row from a run's
``run.json``: wall minutes from ``started_utc``/``ended_utc`` (the SDK's
``duration_s`` covers only the last segment), cost from the sum of every
model's ``costUSD`` in ``model_usage`` (``usage`` covers only the last
segment), and ``cost_basis`` from the models' ``costBasis``. Rows also
record ``run_group`` (``corpus``, or ``probe`` for the subscription-era probe
runs, which are a separate series), ``method`` (``spec-executor``,
``bespoke`` or ``unknown``) and the commits of the corpus, the prompts and
metasalmonpy, so a row can be traced to the code that produced it.

Breakages are counted by kind: ``toolkit`` (a metasalmonpy / metasalmon
defect), ``vocabulary_gap`` (a needed term missing from smn, gcdfo or the PSC
CV), ``retrieval_miss`` (term search failed to find a term that exists, e.g.
``smn:EuropeanAgeNotation``), ``source_problem`` (the data or its
documentation). ``human_review_minutes`` can be summed from the
``review_minutes`` a reviewer records with each decision (``review.py``).

This module records; it does not define the comparison. Which runs are
compared, against which baseline, is an analysis decision to make before
collecting data (E12 d).
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import math
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Mapping

from .config import ROOT
from .io import det

__all__ = ["LEDGER_PATH", "LEDGER_COLUMNS", "RECORD_SCHEMA", "RUN_GROUPS", "METHODS", "LedgerRow",
           "append_run", "read_ledger", "write_run_record", "read_run_records", "compile_ledger",
           "record_path", "row_from_run"]

#: ``runs/ledger.csv`` at the repository root.
LEDGER_PATH = ROOT / "runs" / "ledger.csv"
LEDGER_COLUMNS = (
    "run_id", "dataset", "dataset_version", "date", "model", "tool_versions",
    "agent_cost_usd", "agent_wall_minutes", "human_review_minutes",
    "breakages_toolkit", "breakages_vocabulary_gap", "breakages_retrieval_miss",
    "breakages_source_problem", "term_requests", "discrepancies",
    "shacl_violations_first_build", "started_utc", "ended_utc", "cost_basis", "run_group",
    "method", "corpus_commit", "prompts_commit", "metasalmonpy_commit", "notes",
)
#: Schema tag of a per-run JSON record.
RECORD_SCHEMA = "salmongraph-run-ledger/1"
RUN_GROUPS = ("corpus", "probe")
METHODS = ("spec-executor", "bespoke", "unknown")

_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_SLUG = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
_TOKEN = re.compile(r"[a-z0-9]+(?:[-+][a-z0-9]+)*")
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})")
_FLOATS = ("agent_cost_usd", "agent_wall_minutes", "human_review_minutes")
_INTS = ("breakages_toolkit", "breakages_vocabulary_gap", "breakages_retrieval_miss",
         "breakages_source_problem", "term_requests", "discrepancies", "shacl_violations_first_build")
#: Wall minutes may differ from the recorded timestamps by rounding only.
_WALL_TOLERANCE = 0.01


@dataclass(frozen=True)
class LedgerRow:
    """One ledger row; fields match :data:`LEDGER_COLUMNS` (``tool_versions`` as ``name=version;...``)."""

    run_id: str
    dataset: str
    dataset_version: str
    date: str
    model: str
    tool_versions: str
    agent_cost_usd: float
    agent_wall_minutes: float
    human_review_minutes: float = 0.0
    breakages_toolkit: int = 0
    breakages_vocabulary_gap: int = 0
    breakages_retrieval_miss: int = 0
    breakages_source_problem: int = 0
    term_requests: int = 0
    discrepancies: int = 0
    shacl_violations_first_build: int = 0
    started_utc: str = ""
    ended_utc: str = ""
    cost_basis: str = "unknown"
    run_group: str = "corpus"
    method: str = "unknown"
    corpus_commit: str = ""
    prompts_commit: str = ""
    metasalmonpy_commit: str = ""
    notes: str = ""


def record_path(run_id: str, dataset: str, runs_dir: Path | None = None) -> Path:
    """``runs/<run_id>/ledger-<dataset>.json`` (``runs_dir`` defaults to ``LEDGER_PATH.parent``)."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ValueError(f"run_id must be a safe path segment, got {run_id!r}")
    if not isinstance(dataset, str) or not _SLUG.fullmatch(dataset):
        raise ValueError(f"dataset must be a lower-case kebab slug, got {dataset!r}")
    base = Path(runs_dir) if runs_dir is not None else LEDGER_PATH.parent
    return base / run_id / f"ledger-{dataset}.json"


def write_run_record(row: LedgerRow, runs_dir: Path | None = None) -> Path:
    """Write one row's JSON record; refuses an existing record for the same (run_id, dataset)."""
    row = _check(row)
    path = record_path(row.run_id, row.dataset, runs_dir)
    if path.exists():
        raise ValueError(f"ledger record for ({row.run_id!r}, {row.dataset!r}) already exists")
    det.write_json(path, {"schema": RECORD_SCHEMA, "row": asdict(row)})
    return path


def read_run_records(runs_dir: Path | None = None) -> list[LedgerRow]:
    """Every ``runs/*/ledger-*.json`` record, validated, sorted by ``(run_id, dataset)``."""
    base = Path(runs_dir) if runs_dir is not None else LEDGER_PATH.parent
    rows = []
    for path in sorted(base.glob("*/ledger-*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"), parse_constant=_refuse_constant)
        except (OSError, ValueError) as exc:
            raise ValueError(f"ledger record {path.name}: unreadable JSON") from exc
        if not isinstance(payload, dict) or set(payload) != {"schema", "row"} or payload["schema"] != RECORD_SCHEMA:
            raise ValueError(f"ledger record {path.parent.name}/{path.name}: unrecognized record format")
        data = payload["row"]
        names = {f.name for f in fields(LedgerRow)}
        if not isinstance(data, dict) or set(data) != names:
            raise ValueError(f"ledger record {path.parent.name}/{path.name}: fields must be exactly LEDGER_COLUMNS")
        row = _check(LedgerRow(**data))
        if record_path(row.run_id, row.dataset, base) != path:
            raise ValueError(f"ledger record {path.parent.name}/{path.name} does not match its run_id/dataset")
        rows.append(row)
    return sorted(rows, key=lambda r: (r.run_id, r.dataset))


def compile_ledger(runs_dir: Path | None = None, path: Path | None = None) -> Path:
    """Rewrite the ledger CSV from the per-run records (deterministic, atomic); returns its path."""
    base = Path(runs_dir) if runs_dir is not None else LEDGER_PATH.parent
    target = Path(path) if path is not None else base / LEDGER_PATH.name
    rows = read_run_records(base)
    return det.write_csv(target, LEDGER_COLUMNS, (_values(r) for r in rows))


def append_run(row: LedgerRow, path: Path = LEDGER_PATH) -> None:
    """Add one row: write its record beside the ledger, then recompile; refuses a duplicate (run_id, dataset).

    The records live in ``path.parent`` (``runs/``). An existing ledger whose
    rows differ from its records (hand-edited, or rows with no record) is
    refused, so a recompile never drops a row silently.
    """
    path = Path(path)
    base = path.parent
    row = _check(row)
    if path.exists() and read_ledger(path) != read_run_records(base):
        raise ValueError("ledger CSV disagrees with its per-run records; it is derived, not edited")
    if record_path(row.run_id, row.dataset, base).exists():
        raise ValueError(f"duplicate ledger row for ({row.run_id!r}, {row.dataset!r})")
    write_run_record(row, base)
    compile_ledger(base, path)


def read_ledger(path: Path = LEDGER_PATH) -> list[LedgerRow]:
    """All rows, in file order (``[]`` when the file does not exist)."""
    path = Path(path)
    if not path.exists():
        return []
    try:
        rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"), newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f"run ledger is not valid UTF-8 CSV: {exc}") from exc
    if not rows or tuple(rows[0]) != LEDGER_COLUMNS:
        raise ValueError("unrecognized run ledger header; expected ledger.LEDGER_COLUMNS")
    out = []
    for line, values in enumerate(rows[1:], start=2):
        if len(values) != len(LEDGER_COLUMNS):
            raise ValueError(f"run ledger row {line}: expected {len(LEDGER_COLUMNS)} fields")
        data = dict(zip(LEDGER_COLUMNS, values))
        try:
            for name in _FLOATS:
                data[name] = float(data[name])
            for name in _INTS:
                if not re.fullmatch(r"\d+", data[name]):
                    raise ValueError(f"{name} must be a non-negative integer")
                data[name] = int(data[name])
            out.append(_check(LedgerRow(**data)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"run ledger row {line}: {exc}") from exc
    return out


def row_from_run(run: Mapping, *, dataset_version: str, tool_versions: str, run_group: str = "corpus",
                 method: str = "unknown", corpus_commit: str = "", prompts_commit: str = "",
                 metasalmonpy_commit: str = "", **counts) -> LedgerRow:
    """A :class:`LedgerRow` from a run's ``run.json`` mapping (the agent harness's record).

    Uses ``run_id``, ``dataset``, ``model``, ``started_utc`` and ``ended_utc``
    and ``model_usage`` (every model's ``costUSD``, summed exactly, and its
    ``costBasis``). Breakage, term-request, discrepancy, SHACL and review
    counts and ``notes`` are keyword arguments. Refuses a run with no
    timestamps or no per-model cost rather than guessing.
    """
    for name in ("run_id", "dataset", "model", "started_utc", "ended_utc", "model_usage"):
        if name not in run:
            raise ValueError(f"run record lacks {name!r}")
    started, ended = _instant(run["started_utc"], "started_utc"), _instant(run["ended_utc"], "ended_utc")
    usage = run["model_usage"]
    if not isinstance(usage, Mapping) or not usage:
        raise ValueError("run record has no per-model usage; cost cannot be computed")
    costs, bases = [], set()
    for model in sorted(usage):
        entry = usage[model]
        cost = entry.get("costUSD") if isinstance(entry, Mapping) else None
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
            raise ValueError(f"model_usage[{model!r}] has no valid costUSD")
        costs.append(float(cost))
        basis = entry.get("costBasis")
        bases.add(str(basis).lower() if basis else "unknown")
    unknown = set(counts) - set(_INTS) - {"human_review_minutes", "notes"}
    if unknown:
        raise ValueError(f"unknown ledger fields: {sorted(unknown)}")
    return _check(LedgerRow(
        run_id=run["run_id"], dataset=run["dataset"], dataset_version=dataset_version,
        date=started.astimezone(_dt.timezone.utc).date().isoformat(),
        model=run["model"], tool_versions=tool_versions, agent_cost_usd=math.fsum(costs),
        agent_wall_minutes=(ended - started).total_seconds() / 60.0,
        started_utc=run["started_utc"], ended_utc=run["ended_utc"], cost_basis="+".join(sorted(bases)),
        run_group=run_group, method=method, corpus_commit=corpus_commit, prompts_commit=prompts_commit,
        metasalmonpy_commit=metasalmonpy_commit, **counts))


# --------------------------------------------------------------------------
# Validation and canonical text
# --------------------------------------------------------------------------

def _refuse_constant(value):
    raise ValueError(f"non-finite JSON number {value}")


def _instant(value, name):
    if not isinstance(value, str) or not _DATETIME.fullmatch(value):
        raise ValueError(f"{name} must be an ISO date-time with seconds and a zone, got {value!r}")
    return _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _check(row: LedgerRow) -> LedgerRow:
    if not isinstance(row, LedgerRow):
        raise ValueError("expected a ledger.LedgerRow")
    record_path(row.run_id, row.dataset)            # validates both names
    for name in ("dataset_version", "model", "tool_versions", "notes", "started_utc", "ended_utc",
                 "cost_basis", "run_group", "method", "corpus_commit", "prompts_commit", "metasalmonpy_commit"):
        if not isinstance(getattr(row, name), str):
            raise ValueError(f"{name} must be text")
    for name in ("dataset_version", "model"):
        if not getattr(row, name).strip():
            raise ValueError(f"{name} is required")
    if not _DATE.fullmatch(row.date):
        raise ValueError(f"date must be YYYY-MM-DD, got {row.date!r}")
    _dt.date.fromisoformat(row.date)
    for name in _FLOATS:
        value = getattr(row, name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be a finite, non-negative number")
    for name in _INTS:
        value = getattr(row, name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if bool(row.started_utc) != bool(row.ended_utc):
        raise ValueError("started_utc and ended_utc are recorded together")
    if row.started_utc:
        started, ended = _instant(row.started_utc, "started_utc"), _instant(row.ended_utc, "ended_utc")
        if ended < started:
            raise ValueError("ended_utc is before started_utc")
        if abs((ended - started).total_seconds() / 60.0 - row.agent_wall_minutes) > _WALL_TOLERANCE:
            raise ValueError("agent_wall_minutes disagrees with the recorded timestamps")
    if not _TOKEN.fullmatch(row.cost_basis):
        raise ValueError(f"cost_basis must be a lower-case token, got {row.cost_basis!r}")
    if row.run_group not in RUN_GROUPS:
        raise ValueError(f"run_group must be one of {RUN_GROUPS}")
    if row.method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    for name in ("corpus_commit", "prompts_commit", "metasalmonpy_commit"):
        value = getattr(row, name)
        if value and not _COMMIT.fullmatch(value):
            raise ValueError(f"{name} must be a lower-case hex commit id")
    if row.tool_versions and not all(re.fullmatch(r"[^=;\s]+=[^=;\s]+", item)
                                     for item in row.tool_versions.split(";")):
        raise ValueError("tool_versions must be name=version;name=version")
    return LedgerRow(**{f.name: (float(getattr(row, f.name)) if f.name in _FLOATS else getattr(row, f.name))
                        for f in fields(LedgerRow)})


def _number(value: float) -> str:
    return repr(float(value))


def _values(row: LedgerRow) -> list[str]:
    return [_number(getattr(row, c)) if c in _FLOATS else str(getattr(row, c)) for c in LEDGER_COLUMNS]
