"""Private release assembly with genuine synthetic executor/combine inputs.

No source rebuild occurs inside build_release, no network is permitted, and
none of these software fixtures represents scientific or publication approval.
"""
from __future__ import annotations

import csv
from dataclasses import replace
import gzip
import io
import json
from pathlib import Path
import shutil
import socket

import pyoxigraph as ox
import pytest
import yaml

from conftest import tiny_sources
from salmongraph import catalog, combine, config, iri, ledger, release, review
from salmongraph.executor import AgentRun, build_dataset
from salmongraph.graph import N
from salmongraph.io import det
from salmongraph.publish import schemaorg
from salmongraph.spec import load_spec
from salmongraph.vocab import VocabIndex

DATE = "2026-10-24"
CV = "release v1/2"
BASE = "https://example.test/private-corpus/"
ATTRIBUTION = "Fictional source — exact attribution.\nSecond line; no approval."


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("private release tests must remain offline")

    for name in ("getaddrinfo", "gethostbyname", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    yield
    assert attempts == [], "a swallowed network attempt cannot pass"


def tree(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


@pytest.fixture(scope="module")
def genuine_inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("release-inputs")
    cfg = config.Config(base=BASE)
    sources = []
    for source in tiny_sources():
        path = root / (source.key + ".ttl")
        data = source.path.read_text()
        if source.key == "smn":
            data += '\n<https://w3id.org/smn/broodYear> a <http://www.w3.org/2002/07/owl#DatatypeProperty> .\n'
        path.write_text(data)
        sources.append(replace(source, path=path))
    vocab = VocabIndex(sources, cfg=cfg, offline=True)
    builds = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(review, "DECISIONS_PATH", root / "no-decisions.csv")
        for index in range(2):
            slug, version = "fictional-" + str(index), "source v1/" + str(index)
            raw = root / slug / "raw"
            raw.mkdir(parents=True)
            source = raw / "source.csv"
            source.write_bytes(b"stock,year,count\n001,2000,0\nNA,2001,-99\n")
            document = {"spec_version": 1, "slug": slug, "version": version,
                "title": "Fictional private source " + str(index), "description": "Software fixture; no biological evidence.",
                "source": {"publisher": "Fictional publisher", "landing_page": "https://example.test/source/" + str(index),
                    "licence": None if index == 0 else "https://creativecommons.org/licenses/by/4.0/",
                    "redistribution": "unconfirmed", "attribution": ATTRIBUTION,
                    "files": [{"name": "source.csv", "url": "https://example.test/source.csv", "sha256": det.sha256_file(source)}]},
                "parser": "csv", "tables": [{"id": "series", "file": "source.csv", "keys": ["stock", "year"],
                    "columns": [{"name": "stock", "role": "identifier", "datatype": "string"},
                        {"name": "year", "role": "dimension", "datatype": "integer"},
                        {"name": "count", "role": "measure", "datatype": "number", "concept": "psc:PSC-CV-999999",
                            "unit": "unit:NUM", "year_basis": "smn:broodYear",
                            "mark": {"aspect": "measure-counts", "confidence": "high", "evidence": ["Fictional pending interpretation."]}}]}],
                "identity": [{"table": "series", "column": "stock", "kind": "stock", "authority": "fixture"}],
                "observations": [{"table": "series", "key": ["stock", "year"], "dimensions": ["stock", "year"],
                    "year_column": "year", "measures": ["count"]}]}
            spec_path = root / slug / "spec.yaml"
            spec_path.write_text(yaml.safe_dump(document, sort_keys=False))
            built = build_dataset(load_spec(spec_path), build_date=DATE, vocab=vocab, raw_dir=raw,
                                  out_dir=root / slug / "build", run=AgentRun("fixture-run-" + str(index), "fixture-model", DATE))
            builds.append(built.out_dir)
    combined = combine.combine(builds, corpus_version=CV, build_date=DATE, vocab=vocab, out_dir=root / "combined")
    return {"root": root, "cfg": cfg, "vocab": vocab, "builds": builds, "combined": combined}


@pytest.fixture
def inputs(genuine_inputs, tmp_path, monkeypatch):
    # Each destructive refusal case gets a recoverable copy of synthetic input.
    builds = []
    for index, original in enumerate(genuine_inputs["builds"]):
        target = tmp_path / "inputs" / ("build-" + str(index))
        shutil.copytree(original, target)
        builds.append(target)
    root = tmp_path / "inputs/combined"
    shutil.copytree(genuine_inputs["combined"].out_dir, root)
    original = genuine_inputs["combined"]
    combined = replace(original, out_dir=root, store_dir=root / "store",
                       files={name: root / name for name in combine.CORPUS_FILES})
    monkeypatch.setattr(release, "DIST_DIR", tmp_path / "dist")
    monkeypatch.setattr(release, "RELEASES_DIR", tmp_path / "releases")
    monkeypatch.setattr(review, "DECISIONS_PATH", tmp_path / "reviews/decisions.csv")
    monkeypatch.setattr(ledger, "LEDGER_PATH", tmp_path / "runs/ledger.csv")
    return {**genuine_inputs, "builds": builds, "combined": combined, "temporary": tmp_path}


def assemble(inputs, **kwargs):
    return release.build_release(inputs["combined"], build_dirs=inputs["builds"], build_date=DATE, public=False, **kwargs)


def assert_no_outputs(inputs):
    assert not release.dist_dir(CV).exists()
    assert not (release.RELEASES_DIR / iri.segment(CV)).exists()
    for parent in (release.DIST_DIR, release.RELEASES_DIR):
        assert not list(parent.glob(".salmongraph-release*"))


def test_real_private_bundle_exact_source_bytes_and_verifier(inputs):
    before = [tree(path) for path in [*inputs["builds"], inputs["combined"].out_dir]]
    result = assemble(inputs)
    assert result.public is False and result.corpus_version == CV and result.excluded == []
    assert release.verify_release(result.dist_dir) == []
    manifest_bytes = (result.dist_dir / "manifest.json").read_bytes()
    assert result.manifest_path.read_bytes() == manifest_bytes
    manifest = json.loads(manifest_bytes)
    assert manifest_bytes == det.json_bytes(manifest)
    assert manifest["public"] is False and manifest["publication_ready"] is False
    assert manifest["review_decisions"]["applied"] is False
    # The compiler marks the column, variable and year component per source.
    assert manifest["review_status_counts"]["awaitingReview"] == 6
    assert [item["licence"] for item in manifest["datasets"]][0] is None
    assert {item["redistribution"] for item in manifest["datasets"]} == {"unconfirmed"}
    assert ATTRIBUTION in (result.dist_dir / "ATTRIBUTION.md").read_text()
    for original in inputs["builds"]:
        source = json.loads((original / "manifest.json").read_bytes())
        suffix = source["slug"] + "/" + iri.segment(source["version"])
        assert (result.dist_dir / ("observations/" + suffix + ".parquet")).read_bytes() == (original / "observations.parquet").read_bytes()
        assert tree(result.dist_dir / "sdp" / suffix) == tree(original / "sdp")
        assert (result.dist_dir / "provenance/builds" / suffix / "manifest.json").read_bytes() == (original / "manifest.json").read_bytes()
        assert json.loads((result.dist_dir / ("schemaorg/" + suffix + ".jsonld")).read_bytes())["@id"] == source["dataset_iri"]
    assert before == [tree(path) for path in [*inputs["builds"], inputs["combined"].out_dir]]
    assert not review.DECISIONS_PATH.exists() and not ledger.LEDGER_PATH.exists()


def test_deterministic_bytes_order_gzip_catalog_and_checksums(inputs, monkeypatch):
    first = assemble(inputs)
    initial = tree(first.dist_dir)
    monkeypatch.setattr(release, "DIST_DIR", inputs["temporary"] / "another-dist")
    monkeypatch.setattr(release, "RELEASES_DIR", inputs["temporary"] / "another-releases")
    inputs["builds"].reverse()
    second = assemble(inputs)
    assert tree(second.dist_dir) == initial
    compressed = initial["corpus.trig.gz"]
    assert compressed[4:8] == b"\x00" * 4
    exported = ox.Store()
    exported.extend(ox.parse(gzip.decompress(compressed), format=ox.RdfFormat.TRIG, rename_blank_nodes=False))
    original = ox.Store.read_only(str(inputs["combined"].store_dir))
    assert set(original) <= set(exported)
    assert len(exported) > len(original)
    assert list(ox.parse(initial["void.ttl"], format=ox.RdfFormat.TURTLE))
    manifest = json.loads(initial["manifest.json"])
    assert manifest["graphs"] == catalog.graph_triple_counts(exported)
    assert manifest["files"] == second.files
    lines = initial["SHA256SUMS"].decode().splitlines()
    assert lines == sorted(lines, key=lambda line: line[66:])
    assert {line[66:] for line in lines} == set(initial) - {"SHA256SUMS", "manifest.json"}
    for line in lines:
        digest, name = line.split("  ", 1)
        assert det.sha256_bytes(initial[name]) == digest
    assert str(inputs["temporary"]).encode() not in initial["manifest.json"]


@pytest.mark.parametrize("value", [True, None, 0, 1, "false"])
def test_public_and_non_boolean_modes_refuse_before_any_io(value, tmp_path, monkeypatch):
    monkeypatch.setattr(release, "DIST_DIR", tmp_path / "dist")
    with pytest.raises(ValueError, match="public"):
        release.build_release(None, build_dirs=[], build_date=DATE, public=value)
    assert not (tmp_path / "dist").exists()


def test_default_public_mode_is_refused():
    with pytest.raises(ValueError, match="public"):
        release.build_release(None, build_dirs=[], build_date=DATE)


@pytest.mark.parametrize("kind", ["dist-directory", "dist-file", "dist-symlink", "record-directory", "record-file"])
def test_existing_destination_is_untouched(inputs, kind):
    target = release.dist_dir(CV) if kind.startswith("dist") else release.RELEASES_DIR / iri.segment(CV)
    target.parent.mkdir(parents=True)
    if kind.endswith("directory"):
        target.mkdir()
        (target / "sentinel").write_bytes(b"preserve exactly")
    elif kind.endswith("symlink"):
        target.symlink_to(inputs["builds"][0], target_is_directory=True)
    else:
        target.write_bytes(b"preserve exactly")
    stamp = target.lstat()
    with pytest.raises(FileExistsError):
        assemble(inputs)
    assert target.lstat() == stamp
    if kind.endswith("directory"):
        assert (target / "sentinel").read_bytes() == b"preserve exactly"
    if kind.endswith("file"):
        assert target.read_bytes() == b"preserve exactly"


@pytest.mark.parametrize("name", ["observations.parquet", "sdp/metadata/dataset.csv", "dataset.trig", "manifest.json"])
def test_corrupt_build_input_is_refused_without_outputs(inputs, name):
    path = inputs["builds"][0] / name
    path.write_bytes(path.read_bytes() + b"tampering")
    with pytest.raises(ValueError):
        assemble(inputs)
    assert_no_outputs(inputs)


@pytest.mark.parametrize("kind", ["file-link", "directory-link", "fifo", "empty-directory", "extra-file"])
def test_unsafe_or_unlisted_build_entries_refuse(inputs, kind):
    target = inputs["builds"][0] / "sdp/extra"
    if kind == "file-link":
        target.symlink_to(inputs["builds"][1] / "manifest.json")
    elif kind == "directory-link":
        target.symlink_to(inputs["builds"][1] / "sdp", target_is_directory=True)
    elif kind == "fifo":
        import os
        os.mkfifo(target)
    elif kind == "empty-directory":
        target.mkdir()
    else:
        target.write_text("unlisted")
    with pytest.raises(ValueError):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_modified_source_during_projection_refuses_and_cleans_stages(inputs, monkeypatch):
    original = schemaorg.write_dataset_jsonld
    source = inputs["builds"][0] / "sdp/metadata/dataset.csv"

    def changing(*args):
        result = original(*args)
        source.write_bytes(source.read_bytes() + b"changed")
        return result

    monkeypatch.setattr(schemaorg, "write_dataset_jsonld", changing)
    with pytest.raises(ValueError, match="dataset input changed"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_projection_failure_cleans_stages(inputs, monkeypatch):
    def failing(*args):
        raise ValueError("fixture projection failure")

    monkeypatch.setattr(schemaorg, "write_dataset_jsonld", failing)
    with pytest.raises(ValueError, match="fixture projection failure"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_second_install_failure_rolls_back_first(inputs, monkeypatch):
    move = release._release_move
    calls = []

    def failing(source, destination):
        calls.append((source, destination))
        if len(calls) == 2:
            raise OSError("fixture second-install failure")
        return move(source, destination)

    monkeypatch.setattr(release, "_release_move", failing)
    with pytest.raises(OSError, match="fixture second-install failure"):
        assemble(inputs)
    assert len(calls) == 3
    assert_no_outputs(inputs)


def test_second_move_completed_then_error_rolls_back_owned_outputs(inputs, monkeypatch):
    move = release._release_move
    calls = []

    def uncertain(source, destination):
        calls.append((source, destination))
        move(source, destination)
        if len(calls) == 2:
            raise OSError("fixture error after second rename")

    monkeypatch.setattr(release, "_release_move", uncertain)
    with pytest.raises(OSError, match="fixture error after second rename"):
        assemble(inputs)
    assert len(calls) == 4
    assert_no_outputs(inputs)


@pytest.mark.parametrize("target", ["bundle", "record"])
def test_concurrent_empty_destination_is_not_replaced(inputs, monkeypatch, target):
    move = release._release_move
    raced = []

    def racing(source, destination):
        should_race = destination == (release.dist_dir(CV) if target == "bundle" else release.RELEASES_DIR / iri.segment(CV))
        if should_race and not raced:
            destination.mkdir()
            raced.append((destination, destination.stat().st_ino))
        return move(source, destination)

    monkeypatch.setattr(release, "_release_move", racing)
    with pytest.raises(FileExistsError):
        assemble(inputs)
    path, inode = raced[0]
    assert path.is_dir() and path.stat().st_ino == inode and list(path.iterdir()) == []
    if target == "record":
        assert not release.dist_dir(CV).exists()


def update_summary(inputs, mutate):
    path = inputs["combined"].out_dir / "summary.json"
    summary = json.loads(path.read_bytes())
    mutate(summary)
    det.write_json(path, summary)


@pytest.mark.parametrize("change", ["hash", "count", "namespace", "title", "missing-vocab", "graph", "dataset", "file-hash"])
def test_false_summary_claims_refuse(inputs, change):
    def mutate(summary):
        if change == "hash":
            summary["vocabularies"]["smn"]["sha256"] = "a" * 64
        elif change == "count":
            summary["vocabularies"]["smn"]["triples"] += 1
        elif change == "namespace":
            summary["vocabularies"]["smn"]["namespace"] = "https://example.test/false/"
        elif change == "title":
            summary["vocabularies"]["smn"]["title"] = "False title not in provenance"
        elif change == "missing-vocab":
            del summary["vocabularies"]["psc"]
        elif change == "graph":
            summary["vocabulary_graphs"]["smn"] = "https://example.test/false"
        elif change == "dataset":
            summary["datasets"][0]["version"] = "different"
        else:
            summary["files"][0]["sha256"] = "0" * 64
    update_summary(inputs, mutate)
    with pytest.raises(ValueError):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_combined_dataset_quad_tampering_refuses_even_equal_count(inputs):
    store = ox.Store(str(inputs["combined"].store_dir))
    old = next(q for q in store if q.predicate == N("dcterms:title") and q.graph_name.value.endswith("/metadata"))
    store.remove(old)
    store.add(ox.Quad(old.subject, old.predicate, ox.Literal("tampered title"), old.graph_name))
    store.flush()
    del store
    with pytest.raises(ValueError, match="dataset graph differs"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_combined_result_dataset_mismatch_refuses(inputs):
    inputs["combined"].datasets = inputs["combined"].datasets[:1]
    with pytest.raises(ValueError, match="dataset set"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_duplicate_identical_build_is_deduplicated(inputs):
    inputs["builds"].append(inputs["builds"][0])
    result = assemble(inputs)
    assert len(json.loads((result.dist_dir / "manifest.json").read_bytes())["datasets"]) == 2


def test_vocabulary_adapter_matches_guard_and_exact_provenance(inputs):
    store = ox.Store.read_only(str(inputs["combined"].store_dir))
    summary = json.loads((inputs["combined"].out_dir / "summary.json").read_bytes())
    adapter = release._ReleaseVocabulary(store, summary, catalog.graph_triple_counts(store), inputs["cfg"])
    vocab = inputs["vocab"]
    terms = ["https://w3id.org/smn/broodYear", "https://w3id.org/smn/DoesNotExist",
             "https://w3id.org/psc/vocab/psc-vocabularies.ttl", "https://w3id.org/psc/vocab/concept/PSC-CV-999999",
             "https://w3id.org/psc/vocab/concept/Missing", inputs["cfg"].base + "id/source/fixture/x",
             "https://w3id.org/smn/data/dataset/test/1", "https://w3id.org/smn/profile/corpus/test"]
    assert [adapter.is_guarded(term) for term in terms] == [vocab.is_guarded(term) for term in terms]
    assert adapter.check(terms) == vocab.check(terms)
    graph = iri.corpus_graph("catalog", CV, cfg=inputs["cfg"])
    assert set(adapter.provenance(graph)) == set(vocab.provenance(graph))
    assert adapter.pins_dict() == summary["vocabularies"]
    with pytest.raises(ValueError, match="paths were not supplied"):
        adapter.provenance(graph, include_paths=True)


def test_decisions_are_exact_unapplied_provenance(inputs):
    store = ox.Store.read_only(str(inputs["combined"].store_dir))
    with config.override(inputs["cfg"]):
        item = review.review_queue(store)[0]
        review.record_decision(store, item.target, "humanAccepted", reviewer="Fixture reviewer", date=DATE,
                               path=review.DECISIONS_PATH)
    source = review.DECISIONS_PATH.read_bytes()
    result = assemble(inputs)
    assert (result.dist_dir / "decisions.csv").read_bytes() == source
    manifest = json.loads((result.dist_dir / "manifest.json").read_bytes())
    assert manifest["review_decisions"]["rows"] == 1 and manifest["review_decisions"]["applied"] is False
    assert manifest["review_status_counts"]["awaitingReview"] == 6
    assert "humanAccepted" not in manifest["review_status_counts"]


def test_selected_run_ledger_rows_need_records_and_preserve_original_cells(inputs):
    source_manifest = json.loads((inputs["builds"][0] / "manifest.json").read_bytes())
    row = ledger.LedgerRow(run_id="fixture-run", dataset=source_manifest["slug"], dataset_version=source_manifest["version"],
        date=DATE, model="fixture-model", tool_versions="salmongraph=0.1.0", agent_cost_usd=0.0, agent_wall_minutes=0.0,
        human_review_minutes=0.0)
    ledger.append_run(row, path=ledger.LEDGER_PATH)
    result = assemble(inputs)
    assert (result.dist_dir / "ledger.csv").read_bytes() == ledger.LEDGER_PATH.read_bytes()
    record = ledger.record_path(row.run_id, row.dataset, ledger.LEDGER_PATH.parent)
    assert (result.dist_dir / "provenance/runs" / row.run_id / record.name).read_bytes() == record.read_bytes()


def test_run_ledger_row_without_record_refuses(inputs):
    source_manifest = json.loads((inputs["builds"][0] / "manifest.json").read_bytes())
    row = ledger.LedgerRow(run_id="fixture-run", dataset=source_manifest["slug"], dataset_version=source_manifest["version"],
        date=DATE, model="fixture-model", tool_versions="salmongraph=0.1.0", agent_cost_usd=0.0, agent_wall_minutes=0.0,
        human_review_minutes=0.0)
    ledger.append_run(row, path=ledger.LEDGER_PATH)
    ledger.record_path(row.run_id, row.dataset, ledger.LEDGER_PATH.parent).unlink()
    with pytest.raises(ValueError, match="no authoritative record"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_staged_verifier_failure_cleans_stages(inputs, monkeypatch):
    monkeypatch.setattr(release, "verify_release", lambda path: ["fixture inventory failure"])
    with pytest.raises(ValueError, match="staged bundle failed verification"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_decision_snapshot_change_refuses(inputs, monkeypatch):
    records = release._release_records

    def changing(root):
        result = records(root)
        review.DECISIONS_PATH.parent.mkdir(exist_ok=True)
        review.DECISIONS_PATH.write_bytes(det.csv_bytes(review.DECISION_COLUMNS, []))
        return result

    monkeypatch.setattr(release, "_release_records", changing)
    with pytest.raises(ValueError, match="decision ledger changed"):
        assemble(inputs)
    assert_no_outputs(inputs)


@pytest.mark.parametrize("source", ["decisions", "ledger"])
def test_symlink_ledgers_are_not_opened(inputs, source):
    path = review.DECISIONS_PATH if source == "decisions" else ledger.LEDGER_PATH
    path.parent.mkdir(parents=True)
    path.symlink_to(inputs["builds"][0] / "manifest.json")
    with pytest.raises(ValueError, match="unsafe or unreadable ledger"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_same_count_shared_store_edit_refuses(inputs):
    store = ox.Store(str(inputs["combined"].store_dir))
    graph = N(inputs["combined"].graphs["quality"])
    old = next(store.quads_for_pattern(None, N("dcterms:date"), None, graph))
    store.remove(old)
    store.add(ox.Quad(old.subject, old.predicate, ox.Literal("1900-01-01", datatype=N("xsd:date")), graph))
    store.flush()
    del store
    with pytest.raises(ValueError, match="shared graphs differ"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_unsafe_store_entry_refuses_before_oxigraph_opens_it(inputs):
    (inputs["combined"].store_dir / "outside-link").symlink_to(inputs["builds"][0] / "manifest.json")
    with pytest.raises(ValueError, match="symlink or special"):
        assemble(inputs)
    assert_no_outputs(inputs)


def test_explicit_empty_named_graph_refuses_instead_of_losing_its_identity(inputs):
    graph = inputs["combined"].graphs["membership"]
    store = ox.Store(str(inputs["combined"].store_dir))
    assert N(graph) not in set(store.named_graphs())
    store.add_graph(N(graph))
    store.flush()
    del store
    update_summary(inputs, lambda summary: summary["quads"]["per_graph"].update({graph: 0}))
    with pytest.raises(ValueError, match="explicitly empty named graphs"):
        assemble(inputs)
    assert_no_outputs(inputs)


@pytest.mark.parametrize("build_date", [None, "20261024", "2026-02-30", "2026-1-01"])
def test_invalid_explicit_date_refuses(inputs, build_date):
    with pytest.raises(ValueError):
        release.build_release(inputs["combined"], build_dirs=inputs["builds"], build_date=build_date, public=False)
    assert_no_outputs(inputs)


def test_unsupported_no_replace_platform_preserves_stage(tmp_path, monkeypatch):
    import sys
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    monkeypatch.setattr(sys, "platform", "unsupported-fixture")
    with pytest.raises(ValueError, match="unavailable on this platform"):
        release._release_move(source, destination)
    assert source.is_dir() and not destination.exists()
