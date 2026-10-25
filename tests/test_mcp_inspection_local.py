"""Real MCP calls over synthetic immutable local stores; no transport or network."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import hashlib
from pathlib import Path
import socket

import pyoxigraph as ox
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from salmongraph import config, iri, provenance, review
from salmongraph.graph import GraphBuilder, L, N, RDF_REIFIES
from salmongraph.io import det
from salmongraph.serve import mcp_server, sparql_server


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("local MCP inspection must not start transports, access the network or apply decisions")

    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, forbidden)
    monkeypatch.setattr(MCPServer, "run", forbidden)
    for name in ("apply_ledger", "apply_decisions", "append_decision", "record_decision", "load_decisions"):
        monkeypatch.setattr(review, name, forbidden)


def call(server, name, **arguments):
    result = asyncio.run(server.call_tool(name, arguments))
    assert not result.is_error
    assert isinstance(result.structured_content, dict)
    return result.structured_content


def save_store(tmp_path, quads=(), *, empty=()):
    path = tmp_path / "store"
    store = ox.Store(str(path))
    store.extend(quads)
    for graph in empty:
        store.add_graph(N(graph))
    store.flush()
    del store
    return path


def snapshot(path):
    return {str(p.relative_to(path)): (p.stat().st_size, p.stat().st_mtime_ns,
                                       hashlib.sha256(p.read_bytes()).hexdigest())
            for p in path.rglob("*") if p.is_file()}


def pending(builder, graph, key, *, statement=False, criticality="critical", confidence="high"):
    target = iri.xwalk("mcp-fixture", key)
    marks = dict(graph=graph, agent=iri.model_agent("fictional-model"),
                 activity=iri.activity("agent-run", "fictional-run"),
                 evidence="Synthetic fixture evidence only.", date="2026-10-24",
                 criticality=criticality, confidence=confidence)
    if statement:
        provenance.mark_statement(builder, target, "urn:fixture:subject", "rdfs:label", L(key), **marks)
    else:
        provenance.mark_derived(builder, target, **marks)
    return target


@pytest.fixture
def corpus(tmp_path):
    b = GraphBuilder()
    dataset = iri.dataset("mcp-fixture", "source edition 1")
    metadata, cube, catalog, empty = ["urn:fixture:" + x for x in ("metadata", "cube", "catalog", "empty")]
    b.type(dataset, "dcat:Dataset", metadata)
    b.add(dataset, "dcterms:title", L('Exact "fixture" title\nsecond line', lang="fr"), metadata)
    b.add(dataset, "pav:version", L("source edition 1"), metadata)
    b.add(dataset, "dcterms:license", "urn:fixture:stated-license", metadata)
    b.add(dataset, "void:subset", cube, catalog)
    b.add(dataset, "void:subset", empty, catalog)
    b.add(dataset, "void:subset", "urn:fixture:missing-subset", catalog)
    b.add(cube, "void:triples", L(999), catalog)  # Stated count is intentionally not the actual view count.
    b.add("urn:fixture:observation", "rdf:value", L("7.00", "xsd:decimal"), cube)
    b.add("urn:fixture:incoming", "dcterms:source", dataset, metadata)
    blank = b.bnode("synthetic-proof")
    b.add(dataset, "prov:wasDerivedFrom", blank, metadata)
    b.add(blank, "prov:value", L("Exact synthetic source text."), metadata)
    proposed = pending(b, cube, "proposed-node")
    b.add(proposed, "rdfs:label", L("Unreviewed node content"), cube)
    accepted = pending(b, cube, "accepted-node", criticality="non-critical")
    b.add(accepted, "rdfs:label", L("Agent label"), cube)
    # Deliberately asserted pending content: existing reviewed rules must hide it.
    assertion = pending(b, cube, "Proposed statement", statement=True)
    b.add("urn:fixture:subject", "rdfs:label", L("Proposed statement"), cube)
    proposed_dataset = pending(b, metadata, "proposed-dataset")
    b.type(proposed_dataset, "dcat:Dataset", metadata)
    b.add(proposed_dataset, "dcterms:title", L("Unreviewed dataset"), metadata)
    path = save_store(tmp_path, b.quads, empty=[empty])
    return dict(builder=b, path=path, dataset=dataset, metadata=metadata, cube=cube,
                catalog=catalog, empty=empty, proposed=proposed, accepted=accepted,
                assertion=assertion, proposed_dataset=proposed_dataset)


def test_constructs_real_read_only_tools_without_touching_parquet_or_starting_transport(corpus):
    class UntouchableParquet:
        def __fspath__(self):
            raise AssertionError("SQL is unsupported; parquet must not be inspected")

    server = mcp_server.build_server(corpus["path"], UntouchableParquet(), name="fixture inspection")
    assert isinstance(server, MCPServer)
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    assert set(tools) == {"describe", "datasets", "review_queue", "sparql"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is False
    for name in ("describe", "datasets", "review_queue"):
        limit = tools[name].input_schema["properties"]["limit"]
        assert (limit["default"], limit["minimum"], limit["maximum"]) == (50, 0, 1000)
    with pytest.raises(ToolError, match="Unknown tool"):
        call(server, "sql", query="SELECT 1")
    with pytest.raises(NotImplementedError):
        mcp_server.main([])


def test_describe_preserves_terms_occurrences_graphs_and_no_invented_status(corpus):
    server = mcp_server.build_server(corpus["path"], None)
    out = call(server, "describe", iri=corpus["dataset"], limit=1000)
    expected = review.view_quads(corpus["builder"].quads, "reviewed")
    direct = [q for q in expected if N(corpus["dataset"]) in tuple(q)]
    assert out["view"] == "reviewed" and out["total"] == out["returned"] == len(direct)
    assert out["truncated"] is False
    assert out["parsed"] == asdict(iri.parse(corpus["dataset"]))
    assert out["quads"] == [{"subject": det.term_key(q.subject), "predicate": det.term_key(q.predicate),
                              "object": det.term_key(q.object), "graph": q.graph_name.value, "review": []}
                             for q in direct]
    assert any(row["object"].endswith('@fr') for row in out["quads"])
    assert any(row["object"].startswith("_:") for row in out["quads"])
    assert any(row["subject"] == "<urn:fixture:incoming>" for row in out["quads"])
    assert call(server, "describe", iri=corpus["dataset"], limit=1000) == out
    typed = call(server, "describe", iri="urn:fixture:observation")
    # Oxigraph canonicalizes known typed values when storing them. Preserve
    # that stored RDF term; the inspection layer cannot recover source CSV text.
    assert typed["quads"][0]["object"] == '"7"^^<http://www.w3.org/2001/XMLSchema#decimal>'


def test_describe_uses_reviewed_by_default_and_keeps_recorded_status_in_full(corpus):
    server = mcp_server.build_server(corpus["path"], None)
    reviewed = call(server, "describe", iri=corpus["proposed"], limit=1000)
    full = call(server, "describe", iri=corpus["proposed"], view="full", limit=1000)
    assert not any(row["object"] == '"Unreviewed node content"' for row in reviewed["quads"])
    label = next(row for row in full["quads"] if row["object"] == '"Unreviewed node content"')
    assert label["review"] == [{"target": corpus["proposed"], "status": "awaitingReview"}]
    assert all(row["review"] for row in reviewed["quads"])
    accepted = call(server, "describe", iri=corpus["accepted"])
    assert any(row["object"] == '"Agent label"' and row["review"] == [
        {"target": corpus["accepted"], "status": "agentAccepted"}] for row in accepted["quads"])


def test_describe_sees_reified_occurrences_and_attributes_pending_statement_rows(corpus):
    server = mcp_server.build_server(corpus["path"], None)
    reviewed = call(server, "describe", iri="urn:fixture:subject", limit=1000)
    full = call(server, "describe", iri="urn:fixture:subject", view="full", limit=1000)
    assert any(row["predicate"] == f"<{RDF_REIFIES}>" for row in reviewed["quads"])
    assert not any(row["object"] == '"Proposed statement"' for row in reviewed["quads"])
    label = next(row for row in full["quads"] if row["object"] == '"Proposed statement"')
    assert label["review"] == [{"target": corpus["assertion"], "status": "awaitingReview"}]
    graph = call(server, "describe", iri=corpus["cube"], view="full", limit=1000)
    assert graph["total"] >= sum(q.graph_name.value == corpus["cube"] for q in corpus["builder"])


def test_datasets_exposes_only_stated_metadata_and_counts_the_selected_view(corpus):
    server = mcp_server.build_server(corpus["path"], None)
    reviewed = call(server, "datasets")
    full = call(server, "datasets", view="full")
    assert reviewed["view"] == "reviewed" and full["view"] == "full"
    assert [d["iri"] for d in reviewed["datasets"]] == [corpus["dataset"]]
    assert {d["iri"] for d in full["datasets"]} == {corpus["dataset"], corpus["proposed_dataset"]}
    item = reviewed["datasets"][0]
    assert any(q["object"] == "<urn:fixture:stated-license>" for q in item["quads"])
    assert any(q["object"] == '"source edition 1"' for q in item["quads"])
    members = {m["iri"]: m for m in item["subsets"]}
    assert members[corpus["empty"]]["triples"] == 0
    assert "triples" not in members["urn:fixture:missing-subset"]
    assert any(q["object"] == '"999"^^<http://www.w3.org/2001/XMLSchema#integer>'
               for q in members[corpus["cube"]]["quads"])
    expected = review.view_quads(corpus["builder"].quads, "reviewed")
    assert members[corpus["cube"]]["triples"] == sum(q.graph_name.value == corpus["cube"] for q in expected)
    assert members[corpus["cube"]]["triples"] != 999


def test_opaque_datasets_and_corpus_subsets_are_not_reinterpreted_or_given_licences(tmp_path):
    b, graph = GraphBuilder(), "urn:fixture:catalog"
    release, external = iri.release("fictional"), "urn:external:dataset"
    for node in [release, external]:
        b.type(node, "dcat:Dataset", graph)
    b.add(release, "void:subset", external, graph)
    path = save_store(tmp_path, b.quads)
    out = call(mcp_server.build_server(path, None), "datasets")
    items = {d["iri"]: d for d in out["datasets"]}
    assert set(items) == {release, external}
    assert items[external]["parsed"] is None
    subset = items[release]["subsets"][0]
    assert subset["iri"] == external and "triples" not in subset
    assert all(q["predicate"] == str(N("rdf:type")) for q in items[external]["quads"])


def test_pending_queue_delegates_full_records_and_canonical_order(corpus):
    out = call(mcp_server.build_server(corpus["path"], None), "review_queue")
    assert out["view"] == "full"
    assert out["items"] == [asdict(item) for item in review.review_queue(corpus["builder"].quads)]
    assert corpus["proposed"] in {row["target"] for row in out["items"]}
    assert corpus["accepted"] not in {row["target"] for row in out["items"]}
    assert all(row["status"] == "awaitingReview" and row["suggested_decision"] == "" for row in out["items"])


def test_queue_preserves_floor_violating_agent_status_and_prioritizes_critical(tmp_path):
    b, graph = GraphBuilder(), "urn:fixture:review"
    pending(b, graph, "a-noncritical", criticality="non-critical", confidence="medium")
    target = pending(b, graph, "z-critical", criticality="non-critical")
    b.add(target, "skos:closeMatch", "urn:fixture:another-authority", graph)
    path = save_store(tmp_path, b.quads)
    out = call(mcp_server.build_server(path, None), "review_queue")
    assert out["items"] == [asdict(item) for item in review.review_queue(b.quads)]
    assert (out["items"][0]["target"], out["items"][0]["status"], out["items"][0]["criticality"]) == (
        target, "agentAccepted", "critical")


def test_empty_results_and_truncation_have_truthful_metadata(corpus):
    server = mcp_server.build_server(corpus["path"], None)
    absent = call(server, "describe", iri="urn:fixture:absent")
    assert absent == {"iri": "urn:fixture:absent", "parsed": None, "view": "reviewed", "limit": 50,
                      "total": 0, "returned": 0, "truncated": False, "quads": []}
    for tool, key, args in [("describe", "quads", {"iri": corpus["dataset"]}),
                            ("datasets", "datasets", {}), ("review_queue", "items", {})]:
        unlimited = call(server, tool, limit=1000, **args)
        limited = call(server, tool, limit=1, **args)
        zero = call(server, tool, limit=0, **args)
        assert limited[key] == unlimited[key][:1]
        assert limited["total"] == zero["total"] == unlimited["total"]
        assert limited["returned"] == 1 and limited["truncated"] == (unlimited["total"] > 1)
        assert zero[key] == [] and zero["returned"] == 0 and zero["truncated"] is True


def test_default_queue_limit_is_applied_after_canonical_order(tmp_path):
    b, graph = GraphBuilder(), "urn:fixture:review"
    for i in range(51):
        pending(b, graph, str(i))
    path = save_store(tmp_path, b.quads)
    out = call(mcp_server.build_server(path, None), "review_queue")
    assert (out["limit"], out["total"], out["returned"], out["truncated"]) == (50, 51, 50, True)
    assert out["items"] == [asdict(item) for item in review.review_queue(b.quads)][:50]


@pytest.mark.parametrize("bad", [-1, 1001, True, "1", 1.5])
@pytest.mark.parametrize("tool", ["describe", "datasets", "review_queue"])
def test_invalid_limits_are_refused_by_real_mcp(corpus, tool, bad):
    server = mcp_server.build_server(corpus["path"], None)
    args = {"iri": corpus["dataset"]} if tool == "describe" else {}
    with pytest.raises(ToolError):
        call(server, tool, limit=bad, **args)


@pytest.mark.parametrize("tool,args", [("describe", {"iri": "urn:fixture:s"}), ("datasets", {}),
                                       ("sparql", {"query": "ASK {}"})])
def test_invalid_view_is_refused_without_fallback(corpus, tool, args):
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(mcp_server.build_server(corpus["path"], None), tool, view="published", **args)


def test_sparql_is_a_thin_adapter_with_native_results_and_reviewed_default(corpus, monkeypatch):
    server = mcp_server.build_server(corpus["path"], None)
    query = 'SELECT ?label WHERE { <urn:fixture:subject> <http://www.w3.org/2000/01/rdf-schema#label> ?label }'
    for view in ["reviewed", "full"]:
        out = call(server, "sparql", query=query, view=view)
        assert out == {"view": view, "result": sparql_server.query(corpus["path"], query, view=view)}
        assert len(out["result"]["results"]["bindings"]) == (0 if view == "reviewed" else 1)
    assert call(server, "sparql", query="ASK {}") == {"view": "reviewed", "result": {"head": {}, "boolean": True}}
    calls = []

    def accepted_adapter(path, query, *, view):
        calls.append((path, query, view))
        return {"head": {}, "boolean": False}

    monkeypatch.setattr(sparql_server, "query", accepted_adapter)
    thin = mcp_server.build_server(corpus["path"], None)
    assert call(thin, "sparql", query="ASK {}", view="full")["result"]["boolean"] is False
    assert calls == [(corpus["path"], "ASK {}", "full")]


@pytest.mark.parametrize("query", ["ASK { SERVICE <https://example.invalid/sparql> {} }",
                                   "SELECT * FROM <https://example.invalid/data> WHERE { ?s ?p ?o }",
                                   "INSERT DATA { <urn:s> <urn:p> <urn:o> }", "CONSTRUCT {} WHERE {}"])
def test_sparql_keeps_the_accepted_offline_refusals(corpus, query):
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(mcp_server.build_server(corpus["path"], None), "sparql", query=query)


@pytest.mark.parametrize("tool,args", [("describe", {"iri": "urn:fixture:s"}), ("datasets", {}),
                                       ("review_queue", {}), ("sparql", {"query": "ASK {}"})])
def test_default_graph_is_refused_instead_of_hidden(tmp_path, tool, args):
    path = save_store(tmp_path, [ox.Quad(N("urn:fixture:s"), N("rdfs:label"), L("default graph"))])
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(mcp_server.build_server(path, None), tool, **args)


def test_foreign_review_marks_keep_existing_refusals(tmp_path):
    foreign = ox.Quad(N("urn:fixture:s"), N("urn:foreign:reviewStatus"), N("urn:foreign:awaitingReview"), N("urn:g"))
    path = save_store(tmp_path, [foreign])
    server = mcp_server.build_server(path, None)
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(server, "describe", iri="urn:fixture:s", view="full")


def test_reviewed_refuses_unrecorded_human_status_and_full_shows_only_its_record(tmp_path):
    b, graph = GraphBuilder(), "urn:fixture:review"
    target = pending(b, graph, "bare-human-status", criticality="non-critical")
    status = next(q for q in b if q.subject == N(target) and q.predicate.value == provenance.terms().review_status)
    b.discard([status])
    b.add(target, provenance.terms().review_status, provenance.terms().values["humanAccepted"], graph)
    b.add(target, "rdfs:label", L("Not an authenticated decision"), graph)
    path = save_store(tmp_path, b.quads)
    server = mcp_server.build_server(path, None)
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(server, "describe", iri=target)
    full = call(server, "describe", iri=target, view="full")
    assert full["view"] == "full"
    assert any(row["object"] == '"Not an authenticated decision"' and row["review"] == [
        {"target": target, "status": "humanAccepted"}] for row in full["quads"])


@pytest.mark.parametrize("blank", ["dataset", "subset", "graph"])
def test_ambiguous_blank_catalog_identifiers_are_refused(tmp_path, blank):
    dataset = ox.BlankNode("dataset") if blank == "dataset" else N("urn:fixture:dataset")
    graph = ox.BlankNode("graph") if blank == "graph" else N("urn:fixture:catalog")
    quads = [ox.Quad(dataset, N("rdf:type"), N("dcat:Dataset"), graph)]
    if blank == "subset":
        quads.append(ox.Quad(dataset, N("void:subset"), ox.BlankNode("subset"), graph))
    path = save_store(tmp_path, quads)
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(mcp_server.build_server(path, None), "datasets")


def test_mcp_does_not_apply_a_ledger_or_mutate_inputs(corpus, tmp_path):
    parquet = tmp_path / "parquet"
    parquet.mkdir()
    (parquet / "untouched.parquet").write_bytes(b"synthetic opaque bytes")
    (tmp_path / "decisions.csv").write_text("synthetic canary; must never be read or applied\n")
    before = snapshot(tmp_path)
    server = mcp_server.build_server(corpus["path"], parquet)
    for view in ["reviewed", "full"]:
        call(server, "describe", iri=corpus["dataset"], view=view)
        call(server, "datasets", view=view)
        call(server, "sparql", query="ASK {}", view=view)
    call(server, "review_queue")
    assert snapshot(tmp_path) == before


def test_missing_and_invalid_store_inputs_do_not_create_or_repair_stores(tmp_path):
    missing = tmp_path / "must-stay-absent"
    with pytest.raises(ValueError, match="existing store directory"):
        mcp_server.build_server(missing, None)
    assert not missing.exists()
    invalid = tmp_path / "invalid-store"
    invalid.mkdir()
    (invalid / "canary").write_bytes(b"unchanged")
    before = snapshot(invalid)
    server = mcp_server.build_server(invalid, None)
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(server, "datasets")
    assert snapshot(invalid) == before


def test_describe_rejects_non_iris_without_fetching(corpus):
    with pytest.raises((ToolError, UnexpectedToolError)):
        call(mcp_server.build_server(corpus["path"], None), "describe", iri="relative/path")
