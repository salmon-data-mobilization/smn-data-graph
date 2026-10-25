"""Synthetic local KNB review plans; no rights, science, or publication approval."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import tempfile
import zipfile

import pytest
import yaml

from salmongraph.publish.knb import plan_dataset_publication, plan_release_publication


def tree(root):
    return {p.relative_to(root).as_posix(): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
            for p in root.rglob("*") if p.is_file()}


def write_csv(path, fields, rows=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture(autouse=True)
def offline_boundaries(monkeypatch):
    """Install sentinels before importing the SDK; count swallowed attempts too."""
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError("local KNB planning crossed a network/credential boundary")

    for owner, name in [(socket, "create_connection"), (socket, "getaddrinfo"),
                        (socket.socket, "connect"), (socket.socket, "connect_ex")]:
        monkeypatch.setattr(owner, name, forbidden)
    import metasalmonpy.knb_publication as sdk
    import metasalmonpy.knb_environments as environments
    from metasalmonpy import sdp_schema

    for owner, names in [(sdk, ["_adapter", "_default_adapter", "_run_publication"]),
                         (environments, ["get_token", "require_token"])]:
        for name in names:
            monkeypatch.setattr(owner, name, forbidden)
    # Even a caller's explicit remote override must not make planning fetch.
    previous = sdp_schema._SOURCE_OVERRIDE
    sdp_schema.set_sdp_schema_source("remote")
    monkeypatch.setattr(sdp_schema, "_fetch_remote_sdp_schema", forbidden)
    yield
    assert sdp_schema._SOURCE_OVERRIDE == "remote"
    sdp_schema.set_sdp_schema_source(previous)
    assert calls == [], "a swallowed external call cannot pass"


@pytest.fixture
def sdp(tmp_path):
    """Hand-stated fictional records and review claims, never inferred metadata."""
    root = tmp_path / "input"
    ds = "fictional-knb"
    write_csv(root / "metadata/dataset.csv",
              ["dataset_id", "title", "description", "creator", "contact_name", "contact_email",
               "license", "source_citation", "provenance_note"],
              [dict(dataset_id=ds, title="Fictional KNB fixture",
                    description="Software test records; no biological evidence.", creator="Fixture author",
                    contact_name="Fixture author", contact_email="fixture@example.test",
                    license="https://example.test/fictional-license",
                    source_citation="Synthetic software fixture", provenance_note="Created solely for tests.")])
    write_csv(root / "metadata/tables.csv",
              ["dataset_id", "table_id", "file_name", "table_label", "description",
               "observation_unit", "observation_unit_iri", "primary_key"],
              [dict(dataset_id=ds, table_id="records", file_name="data/records.csv", table_label="Records",
                    description="Fictional records", observation_unit="Fictional record",
                    observation_unit_iri="https://example.test/FixtureRecord", primary_key="record")])
    write_csv(root / "metadata/column_dictionary.csv",
              ["dataset_id", "table_id", "column_name", "column_label", "column_description",
               "column_role", "value_type", "required"],
              [dict(dataset_id=ds, table_id="records", column_name="record", column_label="Record",
                    column_description="Fictional identifier", column_role="identifier",
                    value_type="string", required="true")])
    write_csv(root / "metadata/codes.csv", ["dataset_id", "table_id", "column_name", "code_value",
                                           "code_label", "code_description", "vocabulary_iri", "term_iri"])
    write_csv(root / "data/records.csv", ["record"], [{"record": "001"}, {"record": "fixture-NA"}])
    write_csv(root / "metadata/semantic_vocabulary.csv",
              ["iri", "label", "definition", "source", "ontology", "resource_kind", "type_iris",
               "native_type", "source_url", "source_artifact_sha256", "reviewed_snapshot_sha256"])
    write_csv(root / "reviewed_semantic_selections.csv",
              ["dataset_id", "table_id", "column_name", "target_scope", "target_sdp_field",
               "dictionary_role", "decision", "confidence", "review_rationale", "iri"],
              [dict(dataset_id=ds, table_id="records", column_name="", target_scope="table",
                    target_sdp_field="observation_unit_iri", dictionary_role="entity", decision="accepted",
                    confidence="high", review_rationale="Fictional fixture claim, not scientific review.",
                    iri="https://example.test/FixtureRecord")])
    (root / "datapackage.json").write_text(json.dumps({"name": ds, "resources": []}) + "\n")
    mapping = {
        "version": 1, "status": "final", "dataset_id": ds, "series_key": "fictional-knb-series",
        "system": "knb", "language": "en", "publication_date": "2026-10-24",
        "semantic_vocabulary": {"path": "metadata/semantic_vocabulary.csv",
                                "sha256": hashlib.sha256((root / "metadata/semantic_vocabulary.csv").read_bytes()).hexdigest()},
        "semantic_review": {"path": "reviewed_semantic_selections.csv",
                            "sha256": hashlib.sha256((root / "reviewed_semantic_selections.csv").read_bytes()).hexdigest()},
        "publication": {"public": False},
        "rights_authorization": {"status": "confirmed", "evidence": "Fictional fixture permission assertion only."},
        "source_provenance": {"source_citation": "Synthetic software fixture",
                              "provenance_note": "Created solely for tests.",
                              "supporting_document": {"citation": "Fictional source receipt",
                                                      "url": "https://example.test/fictional-receipt",
                                                      "sha256": "0" * 64}},
        "creators": [{"organization_name": "Fixture author"}],
        "metadata_providers": [{"given_name": "Fictional", "surname": "Provider",
                                "orcid": "https://orcid.org/0000-0000-0000-0000"}],
        "contacts": [{"organization_name": "Fixture author", "email": "fixture@example.test"}],
        "publisher": {"organization_name": "Fixture publisher"},
        "intellectual_rights": {"paragraphs": ["Fictional software test; no publication authorized."]},
        "methods": [{"description": "Hand-stated fictional records for offline software checks."}],
        "tables": {"records": {"attributes": {"record": {"measurement_scale": "nominal"}}}},
    }
    (root / "metadata/eml-mapping.yml").write_text(yaml.safe_dump(mapping, sort_keys=False))
    (root / "private-note.txt").write_text("Unlisted fictional note; must not be read/copied into a plan.")
    return root


def change_mapping(sdp, change):
    path = sdp / "metadata/eml-mapping.yml"
    mapping = yaml.safe_load(path.read_text())
    change(mapping)
    path.write_text(yaml.safe_dump(mapping, sort_keys=False))


@pytest.mark.parametrize("public", [False, True])
def test_real_pinned_sdk_embedded_plan_and_readonly_input(sdp, tmp_path, public):
    change_mapping(sdp, lambda m: m["publication"].update(public=public))
    before = tree(sdp)
    target = tmp_path / "out/plan.json"
    result = plan_dataset_publication(sdp, manifest_path=target, public=public)
    assert json.loads(target.read_bytes()) == result
    assert result["status"] == "dry_run" and result["publication_ready"] is False
    assert result["sdk_manifest_executable"] is False
    assert result["sdk"]["commit"] == "3f5320abcc9cba653cee4bd78bae4c580d3b8477"
    manifest = result["sdk_manifest"]
    assert json.loads(base64.b64decode(result["sdk_manifest_bytes_base64"], validate=True)) == manifest
    assert manifest["public"] is public and manifest["node_id"] == "urn:node:mnTestKNB"
    assert manifest["status"] == "dry_run" and manifest["catalog_verified"] is False
    assert all(obj["state"] == "planned" for obj in manifest["objects"])
    assert tree(sdp) == before
    assert list(target.parent.iterdir()) == [target]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert str(tmp_path).encode() not in target.read_bytes()
    expected = {obj["path"]: obj for obj in manifest["objects"]}
    for obj in result["objects"]:
        data = base64.b64decode(obj["content_base64"], validate=True)
        assert len(data) == obj["bytes"] == expected[obj["path"]]["size"]
        assert hashlib.sha256(data).hexdigest() == obj["sha256"] == expected[obj["path"]]["sha256"]
        if obj["role"] == "data":
            assert data == (sdp / obj["path"]).read_bytes()
        if obj["role"] == "sdp_archive":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                assert "private-note.txt" not in archive.namelist()
                assert archive.namelist() == sorted(archive.namelist())
                for name in archive.namelist():
                    assert archive.read(name) == (sdp / name).read_bytes()
    assert "private-note.txt" not in {r["path"] for r in result["inputs"]}


def test_plan_is_deterministic_and_optional_eml_is_explicit(sdp, tmp_path):
    first = tmp_path / "one/plan.json"
    second = tmp_path / "two/other.json"
    eml = tmp_path / "explicit-metadata.xml"
    plan = plan_dataset_publication(sdp, manifest_path=first, eml_path=eml, public=False)
    plan_dataset_publication(sdp, manifest_path=second, public=False)
    assert first.read_bytes() == second.read_bytes()
    metadata = next(obj for obj in plan["objects"] if obj["role"] == "metadata")
    assert eml.read_bytes() == base64.b64decode(metadata["content_base64"])
    prior = first.read_bytes(), eml.read_bytes()
    plan_dataset_publication(sdp, manifest_path=first, eml_path=eml, public=False)
    assert prior == (first.read_bytes(), eml.read_bytes())


def test_relocated_source_produces_same_plan(sdp, tmp_path):
    relocated = tmp_path / "relocated-source"
    shutil.copytree(sdp, relocated)
    first, second = tmp_path / "one.json", tmp_path / "two.json"
    plan_dataset_publication(sdp, manifest_path=first, public=False)
    plan_dataset_publication(relocated, manifest_path=second, public=False)
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.parametrize("value", [None, 0, 1, "false", [], {}])
def test_public_must_be_an_explicit_bool(sdp, tmp_path, value):
    target = tmp_path / "no-plan.json"
    with pytest.raises(ValueError, match="explicit public bool"):
        plan_dataset_publication(sdp, manifest_path=target, public=value)
    assert not target.exists()


@pytest.mark.parametrize("change", [
    lambda m: m.pop("rights_authorization"),
    lambda m: m["rights_authorization"].update(status="unconfirmed"),
    lambda m: m["rights_authorization"].pop("evidence"),
    lambda m: m["rights_authorization"].update(evidence="  "),
    lambda m: m["rights_authorization"].update(evidence=["claim"]),
    lambda m: m["rights_authorization"].update(status=True),
    lambda m: m.update(status="review"),
    lambda m: m.pop("publication"),
    lambda m: m["publication"].update(public=True),
    lambda m: m["publication"].update(public=0),
])
def test_eligibility_is_checked_before_sdk_and_preserves_outputs(sdp, tmp_path, monkeypatch, change):
    import metasalmonpy as ms
    change_mapping(sdp, change)
    monkeypatch.setattr(ms, "prepare_sdp_for_knb", lambda *a, **k: pytest.fail("ineligible SDK invocation"))
    target, eml = tmp_path / "plan.json", tmp_path / "eml.xml"
    target.write_bytes(b"previous plan")
    eml.write_bytes(b"previous EML")
    before = tree(tmp_path)
    with pytest.raises(ValueError, match="rights_authorization|publication.public"):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert tree(tmp_path) == before


def test_duplicate_sidecar_fields_are_refused(sdp, tmp_path):
    path = sdp / "metadata/eml-mapping.yml"
    path.write_text(path.read_text() + "\nrights_authorization: {status: confirmed, evidence: duplicate}\n")
    with pytest.raises(ValueError):
        plan_dataset_publication(sdp, manifest_path=tmp_path / "out/plan.json", public=False)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("kind", ["input", "input-root", "output", "output-parent", "special-input"])
def test_unsafe_filesystem_paths_are_refused(sdp, tmp_path, kind):
    target = tmp_path / "out/plan.json"
    if kind == "input":
        path = sdp / "data/records.csv"
        path.rename(tmp_path / "actual.csv")
        path.symlink_to(tmp_path / "actual.csv")
    elif kind == "input-root":
        link = tmp_path / "source-link"
        link.symlink_to(sdp, target_is_directory=True)
        sdp = link
    elif kind == "output":
        target.parent.mkdir()
        other = tmp_path / "keep.json"
        other.write_bytes(b"keep")
        target.symlink_to(other)
    elif kind == "output-parent":
        (tmp_path / "actual-output").mkdir()
        target.parent.symlink_to(tmp_path / "actual-output", target_is_directory=True)
    else:
        os.mkfifo(sdp / "not-a-regular-file")
    with pytest.raises(ValueError, match="symlink|special"):
        plan_dataset_publication(sdp, manifest_path=target, public=False)


@pytest.mark.parametrize("kind", ["inside-input", "same-target", "directory", "file-parent"])
def test_invalid_output_targets_are_refused(sdp, tmp_path, kind):
    target, eml = tmp_path / "plan.json", None
    if kind == "inside-input":
        target = sdp / "publication/plan.json"
    elif kind == "same-target":
        eml = target
    elif kind == "directory":
        target.mkdir()
    else:
        target.write_text("keep")
        target = target / "nested.json"
    with pytest.raises(ValueError):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)


@pytest.mark.parametrize("kind", ["missing-metadata", "review-hash", "bad-data"])
def test_real_sdk_failures_keep_previous_outputs(sdp, tmp_path, kind):
    if kind == "missing-metadata":
        (sdp / "metadata/codes.csv").unlink()
    elif kind == "review-hash":
        (sdp / "reviewed_semantic_selections.csv").write_text("bad,ledger\n")
    else:
        (sdp / "data/records.csv").write_text("wrong-column\n001\n")
    target, eml = tmp_path / "plan.json", tmp_path / "eml.xml"
    target.write_text("prior plan")
    eml.write_text("prior eml")
    before = tree(tmp_path)
    with pytest.raises((ValueError, FileNotFoundError)):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert tree(tmp_path) == before


def test_readonly_source_and_unlisted_file_are_never_written_or_read(sdp, tmp_path, monkeypatch):
    original_open = io.open
    private = sdp / "private-note.txt"

    def checked_open(file, *args, **kwargs):
        if not isinstance(file, int) and Path(file) == private:
            pytest.fail("unlisted source file was read")
        return original_open(file, *args, **kwargs)

    modes = {p: stat.S_IMODE(p.stat().st_mode) for p in [sdp, *sdp.rglob("*")]}
    before = tree(sdp)
    for path in modes:
        path.chmod(0o555 if path.is_dir() else 0o444)
    try:
        with monkeypatch.context() as context:
            context.setattr(io, "open", checked_open)
            plan_dataset_publication(sdp, manifest_path=tmp_path / "plan.json", public=False)
        assert {p: value[0] for p, value in tree(sdp).items()} == {p: value[0] for p, value in before.items()}
        assert all(stat.S_IMODE(p.stat().st_mode) == (0o555 if p.is_dir() else 0o444) for p in modes)
    finally:
        for path, mode in modes.items():
            path.chmod(mode)


def test_changed_source_during_sdk_refuses_output(sdp, tmp_path, monkeypatch):
    import metasalmonpy as ms
    publish = ms.prepare_sdp_for_knb

    def change_source(*args, **kwargs):
        result = publish(*args, **kwargs)
        mapping = sdp / "metadata/eml-mapping.yml"
        mapping.write_text(mapping.read_text() + "\n# concurrent source change\n")
        return result

    monkeypatch.setattr(ms, "prepare_sdp_for_knb", change_source)
    with pytest.raises(ValueError, match="source SDP changed"):
        plan_dataset_publication(sdp, manifest_path=tmp_path / "out/plan.json", public=False)
    assert not (tmp_path / "out").exists()


def test_bad_sdk_object_bytes_cannot_replace_plan(sdp, tmp_path, monkeypatch):
    import metasalmonpy as ms
    publish = ms.prepare_sdp_for_knb

    def tamper(source, destination, **kwargs):
        assert source == sdp and destination != sdp and kwargs["public"] is False
        result = publish(source, destination, **kwargs)
        (destination / "data/records.csv").write_bytes(b"corrupt prepared bytes")
        return result

    monkeypatch.setattr(ms, "prepare_sdp_for_knb", tamper)
    target = tmp_path / "plan.json"
    target.write_text("keep")
    with pytest.raises(ValueError, match="object bytes"):
        plan_dataset_publication(sdp, manifest_path=target, public=False)
    assert target.read_text() == "keep"


def test_swallowed_network_attempt_still_refuses_output(sdp, tmp_path, monkeypatch):
    import metasalmonpy as ms
    publish = ms.prepare_sdp_for_knb

    def attempted(*args, **kwargs):
        try:
            socket.getaddrinfo("example.invalid", 443)
        except ValueError:
            pass
        return publish(*args, **kwargs)

    monkeypatch.setattr(ms, "prepare_sdp_for_knb", attempted)
    with pytest.raises(ValueError, match="attempted forbidden network"):
        plan_dataset_publication(sdp, manifest_path=tmp_path / "out/plan.json", public=False)
    assert not (tmp_path / "out").exists()


def test_unverified_sdk_installation_is_refused(sdp, tmp_path, monkeypatch):
    import importlib.metadata as metadata
    distribution = metadata.distribution("metasalmonpy")
    original = distribution.read_text
    monkeypatch.setattr(distribution, "read_text", lambda n: json.dumps({"url": "tag-v0.6.0", "archive_info": {}})
                        if n == "direct_url.json" else original(n))
    monkeypatch.setattr(metadata, "distribution", lambda n: distribution)
    with pytest.raises(ValueError, match="exact locally installed SDK"):
        plan_dataset_publication(sdp, manifest_path=tmp_path / "plan.json", public=False)
    assert not (tmp_path / "plan.json").exists()


def test_changed_output_is_preserved(sdp, tmp_path, monkeypatch):
    import metasalmonpy as ms
    publish = ms.prepare_sdp_for_knb
    target = tmp_path / "plan.json"
    target.write_text("prior plan")

    def concurrent_edit(*args, **kwargs):
        result = publish(*args, **kwargs)
        target.write_text("user edit during planning")
        return result

    monkeypatch.setattr(ms, "prepare_sdp_for_knb", concurrent_edit)
    with pytest.raises(ValueError, match="output changed"):
        plan_dataset_publication(sdp, manifest_path=target, public=False)
    assert target.read_text() == "user edit during planning"
    assert not list(tmp_path.glob(".salmongraph-knb-*"))


@pytest.mark.parametrize("existing", [False, True])
def test_second_output_install_failure_rolls_back_first(sdp, tmp_path, monkeypatch, existing):
    parent = tmp_path if existing else tmp_path / "new-output"
    target, eml = parent / "plan.json", parent / "eml.xml"
    if existing:
        target.write_bytes(b"old plan")
        target.chmod(0o640)
        eml.write_bytes(b"old eml")
    before = tree(tmp_path)
    replace = os.replace
    failed = False

    def fail_once(source, destination):
        nonlocal failed
        if Path(destination) == eml and not failed:
            failed = True
            raise OSError("synthetic second-install failure")
        return replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_once)
    with pytest.raises(OSError, match="second-install"):
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
    assert tree(tmp_path) == before
    assert not list(tmp_path.glob(".salmongraph-knb-*"))
    if not existing:
        assert not parent.exists()


@pytest.mark.parametrize("original_mode", [None, 0o400, 0o600, 0o644],
                         ids=["new", "read-only", "private", "public"])
@pytest.mark.parametrize("rollback", [False, True], ids=["success", "rollback"])
def test_private_at_write_and_replace_boundaries(sdp, tmp_path, monkeypatch, original_mode, rollback):
    """Observe real payload writes/replaces in an otherwise public directory.

    Checking only final chmod misses the shared writer's transient0644 files.
    The wrappers here inspect descriptors before/after writing, before rename,
    and the installed file immediately after rename, including recovery copies.
    """
    parent = tmp_path / "public-output"
    parent.mkdir(mode=0o755)
    parent.chmod(0o755)
    target, eml = parent / "plan.json", parent / "eml.xml"
    if original_mode is not None:
        for path, data in [(target, b"previous fictional plan"), (eml, b"previous fictional EML")]:
            path.write_bytes(data)
            path.chmod(original_mode)
    before = tree(tmp_path)
    mkstemp, fdopen, replace = tempfile.mkstemp, os.fdopen, os.replace
    descriptors, writes, installed = {}, [], []
    failed = False

    def protected(path):
        return any(p.is_relative_to(parent) and p.name.startswith(".salmongraph-knb-")
                   and stat.S_IMODE(p.stat().st_mode) == 0o700 for p in path.parents)

    def create(*args, **kwargs):
        descriptor, name = mkstemp(*args, **kwargs)
        descriptors.pop(descriptor, None)
        path = Path(name)
        if path.is_relative_to(parent):
            assert stat.S_IMODE(os.fstat(descriptor).st_mode) == 0o600, "payload must start0600"
            descriptors[descriptor] = path
        return descriptor, name

    class ObservedFile:
        def __init__(self, handle, path):
            self.handle, self.path = handle, path

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.handle, name)

        def write(self, payload):
            assert stat.S_IMODE(os.fstat(self.handle.fileno()).st_mode) == 0o600, "write must remain0600"
            result = self.handle.write(payload)
            self.handle.flush()
            assert stat.S_IMODE(os.fstat(self.handle.fileno()).st_mode) == 0o600, "written payload widened"
            writes.append((self.path, len(payload)))
            return result

    def open_descriptor(descriptor, *args, **kwargs):
        path = descriptors.pop(descriptor, None)
        handle = fdopen(descriptor, *args, **kwargs)
        return ObservedFile(handle, path) if path is not None else handle

    def observed_replace(source, destination):
        nonlocal failed
        source, destination = Path(source), Path(destination)
        if source.is_relative_to(parent):
            mode = stat.S_IMODE(source.stat().st_mode)
            assert mode & ~0o600 == 0 or protected(source), "sensitive staging payload exposed before replace"
        if destination in (target, eml):
            if rollback and destination == eml and not failed:
                failed = True
                raise OSError("synthetic private-output install failure")
            restoring = source.name.startswith("backup-")
            result = replace(source, destination)
            expected = original_mode if restoring else (0o600 if original_mode is None else original_mode & 0o600)
            assert stat.S_IMODE(destination.stat().st_mode) == expected, "replace widened final-file permissions"
            installed.append((destination, restoring))
            return result
        return replace(source, destination)

    monkeypatch.setattr(tempfile, "mkstemp", create)
    monkeypatch.setattr(os, "fdopen", open_descriptor)
    monkeypatch.setattr(os, "replace", observed_replace)
    if rollback:
        with pytest.raises(OSError, match="private-output install failure"):
            plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
        assert tree(tmp_path) == before
        assert installed == [(target, False)] + ([(target, True)] if original_mode is not None else [])
    else:
        plan_dataset_publication(sdp, manifest_path=target, eml_path=eml, public=False)
        assert installed == [(target, False), (eml, False)]
    assert len(writes) == (2 if original_mode is None else 4), "plan, EML, and every backup must be observed"
    assert all(size > 0 for path, size in writes)
    assert not list(parent.glob(".salmongraph-knb-*"))


def test_release_wide_planning_stays_stubbed(tmp_path):
    with pytest.raises(NotImplementedError, match="plan_release_publication"):
        plan_release_publication(tmp_path)
