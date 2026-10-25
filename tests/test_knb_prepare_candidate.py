"""Adopted local SDK preparation; no upstream release or publication claim."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile

import pytest

from salmongraph.publish.knb import plan_dataset_publication
from salmongraph.publish import _knb_candidate_sdk as candidate


# Reuse the existing genuine synthetic fixture without collecting its old suite.
_spec = importlib.util.spec_from_file_location(
    "_knb_shared_fixture", Path(__file__).with_name("test_knb_plan_local.py"))
_shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_shared)
sdp = _shared.sdp
tree = _shared.tree
change_mapping = _shared.change_mapping


@pytest.fixture(autouse=True)
def boundaries(monkeypatch):
    # urllib3 probes IPv6 loopback support once at import (bind ::1, port 0).
    # Initialize that dependency before operation guards; do not count its
    # platform probe as a planning call or claim import-time network isolation.
    import urllib3.util.connection  # noqa: F401
    calls = []

    def blocked(*args, **kwargs):
        calls.append(True)
        raise AssertionError("candidate crossed a selected network/credential boundary")

    for owner, name in [(socket, "create_connection"), (socket, "getaddrinfo"),
                        (socket, "gethostbyname"), (socket, "gethostbyname_ex"),
                        (socket.socket, "connect"), (socket.socket, "connect_ex"),
                        (socket.socket, "bind"), (socket.socket, "listen"),
                        (socket.socket, "accept"), (socket.socket, "sendto")]:
        monkeypatch.setattr(owner, name, blocked)
    import metasalmonpy.knb_publication as sdk
    import metasalmonpy.knb_environments as environments
    from metasalmonpy import sdp_schema

    for owner, names in [(sdk, ["_adapter", "_default_adapter", "_run_publication"]),
                         (environments, ["get_token", "require_token"]),
                         (sdp_schema, ["_fetch_remote_sdp_schema"])]:
        for name in names:
            monkeypatch.setattr(owner, name, blocked)
    yield
    assert calls == [], "selected calls cannot be swallowed into success"


@pytest.mark.parametrize("public", [False, True])
def test_actual_prepare_native_bytes_provenance_and_input_contract(sdp, tmp_path, monkeypatch, public):
    import metasalmonpy as ms
    change_mapping(sdp, lambda m: m["publication"].update(public=public))
    source = tree(sdp)
    direct = ms.prepare_sdp_for_knb(sdp, tmp_path / "direct", public=public)
    prepare = ms.prepare_sdp_for_knb
    parents = []

    def observed(path, destination, **kwargs):
        assert Path(path) == sdp
        assert not Path(destination).exists()
        assert stat.S_IMODE(Path(destination).parent.stat().st_mode) == 0o700
        parents.append(Path(destination).parent)
        return prepare(path, destination, **kwargs)

    monkeypatch.setattr(ms, "prepare_sdp_for_knb", observed)
    # The old top-level patch must not intercept the new SDK's submodule call.
    monkeypatch.setattr(ms, "publish_sdp_to_knb", lambda *a, **k: pytest.fail("old graph staging path"))
    target, eml = tmp_path / "out/plan.json", tmp_path / "out/eml.xml"
    result = plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=public)
    assert result["sdk"] == {"name": "metasalmonpy", "commit": candidate.COMMIT,
                             "version": "0.6.0", "source_sha256": candidate.snapshot(ms)["source_sha256"]}
    assert result["sdk_manifest"] == direct["manifest"]
    assert base64.b64decode(result["sdk_manifest_bytes_base64"]) == Path(direct["manifest_path"]).read_bytes()
    assert result["publication_ready"] is False and result["sdk_manifest_executable"] is False
    assert {o["role"] for o in result["objects"]} == {"data", "sdp_archive", "metadata", "resource_map"}
    for obj in result["objects"]:
        assert base64.b64decode(obj["content_base64"]) == (tmp_path / "direct" / obj["path"]).read_bytes()
        assert obj["bytes"] == len(base64.b64decode(obj["content_base64"]))
    assert result["inputs"] == [{"path": x["path"], "bytes": x["size"], "sha256": x["sha256"]}
                                  for x in direct["inputs"]]
    assert eml.read_bytes() == base64.b64decode(next(o["content_base64"] for o in result["objects"]
                                                  if o["role"] == "metadata"))
    assert tree(sdp) == source
    assert all(not p.exists() for p in parents)
    assert str(tmp_path).encode() not in target.read_bytes()


@pytest.mark.parametrize("public", [False, True])
@pytest.mark.parametrize("change", [
    lambda m: m.pop("rights_authorization"),
    lambda m: m["rights_authorization"].update(status="unconfirmed"),
    lambda m: m["rights_authorization"].update(evidence="  "),
    lambda m: m.update(status="review"),
])
def test_graph_rights_and_finality_gate_precedes_prepare(sdp, tmp_path, monkeypatch, public, change):
    import metasalmonpy as ms
    change_mapping(sdp, lambda m: m["publication"].update(public=public))
    change_mapping(sdp, change)
    monkeypatch.setattr(ms, "prepare_sdp_for_knb", lambda *a, **k: pytest.fail("ineligible prepare"))
    target = tmp_path / "plan.json"
    target.write_bytes(b"prior")
    before = tree(tmp_path)
    with pytest.raises(ValueError, match="rights_authorization|publication.public"):
        plan_dataset_publication(sdp, manifest_path=target, public=public)
    assert tree(tmp_path) == before


def test_exact_bool_and_sidecar_matching_precedes_prepare(sdp, tmp_path, monkeypatch):
    import metasalmonpy as ms
    monkeypatch.setattr(ms, "prepare_sdp_for_knb", lambda *a, **k: pytest.fail("ineligible prepare"))
    target = tmp_path / "plan.json"
    for public in (None, 0, "false"):
        with pytest.raises(ValueError, match="explicit public bool"):
            plan_dataset_publication(sdp, manifest_path=target, public=public)
    with pytest.raises(ValueError, match="publication.public"):
        plan_dataset_publication(sdp, manifest_path=target, public=True)
    assert not target.exists()


@pytest.mark.parametrize("override", [None, "remote"])
@pytest.mark.parametrize("fail", [False, True])
def test_exact_schema_cache_tempfile_and_socket_restoration(sdp, tmp_path, override, fail):
    from metasalmonpy import sdp_schema
    old_override, old_cache = sdp_schema._SOURCE_OVERRIDE, dict(sdp_schema._CACHE)
    old_temp, old_socket = tempfile.tempdir, socket.getaddrinfo
    sentinel = object()
    try:
        sdp_schema.set_sdp_schema_source(override)
        sdp_schema._CACHE["opaque-caller-sentinel"] = sentinel
        before = dict(sdp_schema._CACHE)
        if fail:
            (sdp / "data/records.csv").write_text("wrong-column\n001\n")
            with pytest.raises((ValueError, FileNotFoundError)):
                plan_dataset_publication(sdp, manifest_path=tmp_path / "plan.json", public=False)
        else:
            plan_dataset_publication(sdp, manifest_path=tmp_path / "plan.json", public=False)
        assert sdp_schema._SOURCE_OVERRIDE is override
        assert sdp_schema._CACHE.keys() == before.keys()
        assert all(sdp_schema._CACHE[k] is value for k, value in before.items())
        assert tempfile.tempdir == old_temp and socket.getaddrinfo is old_socket
    finally:
        sdp_schema.set_sdp_schema_source(old_override)
        sdp_schema._CACHE.clear()
        sdp_schema._CACHE.update(old_cache)


def test_readonly_source_modes_and_unlisted_contents(sdp, tmp_path, monkeypatch):
    private = sdp / "private-note.txt"
    original = io.open
    modes = {p: stat.S_IMODE(p.stat().st_mode) for p in [sdp, *sdp.rglob("*")]}
    before = tree(sdp)

    def checked(file, *args, **kwargs):
        if not isinstance(file, int) and Path(file) == private:
            pytest.fail("unlisted source contents opened")
        return original(file, *args, **kwargs)

    for p in modes:
        p.chmod(0o555 if p.is_dir() else 0o444)
    try:
        with monkeypatch.context() as m:
            m.setattr(io, "open", checked)
            plan_dataset_publication(sdp, manifest_path=tmp_path / "plan.json", public=False)
        assert {p: v[0] for p, v in tree(sdp).items()} == {p: v[0] for p, v in before.items()}
        assert all(stat.S_IMODE(p.stat().st_mode) == (0o555 if p.is_dir() else 0o444) for p in modes)
    finally:
        for p, mode in modes.items():
            p.chmod(mode)


@pytest.mark.parametrize("kind", ["prepare-failure", "object", "inputs", "source", "sdk", "swallowed-network"])
def test_prepare_failures_tampering_and_drift_preserve_outputs(sdp, tmp_path, monkeypatch, kind):
    import metasalmonpy as ms
    prepare = ms.prepare_sdp_for_knb
    parents = []
    target, eml = tmp_path / "plan.json", tmp_path / "eml.xml"
    target.write_bytes(b"old plan")
    eml.write_bytes(b"old eml")
    before = tree(sdp)

    def injected(source, destination, **kwargs):
        parents.append(Path(destination).parent)
        if kind == "prepare-failure":
            Path(destination).mkdir(mode=0o700)
            (Path(destination) / "partial").write_bytes(b"synthetic partial")
            raise RuntimeError("injected preparation failure")
        if kind == "swallowed-network":
            try:
                socket.getaddrinfo("example.invalid", 443)
            except ValueError:
                pass
        result = prepare(source, destination, **kwargs)
        if kind == "object":
            (Path(destination) / "data/records.csv").write_bytes(b"tampered")
        elif kind == "inputs":
            result["inputs"][0]["sha256"] = "0" * 64
        elif kind == "source":
            mapping = sdp / "metadata/eml-mapping.yml"
            mapping.write_text(mapping.read_text() + "\n# external source edit\n")
        elif kind == "sdk":
            monkeypatch.setattr(ms, "__version__", "wrong-source-version")
        return result

    monkeypatch.setattr(ms, "prepare_sdp_for_knb", injected)
    with pytest.raises((ValueError, RuntimeError)):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert target.read_bytes() == b"old plan" and eml.read_bytes() == b"old eml"
    assert all(not p.exists() for p in parents)
    if kind != "source":
        assert tree(sdp) == before


def test_loaded_foreign_sdk_module_refuses_before_prepare(sdp, tmp_path, monkeypatch):
    import metasalmonpy as ms
    import metasalmonpy.knb_preparation as prep
    monkeypatch.setattr(prep, "__file__", str(tmp_path / "foreign.py"))
    monkeypatch.setattr(ms, "prepare_sdp_for_knb", lambda *a, **k: pytest.fail("wrong-source prepare"))
    with pytest.raises(ValueError, match="loaded modules"):
        plan_dataset_publication(sdp, manifest_path=tmp_path / "out.json", public=False)
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize("kind", ["source", "sdk"])
def test_drift_during_output_staging_refuses_before_replacement(sdp, tmp_path, monkeypatch, kind):
    import metasalmonpy as ms
    target, eml = tmp_path / "plan.json", tmp_path / "eml.xml"
    target.write_bytes(b"prior")
    target.chmod(0o640)
    eml.write_bytes(b"prior eml")
    create = tempfile.mkstemp
    injected = False

    def drift(*args, **kwargs):
        nonlocal injected
        result = create(*args, **kwargs)
        if kwargs.get("prefix") == "prepared-" and not injected:
            injected = True
            if kind == "sdk":
                monkeypatch.setattr(ms, "__version__", "drift-after-preparation")
            else:
                mapping = sdp / "metadata/eml-mapping.yml"
                mapping.write_text(mapping.read_text() + "\n# external late source change\n")
        return result

    monkeypatch.setattr(tempfile, "mkstemp", drift)
    with pytest.raises(ValueError, match="source SDP changed|locally installed SDK3f5320a"):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert injected and target.read_bytes() == b"prior" and eml.read_bytes() == b"prior eml"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert not list(tmp_path.glob(".salmongraph-knb-*"))


@pytest.mark.parametrize("existing", [False, True])
def test_output_failure_rolls_back_original_modes(sdp, tmp_path, monkeypatch, existing):
    parent = tmp_path / "out"
    target, eml = parent / "plan.json", parent / "eml.xml"
    if existing:
        parent.mkdir(mode=0o755)
        target.write_bytes(b"old")
        target.chmod(0o640)
        eml.write_bytes(b"old eml")
        eml.chmod(0o400)
    before = tree(tmp_path)
    replace = os.replace
    failed = False

    def fault(source, destination):
        nonlocal failed
        if Path(destination) == eml and not failed:
            failed = True
            raise OSError("injected second install failure")
        return replace(source, destination)

    monkeypatch.setattr(os, "replace", fault)
    with pytest.raises(OSError, match="second install"):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert tree(tmp_path) == before
    assert not list(tmp_path.rglob(".salmongraph-knb-*"))
    if not existing:
        assert not parent.exists()


@pytest.mark.parametrize("mode", [None, 0o400, 0o644])
def test_output_payloads_private_from_creation(sdp, tmp_path, monkeypatch, mode):
    parent = tmp_path / "public-parent"
    parent.mkdir(mode=0o755)
    target, eml = parent / "plan.json", parent / "eml.xml"
    if mode is not None:
        for p in (target, eml):
            p.write_bytes(b"prior")
            p.chmod(mode)
    create, replace = tempfile.mkstemp, os.replace
    writes, installs = [], []

    def observe_create(*args, **kwargs):
        fd, name = create(*args, **kwargs)
        p = Path(name)
        if p.is_relative_to(parent):
            assert stat.S_IMODE(os.fstat(fd).st_mode) == 0o600
            assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
            writes.append(p)
        return fd, name

    def observe_replace(source, destination):
        if Path(destination) in (target, eml):
            assert stat.S_IMODE(Path(source).parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(Path(source).stat().st_mode) == (0o600 if mode is None else mode & 0o600)
            installs.append(Path(destination))
        return replace(source, destination)

    monkeypatch.setattr(tempfile, "mkstemp", observe_create)
    monkeypatch.setattr(os, "replace", observe_replace)
    plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert installs == [target, eml] and len(writes) == (2 if mode is None else 4)
    assert all(stat.S_IMODE(p.stat().st_mode) == (0o600 if mode is None else mode & 0o600)
               for p in (target, eml))


def _installed(code, *args, python=sys.executable):
    return subprocess.run([python, "-B", "-c", code, *map(str, args)],
                          cwd=Path(__file__).parents[1], text=True, capture_output=True,
                          env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})


def test_installed943_is_honestly_refused_by_candidate(sdp, tmp_path):
    target = tmp_path / "prior.json"
    target.write_bytes(b"prior")
    before = tree(sdp)
    run = _installed('''import sys
from pathlib import Path
import metasalmonpy as ms
assert ms.__version__ == "0.6.0" and not hasattr(ms, "prepare_sdp_for_knb")
from salmongraph.publish.knb import plan_dataset_publication
try:
    plan_dataset_publication(Path(sys.argv[1]), manifest_path=Path(sys.argv[2]), public=False)
except ValueError as exc:
    assert "locally installed SDK3f5320a" in str(exc)
else:
    raise AssertionError("installed943 was not refused")
''', sdp, target, python="/Users/brettjohnson/code/smn-data-graph/.cache/coordination-runtimes/0112ecd-sdk943/bin/python")
    assert run.returncode == 0, run.stderr
    assert target.read_bytes() == b"prior" and tree(sdp) == before


def test_agent_based_matching_forward_acceptance_preserves_native_source_bytes(sdp, tmp_path):
    # The installed943 writer creates a real hash-bound supplement. All source
    # pointers/agent evidence below are explicitly fictional software fixtures.
    raw = tmp_path / "agent-proposal.sssom.tsv"
    raw.write_text('''# sssom_version: 1.1
# mapping_set_id: https://example.test/fictional-agent-proposals
# mapping_set_version: 2026-10-25
# license: https://creativecommons.org/publicdomain/zero/1.0/
# subject_source: https://example.test/source/
# subject_source_version: fictional-source-v1
# object_source: https://example.test/target/
# object_source_version: fictional-target-v1
# curie_map:
#   src: https://example.test/source/
#   dst: https://example.test/target/
#   skos: http://www.w3.org/2004/02/skos/core#
#   semapv: https://w3id.org/semapv/vocab/
subject_id\tpredicate_id\tobject_id\tmapping_justification\tmapping_tool\tcomment
src:A\tskos:closeMatch\tdst:B\tsemapv:AgentBasedMatching\thttps://example.test/fictional-agent-run\tSynthetic source-stated candidate only; no human acceptance.
''')
    write = _installed('''import sys
import metasalmonpy as ms
from metasalmonpy import sdp_schema
sdp_schema.set_sdp_schema_source("vendored")
assert ms.__version__ == "0.6.0"
ms.write_sdp_sssom(sys.argv[1], mapping_sets=[sys.argv[2]])
''', sdp, raw)
    assert write.returncode == 0, write.stderr
    before = tree(sdp)
    target = tmp_path / "prior.json"
    target.write_bytes(b"prior")
    import metasalmonpy as ms
    import zipfile
    native = ms.prepare_sdp_for_knb(sdp, tmp_path / "native-supplement", public=False)
    result = plan_dataset_publication(sdp, manifest_path=target, public=False)
    assert result["sdk"]["commit"] == candidate.COMMIT
    assert result["sdk"]["version"] == "0.6.0"
    assert result["sdk_manifest"] == native["manifest"]
    assert base64.b64decode(result["sdk_manifest_bytes_base64"]) == Path(native["manifest_path"]).read_bytes()
    assert result["inputs"] == [{"path": x["path"], "bytes": x["size"], "sha256": x["sha256"]}
                                  for x in native["inputs"]]
    for obj in result["objects"]:
        assert base64.b64decode(obj["content_base64"]) == (tmp_path / "native-supplement" / obj["path"]).read_bytes()
    supplements = [p for p in before if p.startswith("metadata/semantic/") and p.endswith(".sssom.tsv")]
    assert len(supplements) == 1 and b"AgentBasedMatching" in before[supplements[0]][0]
    archive = next(o for o in result["objects"] if o["role"] == "sdp_archive")
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(archive["content_base64"]))) as zipped:
        assert zipped.read(supplements[0]) == before[supplements[0]][0]
    assert tree(sdp) == before
    # Successful packaging retains the source-stated candidate; it does not
    # apply a graph/human decision or grant permission to publish.
    assert result["publication_ready"] is False and result["sdk_manifest_executable"] is False
