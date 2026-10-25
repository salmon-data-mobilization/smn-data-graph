"""Exact SDK943 synthetic package → genuine SDK3f reader and local graph."""
import base64
import copy
from dataclasses import replace
import io
import json
from pathlib import Path
import socket
import zipfile

import pytest
import yaml

from salmongraph import _build, config, release, workbench
from salmongraph.executor import build_dataset_from_package
from salmongraph.io import det
from salmongraph.spec import load_spec, SpecError

FIXTURE = Path(__file__).parent / "fixtures/salmongraph/workbench-package-943.json"


def request():
    return {"schema": "workbench-local-tracer-request/1", "recipeId": workbench.RECIPE_ID,
            "sourceCsv": workbench.SOURCE_CSV, "package": json.loads(FIXTURE.read_bytes())}


def stage(tmp_path):
    raw, package = tmp_path / "raw", tmp_path / "package"
    raw.mkdir(); package.mkdir()
    (raw / "synthetic-ocean.csv").write_text(workbench.SOURCE_CSV)
    payloads, _, _ = workbench._request(request())
    for path, data in payloads.items():
        det.write_bytes(package / path, data, gzip=False)
    return raw, package, load_spec(workbench._RECIPE)


def tree(path):
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*") if p.is_file()}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    calls = []
    def fail(*args, **kwargs):
        calls.append(True)
        raise AssertionError("test must remain offline")
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, fail)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, fail)
    yield
    assert not calls


def test_exact_package_build_uses_no_writer_and_preserves_source(tmp_path, tiny_vocab, monkeypatch):
    raw, package, spec = stage(tmp_path)
    before = tree(tmp_path)
    def forbidden(*args, **kwargs):
        pytest.fail("package mode must never write/infer an SDK package")
    monkeypatch.setattr(_build, "_package", forbidden)
    built = build_dataset_from_package(spec, package, build_date="2026-10-25", vocab=tiny_vocab,
        raw_dir=raw, out_dir=tmp_path / "built", decisions_path=tmp_path / "absent-decisions.csv")
    assert tree(package) == tree(built.out_dir / "sdp")
    assert built.observations == 0 and built.shacl_conforms is True
    manifest = json.loads((built.out_dir / "manifest.json").read_bytes())
    assert manifest["review_decisions"] == {"status": "none_present"}
    assert manifest["publication_ready"] is False
    assert {k: v for k, v in tree(tmp_path).items() if not k.startswith("built/")} == before
    report = json.loads((built.out_dir / "report.json").read_bytes())
    assert report["checks"]["sdp"]["inference"]["performed"] is False


def test_real_private_chain_exact_export_and_cleanup(tmp_path, tiny_vocab, monkeypatch):
    monkeypatch.setattr(workbench.tempfile, "tempdir", str(tmp_path))
    result = workbench.run_request(request(), vocab=tiny_vocab)
    assert list(tmp_path.iterdir()) == []
    assert result["receipt"]["integrity"] == {"verified": True, "problems": []}
    assert result["receipt"]["reviewState"] == {"pending": 0, "decisionsApplied": False}
    assert result["receipt"]["readerRuntime"]["sourceCommit"] == workbench.READER_COMMIT
    assert result["receipt"]["packageCreation"]["engine"]["sourceCommit"] == workbench.CREATOR_COMMIT
    assert result["receipt"]["scientificApproval"] is False and result["receipt"]["publicationReady"] is False
    assert len(result["inspection"]["columns"]) == 4
    assert result["inspection"]["queries"]["hasObservations"]["result"]["boolean"] is False
    assert result["inspection"]["queries"]["hasIdentityLinks"]["result"]["boolean"] is False
    bundle = base64.b64decode(result["bundle"]["base64"], validate=True)
    assert len(bundle) == result["bundle"]["bytes"] and det.sha256_bytes(bundle) == result["bundle"]["sha256"]
    with zipfile.ZipFile(io.BytesIO(bundle)) as zipped:
        prefix = "private-release/sdp/synthetic-ocean-tracer/lexical-tracer-v1/"
        for item in request()["package"]["files"]:
            assert zipped.read(prefix + item["path"]) == item["content"].encode()
        manifest = json.loads(zipped.read("private-release/manifest.json"))
        assert manifest["public"] is False
        assert manifest["review_decisions"]["rows"] == 0 and manifest["review_decisions"]["applied"] is False
        assert not any("store/" in name for name in zipped.namelist())


@pytest.mark.parametrize("mutation", ["source", "recipe", "engine", "hash", "size", "duplicate", "traversal", "missing", "ids", "remote"])
def test_invalid_request_refuses_before_runtime(tmp_path, monkeypatch, mutation):
    value = request()
    if mutation == "source": value["sourceCsv"] += "x"
    elif mutation == "recipe": value["recipeId"] = "unknown"
    elif mutation == "engine": value["package"]["engine"]["sourceCommit"] = "0" * 40
    elif mutation == "hash": value["package"]["files"][0]["sha256"] = "0" * 64
    elif mutation == "size": value["package"]["files"][0]["bytes"] = True
    elif mutation == "duplicate": value["package"]["files"][-1] = value["package"]["files"][0]
    elif mutation == "traversal": value["package"]["files"][0]["path"] = "../outside"
    elif mutation == "missing": value["package"]["files"].pop()
    elif mutation == "ids": value["package"]["tableId"] = "other"
    elif mutation == "remote":
        item = next(f for f in value["package"]["files"] if f["path"] == "datapackage.json")
        doc = json.loads(item["content"]);doc["resources"][-1]["path"] = "https://example.invalid/a.csv"
        item["content"] = json.dumps(doc);data = item["content"].encode();item.update(bytes=len(data), sha256=det.sha256_bytes(data))
    monkeypatch.setattr(workbench, "_reader", lambda: pytest.fail("invalid input reached runtime"))
    with pytest.raises((ValueError, SpecError)):
        workbench.run_request(value)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("mutation", ["extra", "symlink", "metadata", "grid", "semantic"])
