"""The run ledger (ADR-0001 D12) with the E12 changes: per-run records, derived CSV, honest measures."""

from __future__ import annotations

import json
import socket
from dataclasses import replace
from pathlib import Path

import pytest

from salmongraph import ledger
from salmongraph.io import det

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs" / "20261023T015335Z-psf-nuseds-cleaned" / "run.json"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("run ledger tests must be offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def row(run_id="20261024T000000Z-fixture", dataset="fixture-dataset", **fields):
    base = dict(run_id=run_id, dataset=dataset, dataset_version="v1", date="2026-10-24", model="fixture-model",
                tool_versions="metasalmonpy=0.6.0;salmongraph=0.1.0", agent_cost_usd=1.25, agent_wall_minutes=3.0)
    base.update(fields)
    return ledger.LedgerRow(**base)


def test_wall_time_and_cost_come_from_timestamps_and_every_model_not_the_last_segment():
    run = json.loads(RUN.read_text())
    result = ledger.row_from_run(run, dataset_version="2026-02-20", tool_versions="metasalmonpy=0.6.0",
                                 method="bespoke", breakages_toolkit=2, notes="fixture use of a recorded run")
    assert run["duration_s"] == 24                                     # the misleading SDK field
    assert result.agent_wall_minutes == pytest.approx(34.5789, abs=1e-3)
    assert result.agent_cost_usd == pytest.approx(sum(m["costUSD"] for m in run["model_usage"].values()))
    assert result.agent_cost_usd > run["model_usage"]["claude-opus-5-5"]["costUSD"]
    assert (result.date, result.cost_basis, result.method, result.run_group) == ("2026-10-23", "list", "bespoke", "corpus")
    assert (result.started_utc, result.ended_utc) == (run["started_utc"], run["ended_utc"])
    for missing in ("started_utc", "model_usage"):
        with pytest.raises(ValueError):
            ledger.row_from_run({k: v for k, v in run.items() if k != missing}, dataset_version="v",
                                tool_versions="a=1")
    with pytest.raises(ValueError, match="unknown"):
        ledger.row_from_run(run, dataset_version="v", tool_versions="a=1", agent_cost_usd=0)


def test_each_run_writes_its_own_record_and_the_csv_is_derived(tmp_path):
    path = tmp_path / "runs" / "ledger.csv"
    second, first = row(run_id="20261025T000000Z-b"), row(run_id="20261024T000000Z-a", run_group="probe",
                                                         cost_basis="subscription", notes='quoted, "text"')
    ledger.append_run(second, path)
    ledger.append_run(first, path)
    assert ledger.read_ledger(path) == [first, second]                 # sorted, not append order
    assert ledger.record_path(first.run_id, first.dataset, path.parent).exists()
    data = path.read_bytes()
    assert data == det.csv_bytes(ledger.LEDGER_COLUMNS, [ledger._values(first), ledger._values(second)])
    ledger.compile_ledger(path.parent, path)
    assert path.read_bytes() == data                                   # same records, same bytes
    with pytest.raises(ValueError, match="duplicate"):
        ledger.append_run(replace(second, notes="rerun"), path)
    assert ledger.read_ledger(path) == [first, second]


def test_parallel_runs_write_disjoint_records(tmp_path):
    runs = tmp_path / "runs"
    a = ledger.write_run_record(row(run_id="run-a", dataset="one"), runs)
    b = ledger.write_run_record(row(run_id="run-b", dataset="one"), runs)
    c = ledger.write_run_record(row(run_id="run-a", dataset="two"), runs)
    assert len({a, b, c}) == 3 and not (runs / "ledger.csv").exists()
    assert [(r.run_id, r.dataset) for r in ledger.read_run_records(runs)] == [("run-a", "one"), ("run-a", "two"),
                                                                             ("run-b", "one")]


def test_a_hand_edited_ledger_or_record_is_refused_not_overwritten(tmp_path):
    path = tmp_path / "runs" / "ledger.csv"
    ledger.append_run(row(), path)
    path.write_text(path.read_text().replace("fixture-model", "other-model"))
    with pytest.raises(ValueError, match="disagrees"):
        ledger.append_run(row(run_id="another-run"), path)
    record = ledger.record_path("another-run", "fixture-dataset", path.parent)
    assert not record.exists()
    good = ledger.record_path(row().run_id, row().dataset, path.parent)
    payload = json.loads(good.read_text())
    payload["row"]["run_id"] = "moved"
    good.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="does not match"):
        ledger.read_run_records(path.parent)


@pytest.mark.parametrize("fields", [
    {"run_id": "../escape"}, {"dataset": "Not A Slug"}, {"date": "24/10/2026"}, {"agent_cost_usd": -1.0},
    {"agent_wall_minutes": float("nan")}, {"breakages_toolkit": -1}, {"term_requests": True},
    {"run_group": "pilot"}, {"method": "magic"}, {"corpus_commit": "not-a-sha"}, {"tool_versions": "metasalmonpy"},
    {"started_utc": "2026-10-24T00:00:00Z"}, {"started_utc": "2026-10-24T00:00:00Z", "ended_utc": "2026-10-24T01:00:00Z"},
    {"model": " "},
])
def test_invalid_rows_are_refused(tmp_path, fields):
    with pytest.raises(ValueError):
        ledger.append_run(row(**fields), tmp_path / "runs" / "ledger.csv")
    assert not (tmp_path / "runs" / "ledger.csv").exists()


def test_timestamps_and_wall_minutes_must_agree(tmp_path):
    ok = row(started_utc="2026-10-24T00:00:00Z", ended_utc="2026-10-24T00:03:00Z", agent_wall_minutes=3.0)
    ledger.append_run(ok, tmp_path / "runs" / "ledger.csv")
    assert ledger.read_ledger(tmp_path / "runs" / "ledger.csv") == [ok]
    assert ledger.read_ledger(tmp_path / "missing.csv") == []
