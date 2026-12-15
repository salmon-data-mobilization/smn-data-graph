"""Synthetic build/compiler/admission contracts for optional observation RDF."""
from __future__ import annotations

import json

import pyarrow.parquet as pq
import pyoxigraph as ox

from test_build import run, vocab
from salmongraph.graph import N


def test_default_keeps_numeric_rows_in_parquet_and_schema_in_graph(tmp_path, vocab):
    _, _, result = run(tmp_path, vocab)
    manifest = json.loads((result.out_dir / "manifest.json").read_text())
    report = json.loads((result.out_dir / "report.json").read_text())
    quads = list(ox.parse(input=(result.out_dir / "dataset.trig").read_bytes(), format=ox.RdfFormat.TRIG))
    assert manifest["schema"] == "salmongraph-build/2"
    assert manifest["observations"] == 2
    assert manifest["observation_representation"] == {"mode": "parquet-only", "rdf_observations": 0}
    assert report["observation_representation"] == manifest["observation_representation"]
    assert pq.read_table(result.out_dir / "observations.parquet")["value"].to_pylist() == [0.0, -99.0]
    assert any(q.predicate == N("rdf:type") and q.object == N("qb:DataStructureDefinition") for q in quads)
    assert not any(q.predicate == N("rdf:type") and q.object in {N("qb:Observation"), N("sosa:Observation")} for q in quads)
    assert not any(q.predicate == N("sosa:hasSimpleResult") for q in quads)


def test_explicit_opt_in_records_real_rdf_count_without_changing_parquet(tmp_path, vocab):
    plain = tmp_path / "plain"; plain.mkdir()
    rdf = tmp_path / "rdf"; rdf.mkdir()
    _, _, default = run(plain, vocab)
    _, _, opted = run(rdf, vocab, observation_rdf=True)
    manifest = json.loads((opted.out_dir / "manifest.json").read_text())
    quads = list(ox.parse(input=(opted.out_dir / "dataset.trig").read_bytes(), format=ox.RdfFormat.TRIG))
    ids = {q.subject.value for q in quads if q.predicate == N("rdf:type") and q.object == N("qb:Observation")}
    assert len(ids) == 2
    assert manifest["observation_representation"] == {"mode": "parquet-and-rdf", "rdf_observations": 2}
    assert ids == set(pq.read_table(opted.out_dir / "observations.parquet")["obs_iri"].to_pylist())
    assert (default.out_dir / "observations.parquet").read_bytes() == (opted.out_dir / "observations.parquet").read_bytes()


def test_new_default_build_loads_idempotently_without_materializing_rows(tmp_path, vocab):
    from salmongraph.combine import load_dataset_build
    _, _, built = run(tmp_path, vocab)
    store = ox.Store()
    manifest = load_dataset_build(store, built.out_dir)
    first = set(store)
    assert len(first) == built.quads
    assert manifest["observation_representation"]["rdf_observations"] == 0
    assert load_dataset_build(store, built.out_dir) == manifest
    assert set(store) == first