def test_package_mutations_refuse_without_partial_output(tmp_path, tiny_vocab, mutation):
    raw, package, spec = stage(tmp_path)
    if mutation == "extra": (package / "extra.txt").write_text("not allowed")
    elif mutation == "symlink": (package / "linked").symlink_to(raw / "synthetic-ocean.csv")
    elif mutation == "metadata":
        p = package / "metadata/dataset.csv";p.write_bytes(p.read_bytes().replace(b"Fictional ocean", b"Different ocean"))
    elif mutation == "grid":
        p = package / "data/encounters.csv";p.write_bytes(p.read_bytes().replace(b"001,2020", b"1,2020"))
    elif mutation == "semantic":
        p = package / "metadata/column_dictionary.csv";p.write_bytes(p.read_bytes().replace(b",attribute,string,", b",measure,number,"))
    with pytest.raises((ValueError, SpecError)):
        build_dataset_from_package(spec, package, build_date="2026-10-25", vocab=tiny_vocab,
            raw_dir=raw, out_dir=tmp_path / "built", decisions_path=tmp_path / "absent")
    assert not (tmp_path / "built").exists()
    assert not list(tmp_path.glob(".salmongraph-build-*"))


def test_nonlexical_spec_refused_before_reading_package(tmp_path, tiny_vocab):
    raw, package, spec = stage(tmp_path)
    columns = [dict(c) for c in spec.tables[0]["columns"]];columns[0]["role"] = "identifier"
    spec = replace(spec, tables=({**spec.tables[0], "columns": columns},))
    with pytest.raises(SpecError, match="only unmarked lexical"):
        build_dataset_from_package(spec, package, build_date="2026-10-25", vocab=tiny_vocab, raw_dir=raw, out_dir=tmp_path / "built")


def test_runtime_refusal_and_midrun_failure_cleanup(tmp_path, tiny_vocab, monkeypatch):
    monkeypatch.setattr(workbench.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(workbench.release, "build_release", lambda *a, **k: (_ for _ in ()).throw(ValueError("injected failure")))
    with pytest.raises(ValueError, match="injected failure"):
        workbench.run_request(request(), vocab=tiny_vocab)
    assert list(tmp_path.iterdir()) == []


def test_swallowed_network_attempt_is_refused():
    with pytest.raises(ValueError, match="component attempted"):
        with workbench._offline():
            try: socket.gethostbyname("example.invalid")
            except ValueError: pass


def test_external_package_drift_preserves_prior_output(tmp_path, tiny_vocab, monkeypatch):
    raw, package, spec = stage(tmp_path)
    out = tmp_path / "built"
    kwargs = dict(build_date="2026-10-25", vocab=tiny_vocab, raw_dir=raw, out_dir=out,
                  decisions_path=tmp_path / "none")
    build_dataset_from_package(spec, package, **kwargs)
    before = tree(out)
    from salmongraph import _compile
    original = _compile.compile_dataset_graph
    def change(*args, **options):
        result = original(*args, **options)
        p = package / "metadata/tables.csv"
        p.write_bytes(p.read_bytes() + b"\n")
        return result
    monkeypatch.setattr(_compile, "compile_dataset_graph", change)
    with pytest.raises(SpecError, match="supplied SDP bytes changed"):
        build_dataset_from_package(spec, package, **kwargs)
    assert tree(out) == before


def test_wrong_installed_sdk_provenance_refuses(monkeypatch):
    class Other:
        def read_text(self, name):
            return json.dumps({"vcs_info": {"commit_id": workbench.CREATOR_COMMIT}})
    monkeypatch.setattr(workbench.importlib.metadata, "distribution", lambda name: Other())
    with pytest.raises(ValueError, match="provenance differs"):
        workbench._reader()


def test_fixed_launcher_actual_json_protocol_and_duplicate_key_refusal(tmp_path):
    import os
    import subprocess
    import sys
    from conftest import tiny_sources
    envelope = tmp_path / "private-envelope"
    envelope.mkdir(mode=0o700)
    env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(envelope), "SALMONGRAPH_OFFLINE": "1",
           "METASALMONPY_SDP_SCHEMA_SOURCE": "vendored"}
    env.update({"SALMONGRAPH_" + s.key.upper() + "_TTL": str(s.path) for s in tiny_sources()})
    command = [sys.executable, "-I", "-B", str(Path(__file__).resolve().parents[1] / "scripts/workbench_tracer.py")]
    process = subprocess.run(command, input=json.dumps(request()), text=True, capture_output=True, env=env, timeout=30)
    assert process.returncode == 0 and process.stderr == ""
    result = json.loads(process.stdout)
    assert result["schema"] == "workbench-local-tracer-result/1"
    assert result["receipt"]["network"]["selectedPythonHookAttempts"] == 0
    assert list(envelope.iterdir()) == []
    process = subprocess.run(command, input='{"schema":1,"schema":2}', text=True, capture_output=True, env=env, timeout=30)
    assert process.returncode == 1 and process.stderr == ""
    assert json.loads(process.stdout)["schema"] == "workbench-local-tracer-error/1"
    assert list(envelope.iterdir()) == []
