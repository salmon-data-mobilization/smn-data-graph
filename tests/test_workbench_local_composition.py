"""One genuine synthetic local workflow; no rights, science or bridge acceptance.

The private release is a portable file bundle, not an Oxigraph store. Query
and constructed MCP tools inspect the SAME original combined native store.
Fictional decision rows below are test records and remain unapplied.
"""

from __future__ import annotations

from dataclasses import asdict
import gc
import gzip
import hashlib
import json
import socket

import pyoxigraph as ox
import pytest
from mcp.server.mcpserver import MCPServer

from test_combine import DATE, EFS, _build, _spec, _vocab
from test_mcp_inspection_local import call
from salmongraph import __main__ as cli, catalog, combine, config, iri, ledger, review
from salmongraph import release
from salmongraph.executor import AgentRun
from salmongraph.graph import N, RDF_REIFIES
from salmongraph.io import det
from salmongraph.serve import mcp_server, sparql_server


def _snapshot(root):
    """Keep byte/mode/mtime evidence; reading may change access-related times."""
    return {path.relative_to(root).as_posix(): (
        path.stat().st_mode, path.stat().st_size, path.stat().st_mtime_ns,
        hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
        for path in [root, *sorted(root.rglob("*"))]}


def test_genuine_private_release_cli_and_original_store_inspection_compose(tmp_path, monkeypatch, capsys):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("composition must remain offline, transport-free and decision-unapplied")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                 "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    monkeypatch.setattr(MCPServer, "run", forbidden)
    monkeypatch.setenv("SALMONGRAPH_OFFLINE", "1")
    monkeypatch.setenv("METASALMONPY_SDP_SCHEMA_SOURCE", "vendored")

    inputs = tmp_path / "inputs"
    decisions = inputs / "reviews/decisions.csv"
    monkeypatch.setattr(review, "DECISIONS_PATH", decisions)
    monkeypatch.setattr(ledger, "LEDGER_PATH", inputs / "runs/ledger.csv")
    monkeypatch.setattr(release, "DIST_DIR", tmp_path / "private-dist")
    monkeypatch.setattr(release, "RELEASES_DIR", tmp_path / "private-releases")
    cfg = config.Config(base="https://example.invalid/workbench-composition/")
    slug, version, corpus_version = "composition-fixture", "source v1/2", "composition v1/2"

    with config.override(cfg):
        vocab = _vocab(inputs / "vocab", cfg)
        document, csv_text = _spec(
            slug, version, "composition-fixture", {"count": EFS},
            [("001", 2000, 7), ("NA", 2001, 8)],
            marks={"count": {"aspect": "measure-counts", "confidence": "high",
                             "evidence": ["Fictional pending interpretation; software fixture only."]}})
        document["source"]["licence"] = None
        document["source"]["attribution"] = "Fictional composition source; no publication approval."
        built = _build(inputs / "dataset", vocab, document, csv_text,
                       run=AgentRun("composition-fixture", "fictional-model", DATE))
        combined = combine.combine([built], corpus_version=corpus_version, build_date=DATE,
                                   vocab=vocab, out_dir=inputs / "combined")
        dataset = iri.dataset(slug, version)
        build_manifest = json.loads((built / "manifest.json").read_bytes())
        summary = json.loads(combined.files["summary.json"].read_bytes())
        source_pins = vocab.pins_dict()
        # Builds retain a portable local path; corpus/release pins intentionally omit it.
        expected_pins = {key: {field: value for field, value in pin.items() if field != "path"}
                         for key, pin in source_pins.items()}
        assert combined.datasets == [dataset] == [build_manifest["dataset_iri"]]
        assert build_manifest["vocabularies"] == source_pins
        assert summary["vocabularies"] == expected_pins
        assert set(summary["datasets"][0]["vocabulary_pins"].values()) == {"same"}

        native = ox.Store.read_only(str(combined.store_dir))
        original_quads = set(native)
        pending = review.review_queue(native)
        assert pending and all(row.status == "awaitingReview" for row in pending)
        assert all(row.criticality == "critical" for row in pending)
        target = pending[0].target
        statement, = (q.object for q in native
                      if q.subject == N(target) and q.predicate == N(RDF_REIFIES))
        assert isinstance(statement, ox.Triple)
        assert not any((q.subject, q.predicate, q.object) == tuple(statement) for q in native)
        # This is a fictional ledger entry, not human approval. Nothing applies it.
        review.record_decision(native, target, "humanAccepted", reviewer="Fictional composition reviewer",
                               date=DATE, path=decisions)
        del native
        gc.collect()
        for name in ("apply_ledger", "apply_decisions", "materialise_views", "convert_legacy_statements"):
            monkeypatch.setattr(review, name, forbidden)
        before_inputs = _snapshot(inputs)

        result = release.build_release(combined, build_dirs=[built], build_date=DATE, public=False)
        assert result.public is False and result.excluded == []
        manifest_bytes = (result.dist_dir / "manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes)
        assert result.manifest_path.read_bytes() == manifest_bytes
        assert manifest["vocab_pins"] == expected_pins
        entry, = manifest["datasets"]
        assert (entry["iri"], entry["slug"], entry["version"]) == (dataset, slug, version)
        assert entry["build_manifest_sha256"] == det.sha256_file(built / "manifest.json")
        assert entry["licence"] is None and entry["redistribution"] == "unconfirmed"
        assert manifest["public"] is False and manifest["publication_ready"] is False
        assert manifest["scientific_review"] == "not performed"
        assert manifest["review_decisions"]["applied"] is False
        assert manifest["review_decisions"]["rows"] == 1
        assert (result.dist_dir / "decisions.csv").read_bytes() == decisions.read_bytes()
        assert manifest["review_status_counts"]["awaitingReview"] == len(pending)
        assert "humanAccepted" not in manifest["review_status_counts"]

        suffix = slug + "/" + iri.segment(version)
        assert (result.dist_dir / ("observations/" + suffix + ".parquet")).read_bytes() == (
            built / "observations.parquet").read_bytes()
        assert {p.relative_to(built / "sdp"): p.read_bytes() for p in (built / "sdp").rglob("*") if p.is_file()} == {
            p.relative_to(result.dist_dir / "sdp" / suffix): p.read_bytes()
            for p in (result.dist_dir / "sdp" / suffix).rglob("*") if p.is_file()}
        assert json.loads((result.dist_dir / ("schemaorg/" + suffix + ".jsonld")).read_bytes())["@id"] == dataset

        # Exercise the real CLI boundary over the release's supplied inventory.
        assert cli.main(["verify-release", str(result.dist_dir)]) == 0
        output = capsys.readouterr()
        assert output.err == ""
        assert json.loads(output.out) == {"command": "verify-release", "ok": True, "problems": []}

        # Read the portable serialization to check catalog membership/pins, not as a native store.
        exported = ox.Store()
        exported.extend(ox.parse(gzip.decompress((result.dist_dir / "corpus.trig.gz").read_bytes()),
                                 format=ox.RdfFormat.TRIG, rename_blank_nodes=False))
        assert original_quads <= set(exported)
        assert manifest["graphs"] == catalog.graph_triple_counts(exported)
        catalog_graph = N(iri.corpus_graph("catalog", corpus_version))
        assert ox.Quad(N(iri.release(corpus_version)), N("void:subset"), N(dataset), catalog_graph) in exported
        assert {vocab.graph_iri(key) for key in expected_pins} <= {g.value for g in exported.named_graphs()}
        assert not (result.dist_dir / "store").exists()
        before_bundle = _snapshot(result.dist_dir)
        with pytest.raises(ValueError, match="read-only Oxigraph store"):
            sparql_server.query(result.dist_dir, "ASK {}")

        # Both inspection surfaces use the original combined.store_dir, never the bundle.
        dataset_query = f"SELECT ?dataset WHERE {{ ?dataset a <{N('dcat:Dataset').value}> }} ORDER BY ?dataset"
        ids = sparql_server.query(combined.store_dir, dataset_query)
        assert ids["results"]["bindings"] == [{"dataset": {"type": "uri", "value": dataset}}]
        binding_query = f"ASK {{ {statement.subject} {statement.predicate} {statement.object} }}"
        status_query = f"SELECT ?status WHERE {{ <{target}> <{cfg.profile_base}reviewStatus> ?status }}"
        server = mcp_server.build_server(combined.store_dir, None, name="synthetic composition inspection")
        datasets = call(server, "datasets")
        assert datasets["view"] == "reviewed" and datasets["total"] == datasets["returned"] == 1
        assert datasets["datasets"][0]["iri"] == dataset
        described = call(server, "describe", iri=dataset)
        assert described["view"] == "reviewed" and described["iri"] == dataset and described["total"] > 0
        queue = call(server, "review_queue")
        assert queue["view"] == "full" and queue["items"] == [asdict(row) for row in pending]
        for view in ("reviewed", "full"):
            # Full exposes recorded evidence; it cannot invent a pending live binding.
            assert sparql_server.query(combined.store_dir, binding_query, view=view) == {"head": {}, "boolean": False}
            inspected = call(server, "sparql", query=status_query, view=view)
            assert inspected["view"] == view
            assert inspected["result"]["results"]["bindings"] == [{
                "status": {"type": "uri", "value": cfg.profile_base + "awaitingReview"}}]

        with pytest.raises(ValueError, match="public release assembly is unsupported"):
            release.build_release(combined, build_dirs=[built], build_date=DATE, public=True)
        assert _snapshot(inputs) == before_inputs
        assert _snapshot(result.dist_dir) == before_bundle
        assert (inputs / "dataset/raw/source.csv").read_text() == csv_text
        assert not ledger.LEDGER_PATH.exists()
        assert attempts == []
