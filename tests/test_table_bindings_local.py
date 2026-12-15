"""Exact table bindings over genuine tiny current builds; no source science."""

from __future__ import annotations

import copy
import csv
import hashlib
import importlib
import io
import json
import socket

import pyoxigraph as ox
import pytest

from test_build import CSV, bytes_tree, document, run, vocab  # noqa: F401
from salmongraph import combine, config, iri
from salmongraph.executor import AgentRun
from salmongraph.graph import L, N
from salmongraph.io import det


def inspect(root, pin=None):
    module = importlib.import_module("salmongraph.table_bindings")
    return module.inspect_table_bindings(root, expected_manifest_sha256=pin or digest(root / "manifest.json"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []
    def refuse(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("binding inspection must be offline")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    yield
    assert not attempts


@pytest.fixture
def built(tmp_path, vocab):
    _, _, result = run(tmp_path, vocab)
    return result.out_dir


def refresh(root):
    value = json.loads((root / "manifest.json").read_text())
    for item in value["files"]:
        p = root / item["path"]
        item.update(bytes=p.stat().st_size, sha256=digest(p))
    det.write_json(root / "manifest.json", value)


def change_tables(root, change):
    path = root / "sdp/metadata/tables.csv"
    rows = list(csv.reader(io.StringIO(path.read_text())))
    change(rows)
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    path.write_text(stream.getvalue())
    refresh(root)


def change_descriptor(root, change):
    path = root / "sdp/datapackage.json"
    value = json.loads(path.read_text())
    change(value)
    det.write_json(path, value)
    refresh(root)


def test_canonical_bindings_and_repeat_preserve_build_and_configuration(built):
    before = bytes_tree(built)
    cfg = config.current()
    actual = inspect(built)
    manifest = json.loads(before["manifest.json"])
    records = {r["path"]: r for r in manifest["files"]}
    assert actual["schema"] == "salmongraph-table-bindings/1"
    assert actual["build"] == {
        "schema": "salmongraph-build/2", "manifest_sha256": digest(built / "manifest.json"),
        "dataset_iri": manifest["dataset_iri"], "slug": manifest["slug"], "version": manifest["version"],
        "configuration": manifest["configuration"],
        "datapackage_sha256": records["sdp/datapackage.json"]["sha256"],
        "tables_metadata_sha256": records["sdp/metadata/tables.csv"]["sha256"],
    }
    assert actual["tables"] == [{
        "table_id": "series", "table_iri": iri.table("fictional-build", "v 1/2", "series"),
        "version": "v 1/2", "version_scope": "dataset-release", "representation": "sdp-resource-csv",
        **records["sdp/data/series.csv"],
    }]
    assert actual["observation_projection"] == {
        "representation": "normalized-observation-projection", "rows": 2,
        **records["observations.parquet"],
    }
    assert actual["full_observation_tables"] == []
    assert len(actual["limitations"]) == 3
    assert inspect(built) == actual
    assert bytes_tree(built) == before and config.current() == cfg


@pytest.mark.parametrize("pin", [None, "", "a" * 63, "A" * 64, "z" * 64, True, 42])
def test_explicit_pin_is_required_and_strict(built, pin):
    module = importlib.import_module("salmongraph.table_bindings")
    before = bytes_tree(built)
    with pytest.raises(ValueError, match="pin"):
        module.inspect_table_bindings(built, expected_manifest_sha256=pin)
    assert bytes_tree(built) == before


def test_wrong_pin_precedes_admission_and_metadata_interpretation(built, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("admission cannot precede explicit pin check")
    monkeypatch.setattr(combine, "load_dataset_build", forbidden)
    with pytest.raises(ValueError, match="pin"):
        inspect(built, "0" * 64)


def test_recomputed_adjacent_manifest_does_not_replace_caller_pin(built):
    pin = digest(built / "manifest.json")
    change_descriptor(built, lambda d: d.update(title="Different descriptor"))
    with pytest.raises(ValueError, match="pin"):
        inspect(built, pin)


@pytest.mark.parametrize("fault", ["duplicate-table", "wrong-table-id", "wrong-dataset", "duplicate-header", "short-row"])
def test_tables_metadata_ambiguity_refuses_whole_report(built, fault):
    def mutate(rows):
        if fault == "duplicate-table": rows.append(rows[1].copy())
        elif fault == "duplicate-header": rows[0][1] = rows[0][0]
        elif fault == "short-row": rows[1].pop()
        else: rows[1][rows[0].index("table_id" if fault == "wrong-table-id" else "dataset_id")] = "other"
    change_tables(built, mutate)
    before = bytes_tree(built)
    with pytest.raises(ValueError): inspect(built)
    assert bytes_tree(built) == before


@pytest.mark.parametrize("fault", ["duplicate-resource", "missing-resource", "wrong-name", "wrong-dataset", "wrong-path", "metadata-pointer", "parquet"])
def test_descriptor_disagreement_or_unsupported_representation_refuses(built, fault):
    def mutate(d):
        resource = next(r for r in d["resources"] if r["name"] == "series")
        if fault == "duplicate-resource": d["resources"].append(copy.deepcopy(resource))
        elif fault == "missing-resource": d["resources"].remove(resource)
        elif fault == "wrong-name": resource["name"] = "other"
        elif fault == "wrong-dataset": d["id"] = "other"
        elif fault == "wrong-path": resource["path"] = "metadata/dataset.csv"
        elif fault == "metadata-pointer": d["sdp"]["metadata"]["tables"] = "metadata/dataset.csv"
        else: resource["path"] = "../observations.parquet"
    change_descriptor(built, mutate)
    with pytest.raises(ValueError): inspect(built)


@pytest.mark.parametrize("path", ["../outside.csv", "/outside.csv", "https://example.test/data.csv", "data\\series.csv", "data//series.csv", "data/./series.csv"])
def test_unsafe_resource_paths_refused_without_following_them(built, path):
    change_tables(built, lambda rows: rows[1].__setitem__(rows[0].index("file_name"), path))
    change_descriptor(built, lambda d: next(r for r in d["resources"] if r["name"] == "series").update(path=path))
    with pytest.raises(ValueError): inspect(built)


@pytest.mark.parametrize("field", ["url", "identifier", "hasPart"])
def test_rdf_binding_mismatch_even_with_refreshed_file_hashes(built, field):
    store = ox.Store()
    store.load(path=built / "dataset.trig", format=ox.RdfFormat.TRIG)
    graph = ox.NamedNode(iri.named_graph("fictional-build", "v 1/2", "metadata"))
    table = ox.NamedNode(iri.table("fictional-build", "v 1/2", "series"))
    subject = ox.NamedNode(iri.dataset("fictional-build", "v 1/2")) if field == "hasPart" else table
    predicate = N({"url": "csvw:url", "identifier": "dcterms:identifier", "hasPart": "dcterms:hasPart"}[field])
    prior = next(store.quads_for_pattern(subject, predicate, None, graph))
    store.remove(prior)
    store.add(ox.Quad(subject, predicate, N("https://example.test/wrong") if field == "hasPart" else L("wrong"), graph))
    (built / "dataset.trig").write_bytes(store.dump(format=ox.RdfFormat.TRIG))
    refresh(built)
    with pytest.raises(ValueError): inspect(built)


def test_legacy_format_is_not_implicitly_adapted(built):
    path = built / "manifest.json"
    value = json.loads(path.read_text()); value["schema"] = "legacy"
    det.write_json(path, value)
    with pytest.raises(ValueError): inspect(built)


@pytest.mark.parametrize("payload", [b"{", b'{"id":"one","id":"two"}', b'{"id":NaN}'])
def test_malformed_descriptor_json_refuses(built, payload):
    (built / "sdp/datapackage.json").write_bytes(payload)
    refresh(built)
    with pytest.raises(ValueError): inspect(built)


@pytest.mark.parametrize("kind", ["root-link", "metadata-link", "data-link", "changed-bytes", "fifo"])
def test_current_loader_safety_and_integrity_remain_authoritative(built, tmp_path, kind):
    root = built
    if kind == "root-link":
        root = tmp_path / "linked"; root.symlink_to(built, target_is_directory=True)
    elif kind.endswith("link"):
        path = built / ("sdp/metadata/tables.csv" if kind == "metadata-link" else "sdp/data/series.csv")
        target = tmp_path / "outside.csv"; path.rename(target); path.symlink_to(target)
    elif kind == "fifo":
        import os
        path = built / "sdp/data/series.csv"; path.unlink(); os.mkfifo(path)
    else: (built / "sdp/data/series.csv").write_text("changed\n")
    with pytest.raises(ValueError): inspect(root)


def test_detected_source_change_during_inspection_refuses(built, monkeypatch):
    original = combine.load_dataset_build
    def mutate_after_admission(store, root):
        result = original(store, root)
        (root / "sdp/data/series.csv").write_text("changed after admission\n")
        return result
    monkeypatch.setattr(combine, "load_dataset_build", mutate_after_admission)
    with pytest.raises(ValueError): inspect(built)


def test_two_measures_do_not_claim_full_source_rows(tmp_path, vocab):
    doc = document()
    extra = copy.deepcopy(doc["tables"][0]["columns"][3])
    extra.update(name="count2", concept="gcdfo:MethodX")
    doc["tables"][0]["columns"].append(extra)
    doc["observations"][0]["measures"].append("count2")
    csv_text = "stock,period,phase,count,flag,date,count2\n001,2000,NA,0,true,2000-01-02,1\nNA,2001,null,-99,false,,2\nnan,2002,A,,true,2002-03-04,\n"
    _, _, result = run(tmp_path, vocab, doc, csv_text=csv_text)
    report = inspect(result.out_dir)
    assert report["observation_projection"]["rows"] == 4
    assert "table_iri" not in report["observation_projection"]
    assert report["tables"][0]["representation"] == "sdp-resource-csv"
    assert report["full_observation_tables"] == []


def test_lexical_zero_observations_and_multiple_tables(tmp_path, vocab):
    doc = document(); doc["observations"] = []; doc["cross_source_checks"] = []
    for col in doc["tables"][0]["columns"]:
        if col["role"] == "measure": col["role"] = "attribute"
    other = copy.deepcopy(doc["tables"][0]); other["id"] = "second"
    doc["tables"].append(other)
    _, _, result = run(tmp_path, vocab, doc)
    report = inspect(result.out_dir)
    assert len(report["tables"]) == 2
    assert [t["table_iri"] for t in report["tables"]] == sorted(t["table_iri"] for t in report["tables"])
    assert report["observation_projection"]["rows"] == 0
    assert report["full_observation_tables"] == []


def test_recorded_namespace_is_used_without_changing_current_configuration(tmp_path, vocab):
    with config.override(base="https://example.test/recorded/"):
        _, _, result = run(tmp_path, vocab)
    current = config.current()
    report = inspect(result.out_dir)
    assert report["tables"][0]["table_iri"] == "https://example.test/recorded/dataset/fictional-build/v%201%2F2/table/series"
    assert report["build"]["configuration"]["base"] == "https://example.test/recorded/"
    assert config.current() == current


def test_pending_critical_statements_stay_unasserted_and_unchanged(tmp_path, vocab):
    doc = document()
    doc["tables"][0]["columns"][3]["mark"] = {
        "aspect": "measure-counts", "confidence": "high", "evidence": ["Fictional interpretation needs review."]}
    _, _, result = run(tmp_path, vocab, doc, run=AgentRun("binding-fixture", "fictional-model", "2026-10-24"))
    before = bytes_tree(result.out_dir)
    store = ox.Store(); combine.load_dataset_build(store, result.out_dir)
    facts = set(store)
    assert result.review_counts.get("awaitingReview", 0) > 0
    report = inspect(result.out_dir)
    assert report["tables"] and report["full_observation_tables"] == []
    assert bytes_tree(result.out_dir) == before and set(store) == facts
