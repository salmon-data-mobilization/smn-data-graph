"""Corpus assembly and cross-source checks over genuine tiny builds.

Every dataset here is built by the real executor (SDK round trip, SHACL,
Parquet) from fictional fixture rows, so the numbers are software fixtures,
not salmon evidence. The fixture vocabularies declare fictional PSC test
concepts; the negative controls use IRIs no vocabulary will ever declare.
No test reaches the network.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
import shutil
import socket

import pyoxigraph as ox
import pytest
import yaml

from conftest import tiny_sources
from salmongraph import combine, config, identity, iri, provenance, review, validate
from salmongraph.config import GCDFO_NS, SMN_NS, STATIC_NS
from salmongraph.executor import AgentRun, build_dataset
from salmongraph.graph import RDF_REIFIES, N

REIFIES = N(RDF_REIFIES)
from salmongraph.io import det
from salmongraph.spec import load_spec
from salmongraph.vocab import VocabIndex

FIX = Path(__file__).resolve().parent / "fixtures" / "salmongraph"
IDFIX = FIX / "identity"
SDG = "https://w3id.org/smn-data-graph/"      # the binding instance base: its own root, not under smn
CV = "2026.10.27"
DATE = "2026-10-24"
SKOS = STATIC_NS["skos"]
SEMAPV = STATIC_NS["semapv"]
PSC = "https://w3id.org/psc/vocab/concept/"
EFS, TOTAL, ESCAPEMENT = PSC + "PSC-CV-999999", PSC + "PSC-CV-999998", PSC + "PSC-CV-999997"
REGISTER = "https://example.test/registers/fixture-crosswalk/v1"
SET = "fixture-src-ref"
RUN = AgentRun("fixture-combine-run", "fixture-model", "2026-10-23")
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("combine tests must be offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    yield
    assert attempts == []


def _vocab(root: Path, cfg: config.Config) -> VocabIndex:
    """Identity fixture smn/gcdfo plus year bases, and three fictional PSC test concepts."""
    root.mkdir(parents=True, exist_ok=True)
    smn = root / "smn.ttl"
    smn.write_text((IDFIX / "identity-smn.ttl").read_text() + "\n" + "\n".join(
        f"<{SMN_NS}{term}> a <http://www.w3.org/2002/07/owl#DatatypeProperty> ."
        for term in ("broodYear", "returnYear")) + "\n")
    gcdfo = root / "gcdfo.ttl"
    gcdfo.write_text((IDFIX / "identity-gcdfo.ttl").read_text())
    psc = root / "psc.ttl"
    psc.write_text((FIX / "tiny-psc.ttl").read_text() + "\n" + "\n".join(
        f"<{iri_}> a <http://www.w3.org/2004/02/skos/core#Concept> ." for iri_ in (TOTAL, ESCAPEMENT)) + "\n")
    paths = {"smn": smn, "gcdfo": gcdfo, "psc": psc}
    sources = [replace(source, path=paths[source.key]) for source in tiny_sources()]
    return VocabIndex(sources, cfg=cfg, offline=True)


def _spec(slug, version, authority, measures, rows, checks=(), marks=None):
    names = list(measures)
    columns = [{"name": "stock", "role": "identifier", "datatype": "string"},
               {"name": "year", "role": "dimension", "datatype": "integer"}]
    columns += [{"name": m, "role": "measure", "datatype": "number", "concept": measures[m],
                 "unit": "unit:NUM", "year_basis": "smn:broodYear",
                 **({"mark": (marks or {})[m]} if m in (marks or {}) else {})} for m in names]
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(["stock", "year", *names])
    for row in rows:
        writer.writerow([row[0], row[1], *row[2:]])
    document = {
        "spec_version": 1, "slug": slug, "version": version,
        "title": f"Fictional {slug}", "description": "Software fixture rows, not biological evidence.",
        "source": {"publisher": "Fixture authority", "landing_page": f"https://example.test/{slug}",
                   "licence": "https://creativecommons.org/licenses/by/4.0/", "redistribution": "unconfirmed",
                   "attribution": "Fixture attribution",
                   "files": [{"name": "source.csv", "url": f"https://example.test/{slug}.csv", "sha256": "0" * 64}]},
        "parser": "csv",
        "tables": [{"id": "series", "file": "source.csv", "keys": ["stock", "year"], "columns": columns}],
        "identity": [{"table": "series", "column": "stock", "kind": "stock", "authority": authority}],
        "observations": [{"table": "series", "key": ["stock", "year"], "dimensions": ["stock", "year"],
                          "year_column": "year", "measures": names}],
        "cross_source_checks": [dict(c) for c in checks],
    }
    return document, text.getvalue()


def _check(check_id, other, measure, other_measure, tolerance=0.005):
    return {"id": check_id, "other": other, "join": "stock", "measure": measure,
            "other_measure": other_measure, "tolerance": tolerance,
            "expect": "A hypothesis to test, not an established equivalence."}


def _build(root: Path, vocab: VocabIndex, document, csv_text, run=None) -> Path:
    raw = root / "raw"
    raw.mkdir(parents=True)
    (raw / "source.csv").write_text(csv_text)
    document = json.loads(json.dumps(document))
    document["source"]["files"][0]["sha256"] = hashlib.sha256((raw / "source.csv").read_bytes()).hexdigest()
    path = root / "spec.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False))
    with config.override(vocab.cfg):
        result = build_dataset(load_spec(path), build_date=DATE, vocab=vocab, raw_dir=raw, out_dir=root / "build",
                               run=run)
    return result.out_dir


REFERENCE_ROWS = [("A", 2000, 100, 200), ("A", 2001, 200, 400), ("A", 2002, 300, 600), ("A", 2003, 400, 800),
                  ("B", 2000, 50, 100), ("B", 2001, 60, 120), ("C", 2000, 1000, 2000), ("C", 2001, 1100, 2200)]
SOURCE_ROWS = [("101", 2000, 100), ("101", 2001, 200), ("101", 2002, 301), ("101", 2003, 500),
               ("102", 2000, 50), ("102", 2001, 61), ("103", 2000, 70), ("104", 2000, 300), ("104", 2001, 330)]
SOURCE_CHECKS = (_check("escapement-vs-efs", "fixture-reference", "escapement", "efs"),
                 _check("escapement-vs-total", "fixture-reference", "escapement", "total"))
# Same identity nodes as the reference (one authority); two observations with equal values.
THIRD_ROWS = [("A", 2000, 100), ("A", 2001, 100)]


@pytest.fixture(scope="module")
def corpus_inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("combine-inputs")
    cfg = config.Config(base=SDG)
    vocab = _vocab(root / "vocab", cfg)
    builds = {}
    for name, (document, text) in {
        "reference": _spec("fixture-reference", "2026.01", "fixture-ref", {"efs": EFS, "total": TOTAL}, REFERENCE_ROWS),
        "source": _spec("fixture-source", "2026.02", "fixture-src", {"escapement": ESCAPEMENT}, SOURCE_ROWS,
                        SOURCE_CHECKS),
        "third": _spec("fixture-third", "2026.03", "fixture-ref", {"count": ESCAPEMENT}, THIRD_ROWS,
                       (_check("count-vs-efs", "fixture-reference", "count", "efs"),)),
        "second-reference": _spec("fixture-reference-two", "2026.04", "fixture-ref2", {"efs": EFS},
                                  [("A2", 2000, 100), ("A2", 2001, 200)]),
        "source-two-references": _spec(
            "fixture-source", "2026.05", "fixture-src", {"escapement": ESCAPEMENT}, SOURCE_ROWS,
            SOURCE_CHECKS + (_check("escapement-vs-two", "fixture-reference-two", "escapement", "efs"),)),
        "marked-source": _spec(
            "fixture-source", "2026.06", "fixture-src", {"escapement": ESCAPEMENT}, SOURCE_ROWS, SOURCE_CHECKS,
            marks={"escapement": {"aspect": "measure-counts", "confidence": "high",
                                  "evidence": ["Fixture agent reading of what the column counts; needs review."]}}),
    }.items():
        builds[name] = _build(root / name, vocab, document, text, run=RUN if name == "marked-source" else None)
    return {"vocab": vocab, "cfg": cfg, "builds": builds, "root": root}


@pytest.fixture
def cfg(corpus_inputs):
    with config.override(corpus_inputs["cfg"]) as c:
        yield c


def node(authority, local):
    return iri.ident("stock", authority, local)


def published(subject, predicate, obj, *, register=REGISTER, mapping_set=SET):
    return identity.CrosswalkRow(subject, predicate, obj, mapping_set, register, "v1",
                                 SEMAPV + "ManualMappingCuration", (f"{register} row {subject} -> {obj}",))


def proposal(subject, predicate, obj, *, mapping_set=SET, run=RUN):
    return combine.CrosswalkProposal(subject, predicate, obj, mapping_set, run, "high",
                                     ("Fixture totals agree for one of two shared years.",), 0.5)


def standard_crosswalks():
    return [published(node("fixture-src", "101"), "skos:closeMatch", node("fixture-ref", "A")),
            published(node("fixture-src", "104"), "skos:broadMatch", node("fixture-ref", "C")),
            proposal(node("fixture-src", "102"), "skos:closeMatch", node("fixture-ref", "B"))]


def run(corpus_inputs, tmp_path, names=("reference", "source"), *, out="corpus", crosswalks=None, **kwargs):
    builds = [corpus_inputs["builds"][n] for n in names]
    return combine.combine(builds, corpus_version=CV, build_date=DATE, vocab=corpus_inputs["vocab"],
                           out_dir=tmp_path / out,
                           crosswalks=standard_crosswalks() if crosswalks is None else crosswalks, **kwargs)


def outputs(result):
    return {name: (result.out_dir / name).read_bytes()
            for name in ("shared.trig", "crosswalk.sssom.tsv", "checks.json", "summary.json")}


def checks(result):
    return json.loads((result.out_dir / "checks.json").read_text())


def unit(data, check_id):
    (found,) = [u for u in data["checks"] if u["check"]["id"] == check_id]
    return found


def pair(found, source_node):
    (p,) = [p for p in found["pairs"] if p["source_node"] == source_node]
    return p


def disk_store(result):
    store = ox.Store()
    store.extend(ox.Store.read_only(str(result.store_dir)))
    return store


# ==========================================================================
# Assembly
# ==========================================================================

def test_combine_writes_the_corpus_layout_from_verified_builds(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path)
    assert set(p.name for p in result.out_dir.iterdir()) == set(combine.CORPUS_FILES)
    assert result.store_dir.is_dir() and result.files["checks.json"].is_file()
    assert result.datasets == sorted([iri.dataset("fixture-reference", "2026.01"),
                                      iri.dataset("fixture-source", "2026.02")])
    assert result.graphs == {name: iri.corpus_graph(name, CV) for name in
                             ("crosswalk", "identity", "membership", "quality", "vocab-pins")}
    store = disk_store(result)
    assert len(store) == result.quads
    graphs = {g.value for g in store.named_graphs()}
    for build in ("reference", "source"):
        manifest = json.loads((corpus_inputs["builds"][build] / "manifest.json").read_text())
        assert set(manifest["quad_counts"]) <= graphs
    assert {corpus_inputs["vocab"].graph_iri(k) for k in ("smn", "gcdfo", "psc")} <= graphs
    summary = json.loads(result.files["summary.json"].read_text())
    assert summary["corpus_version"] == CV and summary["publication_ready"] is False
    assert summary["quads"]["total"] == result.quads
    assert summary["identity_nodes"]["fixture-ref"] == {"stock": 3}
    assert summary["identity_nodes"]["fixture-src"] == {"stock": 4}
    assert summary["crosswalk_links"]["live"] == {"skos:broadMatch": 1, "skos:closeMatch": 1}
    assert summary["crosswalk_links"]["awaitingReview"] == {"skos:closeMatch": 1}
    assert result.crosswalk_links == {"skos:broadMatch": 1, "skos:closeMatch": 1}
    assert result.pending_links == {"skos:closeMatch": 1}
    assert summary["term_gaps"]["status"] == "not_available"
    files = {item["path"]: item for item in summary["files"]}
    for name in ("checks.json", "crosswalk.sssom.tsv", "shared.trig"):
        assert files[name]["sha256"] == det.sha256_file(result.out_dir / name)
    # shared.trig holds the shared graphs only, and the store holds them too.
    shared = list(ox.parse(input=result.files["shared.trig"].read_bytes(), format=ox.RdfFormat.TRIG))
    assert {q.graph_name.value for q in shared} <= set(result.graphs.values())
    assert set(shared) <= set(store)
    assert validate.validate(shared).conforms


def test_vocabulary_pins_and_combine_provenance_are_recorded(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path)
    store = disk_store(result)
    pins = ox.NamedNode(result.graphs["vocab-pins"])
    vocab = corpus_inputs["vocab"]
    for key in ("smn", "gcdfo", "psc"):
        assert ox.Quad(N(vocab.graph_iri(key)), N("rdf:type"), N("prov:Entity"), pins) in store
    T = provenance.terms()
    assert ox.Quad(N(T.review_status), N("rdf:type"), N("owl:ObjectProperty"), pins) in store
    activity = N(iri.activity("combine", CV))
    quality = ox.NamedNode(result.graphs["quality"])
    used = {q.object.value for q in store.quads_for_pattern(activity, N("prov:used"), None, quality)}
    assert set(result.datasets) <= used
    dates = {q.object for q in store.quads_for_pattern(activity, N("dcterms:date"), None, quality)}
    assert dates == {ox.Literal(DATE, datatype=N("xsd:date"))}


def test_outputs_are_byte_reproducible_and_portable(corpus_inputs, tmp_path, cfg):
    first = run(corpus_inputs, tmp_path, out="first")
    reordered = list(reversed(standard_crosswalks()))
    second = combine.combine([corpus_inputs["builds"][n] for n in ("source", "reference")], corpus_version=CV,
                             build_date=DATE, vocab=corpus_inputs["vocab"], out_dir=tmp_path / "second",
                             crosswalks=reordered)
    assert outputs(first) == outputs(second)
    for payload in outputs(first).values():
        assert str(tmp_path).encode() not in payload
        assert str(corpus_inputs["root"]).encode() not in payload
    # A rerun into the same recognised output replaces it with the same bytes.
    again = run(corpus_inputs, tmp_path, out="first")
    assert outputs(again) == outputs(first)
    assert not list(tmp_path.glob(".salmongraph-corpus-*"))


# ==========================================================================
# Crosswalks: S4, S5, E6
# ==========================================================================

def test_agent_proposals_are_statement_only_and_published_rows_are_live(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path)
    store = disk_store(result)
    xg = ox.NamedNode(result.graphs["crosswalk"])
    s, o = N(node("fixture-src", "102")), N(node("fixture-ref", "B"))
    close = N(SKOS + "closeMatch")
    # The pending equivalence is a triple in no graph, in either direction.
    assert not list(store.quads_for_pattern(s, close, o, None))
    assert not list(store.quads_for_pattern(o, close, s, None))
    reifier = N(iri.xwalk(SET, iri.stable_key(s.value, close.value, o.value)))
    assert ox.Quad(reifier, REIFIES, ox.Triple(s, close, o), xg) in store
    assert ox.Quad(reifier, N("sssom:mapping_justification"), N(SEMAPV + "AgentBasedMatching"), xg) in store
    T = provenance.terms()
    assert ox.Quad(reifier, N(T.review_status), N(T.values["awaitingReview"]), xg) in store
    assert ox.Quad(reifier, N(T.criticality), N(T.values["critical"]), xg) in store
    queue = review.review_queue(store, graphs=[result.graphs["crosswalk"]])
    assert [item.target for item in queue] == [reifier.value]
    assert queue[0].suggested_decision == "" and queue[0].criticality == "critical"
    # The published rows are asserted with their source and no D6 marks.
    a, b = N(node("fixture-src", "101")), N(node("fixture-ref", "A"))
    assert ox.Quad(a, close, b, xg) in store
    (published_reifier,) = [q.subject for q in store.quads_for_pattern(None, REIFIES, ox.Triple(a, close, b), xg)]
    assert ox.Quad(published_reifier, N("dcterms:source"), N(REGISTER), xg) in store
    assert not list(store.quads_for_pattern(published_reifier, N(T.review_status), None, None))
    # No agent-made link is live anywhere, and nothing reaches past the gate.
    assert review.status_counts(store) == {"awaitingReview": 1}


def test_sssom_lists_only_live_links_keyed_by_their_reifiers(corpus_inputs, tmp_path, cfg):
    from metasalmonpy import sssom
    result = run(corpus_inputs, tmp_path)
    mapping_set = sssom.read_sssom_mapping_set(result.files["crosswalk.sssom.tsv"])
    rows = mapping_set.mappings.to_dict("records")
    assert {(r["subject_id"], r["predicate_id"], r["object_id"]) for r in rows} == {
        (node("fixture-src", "101"), "skos:closeMatch", node("fixture-ref", "A")),
        (node("fixture-src", "104"), "skos:broadMatch", node("fixture-ref", "C"))}
    assert all(r["mapping_justification"] == "semapv:ManualMappingCuration" for r in rows)
    assert all(r["record_id"].startswith(SDG + "xwalk/" + SET + "/") for r in rows)
    assert all(r["mapping_source"] == REGISTER for r in rows)
    assert node("fixture-ref", "B") not in result.files["crosswalk.sssom.tsv"].read_text()
    assert mapping_set.metadata["mapping_set_id"] == result.graphs["crosswalk"]
    assert mapping_set.metadata["mapping_set_version"] == CV


def test_exact_match_is_never_an_agent_proposal(corpus_inputs, tmp_path, cfg):
    crosswalks = [proposal(node("fixture-src", "101"), "skos:exactMatch", node("fixture-ref", "A"))]
    with pytest.raises(ValueError, match="exactMatch"):
        run(corpus_inputs, tmp_path, crosswalks=crosswalks)
    assert not (tmp_path / "corpus").exists()


def test_a_published_row_cannot_assert_a_pending_proposal(corpus_inputs, tmp_path, cfg):
    s, o = node("fixture-src", "102"), node("fixture-ref", "B")
    with pytest.raises(ValueError, match="awaiting review|already asserted"):
        run(corpus_inputs, tmp_path, crosswalks=[proposal(s, "skos:closeMatch", o),
                                                 published(o, "skos:closeMatch", s)])
    assert not (tmp_path / "corpus").exists()


def test_numbers_never_create_or_upgrade_a_link(corpus_inputs, tmp_path, cfg):
    # fixture-third agrees with the reference within tolerance; no link appears.
    result = run(corpus_inputs, tmp_path, ("reference", "source", "third"))
    store = disk_store(result)
    xg = ox.NamedNode(result.graphs["crosswalk"])
    exact = N(SKOS + "exactMatch")
    assert not list(store.quads_for_pattern(None, exact, None, None))
    reified = [q.object for q in store.quads_for_pattern(None, REIFIES, None, xg)]
    assert len(reified) == 3 and all(t.predicate != exact for t in reified)


def test_assertion_keys_are_content_hashes_with_the_mapping_set(corpus_inputs, tmp_path, cfg):
    s, o = node("fixture-src", "102"), node("fixture-ref", "B")
    key = combine.assertion_key(s, "skos:closeMatch", o, SET)
    assert key == hashlib.sha256("\x1f".join([SET, s, SKOS + "closeMatch", o]).encode()).hexdigest()
    assert key != combine.assertion_key(s, "skos:closeMatch", o, "another-set")
    assert key != combine.assertion_key(o, "skos:closeMatch", s, SET)
    first = checks(run(corpus_inputs, tmp_path, out="first"))
    # A different proposal set (another link added) leaves this key and reifier unchanged.
    extra = standard_crosswalks() + [proposal(node("fixture-src", "103"), "skos:relatedMatch", node("fixture-ref", "B"))]
    second = checks(run(corpus_inputs, tmp_path, out="second", crosswalks=extra))
    for data in (first, second):
        link = pair(unit(data, "escapement-vs-efs"), s)["link"]
        assert link["assertion_key"] == key and link["state"] == "awaitingReview"
        assert link["reifier"] == iri.xwalk(SET, iri.stable_key(s, SKOS + "closeMatch", o))


# ==========================================================================
# Cross-source checks: one reference per stock (E10), dedupe on identity (E1)
# ==========================================================================

def test_checks_join_through_the_crosswalk_with_one_reference_per_stock(corpus_inputs, tmp_path, cfg):
    data = checks(run(corpus_inputs, tmp_path))
    efs = unit(data, "escapement-vs-efs")
    assert efs["status"] == "run" and efs["reference"] == iri.dataset("fixture-reference", "2026.01")
    assert efs["source_column"] == iri.column("fixture-source", "2026.02", "series", "escapement")
    assert efs["reference_column"] == iri.column("fixture-reference", "2026.01", "series", "efs")
    assert efs["unmatched"] == [node("fixture-src", "103")]
    live = pair(efs, node("fixture-src", "101"))
    assert live["reference_node"] == node("fixture-ref", "A") and live["kind"] == "equivalence"
    assert live["link"]["state"] == "live" and live["provisional"] is False
    assert (live["years"], live["within"], live["share_within"]) == (4, 3, 0.75)
    assert [c["within_tolerance"] for c in live["comparisons"]] == [True, True, True, False]
    assert live["comparisons"][3]["relative_difference"] == 0.25
    pending = pair(efs, node("fixture-src", "102"))
    assert pending["link"]["state"] == "awaitingReview" and pending["provisional"] is True
    assert (pending["years"], pending["within"]) == (2, 1)
    aggregate = pair(efs, node("fixture-src", "104"))
    assert aggregate["kind"] == "aggregate" and aggregate["link"]["predicate"] == SKOS + "broadMatch"
    assert aggregate["within"] == 0
    # Only declared source -> reference pairs ran; nothing compares every pair.
    assert {(u["source"], u["reference"]) for u in data["checks"]} == {
        (iri.dataset("fixture-source", "2026.02"), iri.dataset("fixture-reference", "2026.01"))}


def test_discrepancies_are_explained_and_annotated_only_through_live_joins(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path)
    data = checks(result)
    found = {(d["check"], d["source_obs"].split("/")[-3], d["year"]): d["explanation"] for d in data["discrepancies"]}
    assert found == {
        ("escapement-vs-efs", "101", 2003): "unexplained",
        ("escapement-vs-efs", "104", 2000): "aggregate-membership",
        ("escapement-vs-efs", "104", 2001): "aggregate-membership",
        ("escapement-vs-total", "101", 2000): "measure-differs",
        ("escapement-vs-total", "101", 2001): "measure-differs",
        ("escapement-vs-total", "101", 2002): "measure-differs",
        ("escapement-vs-total", "101", 2003): "unexplained",
        ("escapement-vs-total", "104", 2000): "aggregate-membership",
        ("escapement-vs-total", "104", 2001): "aggregate-membership"}
    assert result.discrepancies == {"aggregate-membership": 4, "measure-differs": 3, "unexplained": 2}
    store = disk_store(result)
    qg = ox.NamedNode(result.graphs["quality"])
    annotations = {q.subject for q in store.quads_for_pattern(None, N("rdf:type"), N("dqv:QualityAnnotation"), qg)}
    assert {a.value for a in annotations} == {d["annotation"] for d in data["discrepancies"]}
    for d in data["discrepancies"]:
        a = N(d["annotation"])
        assert ox.Quad(a, N("oa:motivatedBy"), N("dqv:qualityAssessment"), qg) in store
        assert {q.object.value for q in store.quads_for_pattern(a, N("oa:hasTarget"), None, qg)} == {
            d["source_obs"], d["reference_obs"]}
        assert ox.Quad(a, N("dqv:inDimension"),
                       N(iri.profile_concept("discrepancy-explanations", d["explanation"])), qg) in store
        m = N(d["measurement"])
        assert ox.Quad(m, N("dqv:computedOn"), N(d["source_obs"]), qg) in store
        assert ox.Quad(m, N("dqv:value"), ox.Literal(repr(d["relative_difference"]), datatype=N("xsd:double")), qg) in store
    # The pending pair (102 -> B) is beyond tolerance in 2001 but is not annotated.
    pending_obs = {d["source_obs"] for d in data["discrepancies"]}
    assert not any("/102/" in obs for obs in pending_obs)
    matched = [d for d in data["discrepancies"] if d["explanation"] == "measure-differs"]
    assert all(d["matched"]["check"] == "escapement-vs-efs" for d in matched)
    text = next(store.quads_for_pattern(N(matched[0]["annotation"]), N("oa:bodyValue"), None, qg)).object.value
    assert "escapement" in text and "total" in text and "efs" in text
    assert validate.validate(list(store.quads_for_pattern(None, None, None, qg))).conforms


def test_a_stock_two_references_claim_is_left_out_and_reported(corpus_inputs, tmp_path, cfg):
    crosswalks = standard_crosswalks() + [
        published(node("fixture-src", "101"), "skos:closeMatch", node("fixture-ref2", "A2"))]
    data = checks(run(corpus_inputs, tmp_path, ("reference", "second-reference", "source-two-references"),
                      crosswalks=crosswalks))
    for check_id in ("escapement-vs-efs", "escapement-vs-total", "escapement-vs-two"):
        found = unit(data, check_id)
        assert found["status"] == "run"
        assert all(p["source_node"] != node("fixture-src", "101") for p in found["pairs"])
        assert found["conflicting_references"] == [{"source_node": node("fixture-src", "101"), "references": sorted(
            [iri.dataset("fixture-reference", "2026.01"), iri.dataset("fixture-reference-two", "2026.04")])}]
    assert pair(unit(data, "escapement-vs-efs"), node("fixture-src", "104"))["kind"] == "aggregate"


def test_two_candidate_references_make_a_stock_ambiguous(corpus_inputs, tmp_path, cfg):
    crosswalks = standard_crosswalks() + [
        proposal(node("fixture-src", "103"), "skos:closeMatch", node("fixture-ref", "A")),
        proposal(node("fixture-src", "103"), "skos:closeMatch", node("fixture-ref", "C"))]
    efs = unit(checks(run(corpus_inputs, tmp_path, crosswalks=crosswalks)), "escapement-vs-efs")
    (ambiguous,) = efs["ambiguous"]
    assert ambiguous["source_node"] == node("fixture-src", "103")
    assert [c["reference_node"] for c in ambiguous["candidates"]] == [node("fixture-ref", "A"), node("fixture-ref", "C")]
    assert all(p["source_node"] != node("fixture-src", "103") for p in efs["pairs"])


def test_an_identity_join_needs_no_crosswalk_and_counts_observations_not_values(corpus_inputs, tmp_path, cfg):
    data = checks(run(corpus_inputs, tmp_path, ("reference", "source", "third")))
    third = unit(data, "count-vs-efs")
    (only,) = third["pairs"]
    assert only["kind"] == "identity" and only["link"] is None
    assert only["source_node"] == only["reference_node"] == node("fixture-ref", "A")
    # Two observations with the same value are two comparisons (identity, not value).
    assert [c["source_value"] for c in only["comparisons"]] == [100.0, 100.0]
    assert (only["years"], only["within"]) == (2, 1)
    summary = json.loads((tmp_path / "corpus" / "summary.json").read_text())
    assert summary["identity_nodes"]["fixture-ref"] == {"stock": 3}   # A is one node, mentioned by two datasets
    # Sources that share a reference are never compared with each other.
    pairs = {(u["source"], u["reference"]) for u in data["checks"]}
    assert (iri.dataset("fixture-third", "2026.03"), iri.dataset("fixture-source", "2026.02")) not in pairs
    assert (iri.dataset("fixture-source", "2026.02"), iri.dataset("fixture-third", "2026.03")) not in pairs


def test_duplicate_graphs_and_inputs_do_not_change_the_results(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path)
    builds = [corpus_inputs["builds"][n] for n in ("reference", "source")]
    store = disk_store(result)
    baseline = combine.run_cross_source_checks(store, corpus_version=CV, build_date=DATE, parquet_dirs=builds)
    assert baseline["checks"] == checks(result)["checks"]
    assert baseline["discrepancies"] == checks(result)["discrepancies"]
    # Copy the source's cube graph and the crosswalk graph under other names, and pass
    # every input twice: no aggregate may change (review E1).
    cube = iri.named_graph("fixture-source", "2026.02", "cube")
    for original, copy in ((cube, "https://example.test/duplicate/cube"),
                           (result.graphs["crosswalk"], "https://example.test/duplicate/crosswalk")):
        store.extend(ox.Quad(q.subject, q.predicate, q.object, ox.NamedNode(copy))
                     for q in store.quads_for_pattern(None, None, None, ox.NamedNode(original)))
    again = combine.run_cross_source_checks(store, corpus_version=CV, build_date=DATE, parquet_dirs=builds + builds)
    assert again == baseline


def test_unit_or_year_basis_mismatch_and_missing_inputs_are_reported(corpus_inputs, tmp_path, cfg):
    data = checks(run(corpus_inputs, tmp_path, ("source",)))
    assert {u["status"] for u in data["checks"]} == {"not_run"}
    assert all("fixture-reference" in u["reason"] for u in data["checks"])
    assert data["discrepancies"] == [] and data["evaluation"]["computed"] == []


# ==========================================================================
# Incremental recomputation (E10)
# ==========================================================================

def test_only_checks_involving_a_new_dataset_are_recomputed(corpus_inputs, tmp_path, cfg, monkeypatch):
    first = run(corpus_inputs, tmp_path, out="first")
    first_checks = checks(first)
    assert len(first_checks["evaluation"]["computed"]) == 2 and first_checks["evaluation"]["reused"] == []
    calls = []
    original = combine._compare

    def counting(con, plan, fingerprint):
        calls.append(plan["unit"]["check"]["id"])
        return original(con, plan, fingerprint)
    monkeypatch.setattr(combine, "_compare", counting)
    second = run(corpus_inputs, tmp_path, ("reference", "source", "third"), out="second", previous=first.out_dir)
    assert calls == ["count-vs-efs"]
    incremental = checks(second)
    assert sorted(incremental["evaluation"]["reused"]) == sorted(first_checks["evaluation"]["computed"])
    assert len(incremental["evaluation"]["computed"]) == 1 and incremental["evaluation"]["previous"] == CV
    full = checks(run(corpus_inputs, tmp_path, ("reference", "source", "third"), out="full"))
    assert incremental["checks"] == full["checks"]
    assert incremental["discrepancies"] == full["discrepancies"]
    assert (second.out_dir / "shared.trig").read_bytes() == (tmp_path / "full" / "shared.trig").read_bytes()
    summary = json.loads((second.out_dir / "summary.json").read_text())
    assert summary["checks"]["reused"] == 2 and summary["checks"]["computed"] == 1


def test_a_changed_link_recomputes_the_checks_that_use_it(corpus_inputs, tmp_path, cfg, monkeypatch):
    first = run(corpus_inputs, tmp_path, ("reference", "source", "third"), out="first")
    calls = []
    original = combine._compare

    def counting(con, plan, fingerprint):
        calls.append(plan["unit"]["check"]["id"])
        return original(con, plan, fingerprint)
    monkeypatch.setattr(combine, "_compare", counting)
    crosswalks = standard_crosswalks() + [
        published(node("fixture-src", "103"), "skos:closeMatch", node("fixture-ref", "B"))]
    second = checks(run(corpus_inputs, tmp_path, ("reference", "source", "third"), out="second",
                        crosswalks=crosswalks, previous=first.out_dir))
    assert sorted(calls) == ["escapement-vs-efs", "escapement-vs-total"]
    assert len(second["evaluation"]["reused"]) == 1
    assert pair(unit(second, "escapement-vs-efs"), node("fixture-src", "103"))["link"]["state"] == "live"


def test_previous_results_with_other_rules_are_not_reused(corpus_inputs, tmp_path, cfg):
    first = checks(run(corpus_inputs, tmp_path, out="first"))
    stale = dict(first, algorithm="salmongraph-cross-source/0")
    second = checks(run(corpus_inputs, tmp_path, out="second", previous=stale))
    assert second["evaluation"]["reused"] == [] and len(second["evaluation"]["computed"]) == 2
    with pytest.raises(ValueError, match="previous"):
        run(corpus_inputs, tmp_path, out="third", previous={"schema": "something-else"})


# ==========================================================================
# Published identity sources
# ==========================================================================

def test_published_identity_sources_join_the_shared_graphs(corpus_inputs, tmp_path, cfg):
    data = identity.read_dfo_smu_cu_du(IDFIX / "dfo-smu-cu-du" / identity.DFO_SMU_CU_DU_FILE, source_version=COMMIT)
    result = run(corpus_inputs, tmp_path, identity_sources=[data])
    store = disk_store(result)
    ig = ox.NamedNode(result.graphs["identity"])
    cu = N(iri.ident("cu", "dfo", "SEL-T-01"))
    assert ox.Quad(cu, N("rdf:type"), N(GCDFO_NS + "ConservationUnit"), ig) in store
    mg = ox.NamedNode(result.graphs["membership"])
    smu = N(iri.ident("smu", "dfo", "SEL-FIA-T1"))
    assert ox.Quad(cu, N(GCDFO_NS + "conservationUnitOf"), smu, mg) in store
    source = N(data.source_iri)
    assert ox.Quad(source, N("dcterms:identifier"), ox.Literal("sha256:" + data.sha256), ig) in store
    summary = json.loads(result.files["summary.json"].read_text())
    assert summary["membership_links"]["live"] == {"gcdfo:conservationUnitOf": data.counts["memberships"]}
    assert summary["identity_sources"][0]["sha256"] == data.sha256
    assert summary["identity_nodes"]["dfo"]["cu"] == data.counts["cu"]
    assert summary["crosswalk_links"]["live"]["skos:relatedMatch"] == data.counts["du_links"]
    # Nothing has a vocabulary subject: the gate and the final check both hold.
    namespaces = tuple(config.VOCAB_NAMESPACES.values())
    vocab_graphs = {ox.NamedNode(corpus_inputs["vocab"].graph_iri(k)) for k in ("smn", "gcdfo", "psc")}
    assert not [q for q in store if q.graph_name not in vocab_graphs and isinstance(q.subject, ox.NamedNode)
                and q.subject.value.startswith(namespaces)]


# ==========================================================================
# Refusals: the caller's output and the inputs stay as they were
# ==========================================================================

def test_a_build_under_another_base_is_refused(corpus_inputs, tmp_path, cfg):
    other = config.Config()          # the old provisional default base
    vocab = _vocab(tmp_path / "vocab-default", other)
    document, text = _spec("fixture-other", "1", "fixture-other", {"count": ESCAPEMENT}, [("x", 2000, 1)])
    foreign = _build(tmp_path / "other", vocab, document, text)
    with pytest.raises(ValueError, match="configuration"):
        combine.combine([corpus_inputs["builds"]["reference"], foreign], corpus_version=CV, build_date=DATE,
                        vocab=corpus_inputs["vocab"], out_dir=tmp_path / "corpus")
    assert not (tmp_path / "corpus").exists()


def test_one_release_per_dataset(corpus_inputs, tmp_path, cfg):
    with pytest.raises(ValueError, match="one release per dataset"):
        run(corpus_inputs, tmp_path, ("reference", "source", "source-two-references"))
    # The same build twice is one release, loaded once.
    result = run(corpus_inputs, tmp_path, ("reference", "source", "source"))
    assert len(result.datasets) == 2


def test_unrecognised_inputs_and_outputs_are_refused(corpus_inputs, tmp_path, cfg):
    empty = tmp_path / "not-a-build"
    empty.mkdir()
    with pytest.raises(ValueError, match="salmongraph-build/1"):
        combine.combine([corpus_inputs["builds"]["reference"], empty], corpus_version=CV, build_date=DATE,
                        vocab=corpus_inputs["vocab"], out_dir=tmp_path / "corpus-a")
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "notes.txt").write_text("Somebody's work")
    with pytest.raises(ValueError, match="other than a corpus build"):
        run(corpus_inputs, tmp_path, out="occupied")
    assert (occupied / "notes.txt").read_text() == "Somebody's work"
    with pytest.raises(ValueError, match="dataset build"):
        combine.combine([corpus_inputs["builds"]["reference"]], corpus_version=CV, build_date=DATE,
                        vocab=corpus_inputs["vocab"], out_dir=corpus_inputs["builds"]["reference"] / "corpus")
    for bad in ("2026-13-01", "today", None):
        with pytest.raises(ValueError, match="build_date"):
            combine.combine([corpus_inputs["builds"]["reference"]], corpus_version=CV, build_date=bad,
                            vocab=corpus_inputs["vocab"], out_dir=tmp_path / "corpus-b")
    with pytest.raises(ValueError, match="non-empty"):
        combine.combine([], corpus_version=CV, build_date=DATE, vocab=corpus_inputs["vocab"], out_dir=tmp_path / "c")


def test_an_undeclared_vocabulary_iri_in_a_crosswalk_input_is_refused(corpus_inputs, tmp_path, cfg):
    from salmongraph.vocab import UndeclaredIRIError
    probe = GCDFO_NS + "CombineGuardProbeNeverDeclared"
    row = identity.CrosswalkRow(node("fixture-src", "101"), "skos:closeMatch", node("fixture-ref", "A"), SET,
                                REGISTER, "v1", SEMAPV + "ManualMappingCuration", (probe,))
    with pytest.raises(UndeclaredIRIError):
        run(corpus_inputs, tmp_path, crosswalks=[row])
    assert not (tmp_path / "corpus").exists()


def test_a_changed_manifest_is_caught_before_checks_run(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path)
    store = disk_store(result)
    copy = tmp_path / "copied-source"
    shutil.copytree(corpus_inputs["builds"]["source"], copy)
    parquet = copy / "observations.parquet"
    parquet.write_bytes(parquet.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="observations.parquet"):
        combine.run_cross_source_checks(store, corpus_version=CV, build_date=DATE,
                                        parquet_dirs=[corpus_inputs["builds"]["reference"], copy])


def test_a_zero_reference_value_has_no_invented_relative_difference(cfg):
    assert combine._relative(0.0, 0.0) == 0.0
    assert combine._relative(5.0, 0.0) is None
    assert combine._relative(110.0, 100.0) == pytest.approx(0.1)
    source = iri.obs("fixture-source", "2026.02", "101", 2000, ESCAPEMENT)
    reference = iri.obs("fixture-reference", "2026.01", "A", 2000, EFS)
    found = {"annotation": iri.quality("fixture-source", "zero-check", "k"), "measurement": None,
             "check": "zero-check", "source_obs": source, "reference_obs": reference, "year": 2000,
             "source_value": 5.0, "reference_value": 0.0, "relative_difference": None, "tolerance": 0.005,
             "source_column": iri.column("fixture-source", "2026.02", "series", "escapement"),
             "reference_column": iri.column("fixture-reference", "2026.01", "series", "efs"),
             "kind": "equivalence", "link": None, "explanation": "unexplained", "matched": None}
    graph = iri.corpus_graph("quality", CV)
    quads = combine._quality_quads({"discrepancies": [found]}, graph, iri.software_agent("salmongraph", "0.1.0"),
                                   iri.activity("combine", CV), cfg)
    assert not [q for q in quads if q.object == N("dqv:QualityMeasurement")]
    (body,) = [q.object.value for q in quads if q.predicate == N("oa:bodyValue")]
    assert "undefined (reference value 0)" in body
    assert validate.validate(quads).conforms


def test_numbers_through_pending_semantics_are_evidence_not_annotations(corpus_inputs, tmp_path, cfg):
    result = run(corpus_inputs, tmp_path, ("reference", "marked-source"))
    data = checks(result)
    live = pair(unit(data, "escapement-vs-efs"), node("fixture-src", "101"))
    assert live["link"]["state"] == "live" and live["review_status"]["source"] == ["awaitingReview"]
    assert live["provisional"] is True and live["within"] == 3
    assert data["discrepancies"] == [] and result.discrepancies == {}
    store = disk_store(result)
    qg = ox.NamedNode(result.graphs["quality"])
    assert not list(store.quads_for_pattern(None, N("rdf:type"), N("dqv:QualityAnnotation"), qg))
    summary = json.loads(result.files["summary.json"].read_text())
    assert summary["review_counts"]["awaitingReview"] > 1     # the build's pending binding and the proposal
