"""Synthetic local CLI acceptance; no source builds, network or approval claims."""

from __future__ import annotations

import builtins
import gc
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import pyoxigraph as ox
import pytest

from salmongraph import __main__ as cli, config, iri, provenance, release
from salmongraph.graph import GraphBuilder, L, N
from salmongraph.serve import sparql_server


BASE = "https://example.invalid/cli/"


@pytest.fixture(autouse=True)
def offline_layout(monkeypatch):
    attempts = []

    def blocked(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("local CLI tests must not attempt network access")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                 "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, blocked)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, blocked)
    for name in (config.ENV_BASE, config.ENV_PROFILE_BASE, config.ENV_SDPV_NS):
        monkeypatch.delenv(name, raising=False)
    config.reset()
    yield
    config.reset()
    assert attempts == []


def snapshot(path):
    """Compare inventory, bytes, mode and mtime, excluding access-related times."""
    return {p.relative_to(path).as_posix(): (
        p.stat().st_mode, p.stat().st_size, p.stat().st_mtime_ns,
        hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
        for p in [path, *sorted(path.rglob("*"))]}


def make_release(root):
    root.mkdir()
    data = b"id,value\n001,NA\n"
    (root / "source.csv").write_bytes(data)
    manifest = {"files": [{"path": "source.csv", "bytes": len(data),
                           "sha256": hashlib.sha256(data).hexdigest()}]}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def query_file(path, text="ASK {}"):
    path.write_bytes(text.encode("utf-8"))
    return path


def failed(capsys, code, error_type):
    captured = capsys.readouterr()
    assert code != 0 and captured.out == ""
    result = json.loads(captured.err)
    assert result["ok"] is False and result["error_type"] == error_type
    assert result["error"] and "Traceback" not in captured.err
    return result


def test_verify_release_reports_actual_inventory_and_preserves_input(tmp_path, capsys):
    root = make_release(tmp_path / "release")
    before = snapshot(root)
    assert cli.main(["verify-release", str(root)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"command": "verify-release", "ok": True, "problems": []}
    assert snapshot(root) == before


def test_tampering_returns_the_actual_verifier_problems_with_nonzero_status(tmp_path, capsys):
    root = make_release(tmp_path / "release")
    (root / "source.csv").write_bytes(b"id,value\n002,NA\n")
    before = snapshot(root)
    expected = release.verify_release(root)
    assert expected and cli.main(["verify-release", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"command": "verify-release", "ok": False, "problems": expected}
    assert snapshot(root) == before


def test_missing_release_is_an_integrity_failure_and_creates_nothing(tmp_path, capsys):
    root = tmp_path / "missing"
    assert cli.main(["verify-release", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.err == "" and json.loads(captured.out)["problems"]
    assert not root.exists()


def test_verification_delegates_path_once_and_does_not_import_query(tmp_path, monkeypatch, capsys):
    seen = []
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        assert "sparql" not in name and name not in ("rdflib", "pyparsing")
        return original_import(name, *args, **kwargs)

    def verify(path):
        seen.append(path)
        return ["b: mismatch", "a: missing"]

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(release, "verify_release", verify)
    assert cli.main(["verify-release", str(tmp_path)]) == 1
    assert seen == [tmp_path]
    assert json.loads(capsys.readouterr().out)["problems"] == ["b: mismatch", "a: missing"]


@pytest.mark.parametrize("view", [None, "reviewed", "full"])
def test_query_delegates_exact_utf8_text_and_view_and_retains_native_results(tmp_path, monkeypatch, capsys, view):
    text = '# invented café\r\nSELECT ?value WHERE { BIND("café" AS ?value) }\r\n'
    file = query_file(tmp_path / "query.rq", text)
    before = file.read_bytes()
    result = {"head": {"vars": ["value"]}, "results": {"bindings": [
        {"value": {"type": "literal", "value": "café", "xml:lang": "fr"}}]}}
    seen = []

    def query(store, sparql, *, view):
        seen.append((store, sparql, view))
        return result

    monkeypatch.setattr(sparql_server, "query", query)
    args = ["query", str(tmp_path / "store"), "--query-file", str(file)]
    if view is not None:
        args += ["--view", view]
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert captured.err == "" and json.loads(captured.out) == result
    assert seen == [(tmp_path / "store", text, view or "reviewed")]
    assert file.read_bytes() == before


def test_unavailable_query_has_no_fallback_or_success_result(tmp_path, monkeypatch, capsys):
    file = query_file(tmp_path / "query.rq")
    seen = []

    def unavailable(*args, **kwargs):
        seen.append(True)
        raise NotImplementedError("local query is unavailable")

    monkeypatch.setattr(sparql_server, "query", unavailable)
    code = cli.main(["query", str(tmp_path), "--query-file", str(file)])
    assert code == 1
    assert failed(capsys, code, "NotImplementedError")["error"] == "local query is unavailable"
    assert seen == [True]


@pytest.mark.parametrize("kind,error_type", [("missing", "FileNotFoundError"),
                                           ("directory", "IsADirectoryError"),
                                           ("encoding", "UnicodeDecodeError")])
def test_query_file_failure_precedes_backend_call(tmp_path, monkeypatch, capsys, kind, error_type):
    file = tmp_path / "query.rq"
    if kind == "directory":
        file.mkdir()
    elif kind == "encoding":
        file.write_bytes(b"\xff")
    before = snapshot(tmp_path)

    def must_not_run(*args, **kwargs):
        pytest.fail("failed input reached the query callable")

    monkeypatch.setattr(sparql_server, "query", must_not_run)
    code = cli.main(["query", str(tmp_path), "--query-file", str(file)])
    assert code == 1
    failed(capsys, code, error_type)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("args", [[], ["serve"], ["verify-release"], ["query", "store"],
                                  ["query", "store", "--query-file", "q", "--view", "accepted"],
                                  ["query", "store", "--query-file", "q", "--query", "ASK {}"],
                                  ["query", "store", "--query-f", "q"],
                                  ["verify-release", "release", "--public"],
                                  ["verify-release", "release", "extra"]])
def test_usage_failures_are_json_with_status_two_before_any_backend(args, monkeypatch, capsys):
    def must_not_run(*args, **kwargs):
        pytest.fail("invalid arguments reached a backend")

    monkeypatch.setattr(release, "verify_release", must_not_run)
    monkeypatch.setattr(sparql_server, "query", must_not_run)
    code = cli.main(args)
    assert code == 2
    assert "usage:" in failed(capsys, code, "usage")["usage"]


def test_runtime_failure_is_a_json_error_without_traceback(tmp_path, monkeypatch, capsys):
    def refused(path):
        raise OSError("synthetic read failure")

    monkeypatch.setattr(release, "verify_release", refused)
    code = cli.main(["verify-release", str(tmp_path)])
    assert code == 1
    assert failed(capsys, code, "OSError")["error"] == "synthetic read failure"


@pytest.fixture
def stored(tmp_path):
    root = tmp_path / "store"
    graph = N(BASE + "graph")
    builder = GraphBuilder()
    builder.add(BASE + "source", "rdfs:label", L("inventé", lang="fr"), graph)
    builder.add(BASE + "pending", "iop:hasConstraint", BASE + "proposed", graph)
    provenance.mark_derived(builder, BASE + "pending", graph=graph,
                            agent=iri.model_agent("cli-fixture"),
                            activity=iri.activity("agent-run", "cli-fixture"),
                            evidence="Invented pending interpretation", confidence="medium",
                            criticality="critical")
    store = ox.Store(str(root))
    store.extend(builder.quads)
    store.flush()
    del store
    gc.collect()
    before = snapshot(root)
    yield root
    gc.collect()
    assert snapshot(root) == before


def test_query_integration_keeps_pending_out_by_default_and_full_is_explicit(stored, tmp_path, capsys):
    predicate = N("iop:hasConstraint").value
    file = query_file(tmp_path / "query.rq", f"ASK {{ <{BASE}pending> <{predicate}> ?o }}")
    before = file.read_bytes()
    args = ["query", str(stored), "--query-file", str(file)]
    for extra, value in [([], False), (["--view", "reviewed"], False), (["--view", "full"], True)]:
        assert cli.main(args + extra) == 0
        captured = capsys.readouterr()
        assert captured.err == "" and json.loads(captured.out) == {"head": {}, "boolean": value}
    assert file.read_bytes() == before


def test_query_integration_select_preserves_sparql_json_terms_and_unbound(stored, tmp_path, capsys):
    label = N("rdfs:label").value
    file = query_file(tmp_path / "query.rq", f"""
        SELECT ?label ?missing WHERE {{
          <{BASE}source> <{label}> ?label
          OPTIONAL {{ <{BASE}source> <{BASE}missing> ?missing }}
        }} ORDER BY ?label
    """)
    assert cli.main(["query", str(stored), "--query-file", str(file)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"head": {"vars": ["label", "missing"]}, "results": {
        "bindings": [{"label": {"type": "literal", "value": "inventé", "xml:lang": "fr"}}]}}


@pytest.mark.parametrize("text", [
    "ASK { SERVICE SILENT <https://example.invalid/sparql> { ?s ?p ?o } }",
    "SELECT * FROM <https://example.invalid/data> WHERE { ?s ?p ?o }",
    "INSERT DATA { <urn:s> <urn:p> <urn:o> }", "SELECT WHERE {",
    "CONSTRUCT WHERE { ?s ?p ?o }",
])
def test_query_integration_surfaces_backend_refusals(stored, tmp_path, capsys, text):
    file = query_file(tmp_path / "query.rq", text)
    code = cli.main(["query", str(stored), "--query-file", str(file)])
    assert code == 1
    error_type = "NotImplementedError" if text.startswith("CONSTRUCT") else "ValueError"
    failed(capsys, code, error_type)


@pytest.mark.parametrize("kind", ["missing", "nonstore"])
def test_query_integration_never_creates_or_repairs_a_store(tmp_path, capsys, kind):
    root = tmp_path / "store"
    if kind == "nonstore":
        root.mkdir()
        (root / "keep.txt").write_text("synthetic input", encoding="utf-8")
    file = query_file(tmp_path / "query.rq")
    before = snapshot(tmp_path)
    code = cli.main(["query", str(root), "--query-file", str(file)])
    assert code == 1
    failed(capsys, code, "ValueError")
    assert snapshot(tmp_path) == before


def run_cli(tmp_path, *args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", SALMONGRAPH_OFFLINE="1")
    root = str(Path(cli.__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join([root, env.get("PYTHONPATH", "")])
    return subprocess.run([sys.executable, "-B", "-m", "salmongraph", *args],
                          cwd=tmp_path, env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=20)


def test_python_module_entrypoint_help_and_verifier(tmp_path):
    help_result = run_cli(tmp_path, "--help")
    assert help_result.returncode == 0 and help_result.stderr == ""
    assert "verify-release" in help_result.stdout and "query" in help_result.stdout
    root = make_release(tmp_path / "release")
    before = snapshot(root)
    valid = run_cli(tmp_path, "verify-release", str(root))
    assert valid.returncode == 0 and valid.stderr == ""
    assert json.loads(valid.stdout) == {"command": "verify-release", "ok": True, "problems": []}
    (root / "source.csv").write_bytes(b"tampered")
    invalid = run_cli(tmp_path, "verify-release", str(root))
    assert invalid.returncode == 1 and invalid.stderr == ""
    assert json.loads(invalid.stdout)["ok"] is False
    assert before["manifest.json"] == snapshot(root)["manifest.json"]


def test_python_module_entrypoint_usage_failure(tmp_path):
    result = run_cli(tmp_path, "query", "missing")
    assert result.returncode == 2 and result.stdout == ""
    assert json.loads(result.stderr)["error_type"] == "usage"


def test_query_integration_python_module_entrypoint_returns_ask_false_as_success(stored, tmp_path):
    file = query_file(tmp_path / "query.rq", f"ASK {{ <{BASE}absent> ?p ?o }}")
    result = run_cli(tmp_path, "query", str(stored), "--query-file", str(file))
    assert result.returncode == 0 and result.stderr == ""
    assert json.loads(result.stdout) == {"head": {}, "boolean": False}
