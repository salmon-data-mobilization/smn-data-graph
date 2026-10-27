"""Connected discovery over an actual disposable store; all science is fictional."""

import gc
import hashlib
import socket

import pyoxigraph as ox
import pytest

from salmongraph import discovery, provenance, review
from salmongraph.serve.sparql_server import query
from salmongraph.graph import GraphBuilder, L, N


B = "https://example.test/fictional-discovery/"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []
    def denied(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("discovery must remain offline")
    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    yield
    assert attempts == []


def inventory(path):
    return {str(p.relative_to(path)): (p.stat().st_mode, p.stat().st_size,
            p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in path.rglob("*") if p.is_file()}


@pytest.fixture
def stored(tmp_path):
    b = GraphBuilder()
    for slug in ("project", "other", "pending", "same-name", "human", "evidence-only"):
        dataset, table, schema, column, obs = (B + slug + suffix for suffix in
            ("/dataset", "/table", "/schema", "/column", "/observation"))
        graph = B + slug + "/graph"
        b.type(dataset, "dcat:Dataset", graph)
        b.add(dataset, "pav:version", L("fictional-v1"), graph)
        b.add(dataset, "dcterms:source", B + slug + "/source", graph)
        b.add(dataset, "dcterms:hasPart", table, graph)
        b.add(table, "csvw:tableSchema", schema, graph)
        b.add(schema, "csvw:column", column, graph)
        b.type(column, "csvw:Column", graph)
        b.add(column, "csvw:name", L("temperature"), graph)
        b.add(column, "qudt:unit", B + "unit/fictional", graph)
        b.add(obs, "qb:dataSet", dataset, graph)
        population = B + ("population/authority-b" if slug == "same-name" else "population/authority-a")
        if slug == "other":
            population_slot = B + "other/population-column"
            b.type(population_slot, "qb:DimensionProperty", graph)
            b.type(population_slot, "csvw:Column", graph)
            b.add(schema, "csvw:column", population_slot, graph)
        else:
            population_slot = "prov:wasDerivedFrom" if slug == "evidence-only" else "sosa:hasFeatureOfInterest"
        b.add(obs, population_slot, population, graph)
        if slug == "pending":
            provenance.mark_statement(b, B + "proposal/measurement", column,
                "qb:concept", B + "meaning/temperature", graph=graph,
                agent=B + "fictional-agent", activity=B + "fictional-run",
                evidence="Fictional proposal only", confidence="high", criticality="critical")
            # An incorrect non-critical agent mark cannot make a method live.
            provenance.mark_statement(b, B + "proposal/agent-method", column,
                "sosa:usedProcedure", B + "procedure/fictional", graph=graph,
                agent=B + "fictional-agent", activity=B + "fictional-run",
                evidence="Fictional agent proposal", confidence="high", criticality="non-critical",
                assert_triple=False)
        elif slug == "human":
            provenance.mark_statement(b, B + "proposal/human-method", column,
                "sosa:usedProcedure", B + "procedure/fictional", graph=graph,
                agent=B + "fictional-agent", activity=B + "fictional-run",
                evidence="Fictional decision fixture", confidence="high", criticality="critical")
        else:
            meaning = B + ("meaning/different-authority" if slug == "same-name" else "meaning/temperature")
            reifier = B + slug + "/source-statement"
            b.reify(reifier, column, "qb:concept", meaning, graph, assert_triple=True)
            b.add(reifier, "dcterms:source", B + slug + "/source", graph)
            b.add(column, "sosa:usedProcedure", B + "procedure/fictional", graph)
    b.type(B + "population/authority-a", "smn:Population", B + "identity/graph")
    b.type(B + "population/authority-b", "smn:Population", B + "identity/graph")
    # Equal labels are deliberately different authority IRIs.
    for node in (B + "meaning/temperature", B + "meaning/different-authority"):
        b.add(node, "rdfs:label", L("temperature"), B + "identity/graph")
    # Only a fictional test decision; never a shared or real research decision.
    ledger = tmp_path / "fictional-decisions.csv"
    review.record_decision(b.quads, B + "proposal/human-method", "humanAccepted",
        reviewer="Fictional Test Reviewer", date="2026-10-27", path=ledger)
    application = review.apply_ledger(b.quads, review.load_decisions(ledger),
                                     review_graph=B + "review/graph")
    # Pass the existing review gate before preparing the disposable query store.
    admitted = review.view_quads(application.quads)
    path = tmp_path / "admitted-store"
    store = ox.Store(path)
    store.extend(admitted); store.flush(); del store; gc.collect()
    before = inventory(path)
    yield path
    gc.collect()
    assert inventory(path) == before


def test_actual_other_dataset_three_families_and_why_match(stored):
    result = discovery.discover(stored, project_datasets=[B + "project/dataset"])
    assert result["has_more"] is False and result["scan_truncated"] is False
    paths = result["paths"]
    assert {p["family"] for p in paths} == {"measurement", "procedure", "population"}
    assert all(p["dataset"] != B + "project/dataset" for p in paths)
    measurement = next(p for p in paths if p["family"] == "measurement" and p["dataset"] == B + "other/dataset")
    assert measurement["shared_iri"] == B + "meaning/temperature"
    assert measurement["candidate"]["authority"] == "source_stated"
    assert measurement["candidate"]["graphs"] == [B + "other/graph"]
    assert measurement["candidate"]["evidence"]
    assert len(measurement["candidate"]["membership"]) == 3
    assert measurement["candidate_source"]["versions"] == ["fictional-v1"]
    assert all(p["path_state"] == "asserted" for p in paths)
    human = next(p for p in paths if p["dataset"] == B + "human/dataset" and p["family"] == "procedure")
    assert human["candidate"]["authority"] == "human_accepted"
    unmarked = next(p for p in paths if p["dataset"] == B + "other/dataset" and p["family"] == "procedure")
    assert unmarked["candidate"]["authority"] == "unmarked"


def test_pending_stays_separate_and_agent_is_not_human_acceptance(stored):
    accepted = discovery.discover(stored, project_datasets=[B + "project/dataset"],
                                 families=["measurement", "procedure"])
    assert not any(p["dataset"] == B + "pending/dataset" for p in accepted["paths"])
    all_paths = discovery.discover(stored, project_datasets=[B + "project/dataset"],
                                  include_pending=True)
    pending = [p for p in all_paths["paths"] if p["path_state"] == "awaiting_review"]
    assert {p["family"] for p in pending} == {"measurement", "procedure"}
    agent = next(p for p in pending if p["family"] == "procedure")
    assert agent["candidate"]["recorded_review_status"] == ["agentAccepted"]
    assert agent["candidate"]["asserted"] is False
    assert agent["candidate"]["authority"] == "awaiting_review"
    for predicate in ("qb:concept", "sosa:usedProcedure"):
        assert query(stored, f"ASK {{ <{B}pending/column> {N(predicate)} ?o }}")["boolean"] is False


def test_limits_filters_and_no_name_equivalence(stored):
    result = discovery.discover(stored, project_datasets=[B + "project/dataset"], limit=1)
    assert len(result["paths"]) == 1 and result["has_more"] is True
    measurement = discovery.discover(stored, project_datasets=[B + "project/dataset"],
                                    families=["measurement"])
    assert {p["dataset"] for p in measurement["paths"]} == {B + "other/dataset", B + "evidence-only/dataset"}
    filtered = discovery.discover(stored, project_datasets=[B + "project/dataset"],
                                 graphs=[B + "project/graph"])
    assert filtered["paths"] == []


def test_population_requires_exact_identity_and_an_actual_population_slot(stored):
    result = discovery.discover(stored, project_datasets=[B + "project/dataset"], families=["population"])
    assert {p["dataset"] for p in result["paths"]} == {
        B + slug + "/dataset" for slug in ("other", "pending", "human")}
    assert all(p["candidate"]["identity_types"] == [N("smn:Population").value] for p in result["paths"])
    assert next(p for p in result["paths"] if p["dataset"] == B + "other/dataset")["candidate"]["predicate"] == B + "other/population-column"


@pytest.mark.parametrize("changes", [{"families": ["unknown"]}, {"limit": True},
    {"limit": 0}, {"limit": 101}, {"graphs": ["not an IRI"]},
    {"project_datasets": ['https://example.test/x> SERVICE <https://evil.test>']},
    {"include_pending": "yes"}, {"project_datasets": []}])
def test_invalid_or_network_shaped_inputs_refused_before_store_open(tmp_path, changes):
    args = {"project_datasets": [B + "project/dataset"], **changes}
    with pytest.raises(ValueError):
        discovery.discover(tmp_path / "absent", **args)


def test_query_is_actual_local_engine_and_unknown_dataset_has_no_fallback(stored, monkeypatch):
    observed = []
    original = discovery.sparql_server.query
    def query(*args, **kwargs):
        observed.append((args[1], kwargs))
        return original(*args, **kwargs)
    monkeypatch.setattr(discovery.sparql_server, "query", query)
    result = discovery.discover(stored, project_datasets=[B + "absent/dataset"])
    assert result["paths"] == [] and observed
    assert all(k == {"view": "reviewed"} for _, k in observed)
    assert all("SERVICE" not in q and "FROM" not in q for q, _ in observed)


def test_scan_cap_reports_partial_without_paths_from_incomplete_evidence(stored, monkeypatch):
    monkeypatch.setattr(discovery, "MAX_SCAN_QUADS", 1)
    result = discovery.discover(stored, project_datasets=[B + "project/dataset"])
    assert result["scan_truncated"] is True and result["has_more"] is True
    assert result["scanned_quads"] == result["scan_limit"] == 1
    assert result["paths"] == []
