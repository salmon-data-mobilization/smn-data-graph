"""Actual on-disk, read-only local queries; invented data and no source builds."""

from __future__ import annotations

import gc
import hashlib
from pathlib import Path
import socket
from types import SimpleNamespace

import pyoxigraph as ox
import pytest

from salmongraph import config, iri, provenance, review
from salmongraph.graph import GraphBuilder, L, N
from salmongraph.serve import sparql_server


BASE = "https://example.test/query/"
LABEL = BASE + "label"
XSD_INTEGER = "http://www.w3.org/2001/XMLSchema#integer"


@pytest.fixture(autouse=True)
def offline_layout(monkeypatch):
    attempts = []

    def blocked(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("local query tests must not attempt network access")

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


def write_store(path, quads):
    store = ox.Store(path)
    store.extend(quads)
    store.flush()
    del store
    gc.collect()


def snapshot(path):
    """Inventory, bytes, mode and mtime; read-related atime/ctime are excluded."""
    records = {}
    for item in [path, *sorted(path.rglob("*"))]:
        stat = item.stat()
        records[item.relative_to(path).as_posix()] = (
            stat.st_mode, stat.st_size, stat.st_mtime_ns,
            hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() else None)
    return records


@pytest.fixture
def stored(tmp_path):
    path = tmp_path.resolve() / "corpus-store"
    graph_a, graph_b = N(BASE + "graph/a"), N(BASE + "graph/b")
    b = GraphBuilder()
    b.add(BASE + "a", LABEL, L("bonjour", lang="fr"), graph_a)
    b.add(BASE + "b", LABEL, L("42", "xsd:integer"), graph_b)
    b.add(BASE + "c", LABEL, N(BASE + "object"), graph_b)
    b.add(ox.BlankNode("synthetic"), LABEL, L("plain"), graph_a)
    pending = BASE + "pending"
    b.add(pending, "iop:hasConstraint", BASE + "proposed-constraint", graph_a)
    assert provenance.mark_derived(
        b, pending, graph=graph_a, agent=iri.model_agent("synthetic-model"),
        activity=iri.activity("agent-run", "synthetic-query"),
        evidence="Invented pending interpretation", confidence="medium",
        criticality="critical") == "awaitingReview"
    write_store(path, b.quads)
    before = snapshot(path)
    yield path
    gc.collect()
    assert snapshot(path) == before


def test_select_uses_native_json_terms_unbound_and_order(stored):
    result = sparql_server.query(stored, f"""
        SELECT ?s ?value ?unbound WHERE {{
          ?s <{LABEL}> ?value
          OPTIONAL {{ ?s <{BASE}missing> ?unbound }}
        }} ORDER BY ?s
    """)
    assert result["head"] == {"vars": ["s", "value", "unbound"]}
    rows = result["results"]["bindings"]
    assert len(rows) == 4
    assert all("unbound" not in row for row in rows)
    named = {row["s"]["value"]: row["value"] for row in rows if row["s"]["type"] == "uri"}
    assert list(named) == [BASE + "a", BASE + "b", BASE + "c"]
    assert named[BASE + "a"] == {"type": "literal", "value": "bonjour", "xml:lang": "fr"}
    assert named[BASE + "b"] == {"type": "literal", "value": "42", "datatype": XSD_INTEGER}
    assert named[BASE + "c"] == {"type": "uri", "value": BASE + "object"}
    blank = [row for row in rows if row["s"]["type"] == "bnode"]
    assert len(blank) == 1 and blank[0]["s"]["value"]
    assert blank[0]["value"] == {"type": "literal", "value": "plain"}
    assert sparql_server.query(stored, f"SELECT ?s WHERE {{ ?s <{BASE}absent> ?o }}") == {
        "head": {"vars": ["s"]}, "results": {"bindings": []}}


def test_ask_and_explicit_graph_scope(stored):
    assert sparql_server.query(stored, f"ASK {{ <{BASE}a> <{LABEL}> ?v }}") == {
        "head": {}, "boolean": True}
    assert sparql_server.query(stored, f"ASK {{ <{BASE}default> <{LABEL}> ?v }}") == {
        "head": {}, "boolean": False}
    result = sparql_server.query(stored, f"""
        SELECT DISTINCT ?g WHERE {{ GRAPH ?g {{ ?s <{LABEL}> ?o }} }} ORDER BY ?g
    """)
    assert result["results"]["bindings"] == [
        {"g": {"type": "uri", "value": BASE + "graph/a"}},
        {"g": {"type": "uri", "value": BASE + "graph/b"}}]


@pytest.mark.parametrize("view", ["reviewed", "full"])
@pytest.mark.parametrize("include_named", [False, True])
def test_stored_default_graph_is_refused_by_review_without_filtering(tmp_path, view, include_named):
    path = tmp_path.resolve() / "with-default"
    quads = [ox.Quad(N(BASE + "default"), N(LABEL), L("default only"))]
    if include_named:
        quads.append(ox.Quad(N(BASE + "named"), N(LABEL), L("named fact"), N(BASE + "graph")))
    write_store(path, quads)
    before = snapshot(path)
    with pytest.raises(ValueError, match="review input must be in named graphs"):
        sparql_server.query(path, "ASK { ?s ?p ?o }", view=view)
    assert snapshot(path) == before


def test_empty_named_store_has_an_explicit_empty_query_dataset(tmp_path, monkeypatch):
    path = tmp_path.resolve() / "empty-store"
    write_store(path, [])
    before = snapshot(path)
    original = review.view_store
    datasets = []

    def observed(source, view):
        selected = original(source, view)

        def execute(sparql, **kwargs):
            datasets.append(kwargs)
            return selected.query(sparql, **kwargs)

        return SimpleNamespace(named_graphs=selected.named_graphs, query=execute)

    monkeypatch.setattr(review, "view_store", observed)
    assert sparql_server.query(path, "ASK { ?s ?p ?o }") == {"head": {}, "boolean": False}
    assert datasets == [{"default_graph": []}]
    assert snapshot(path) == before


def test_reviewed_hides_pending_critical_content_and_full_requires_opt_in(stored, monkeypatch):
    def no_decision_or_conversion(*args, **kwargs):
        raise AssertionError("query must not load/apply decisions or convert legacy statements")

    for name in ("apply_ledger", "load_decisions", "convert_legacy_statements"):
        monkeypatch.setattr(review, name, no_decision_or_conversion)
    predicate = N("iop:hasConstraint").value
    pending = f"ASK {{ <{BASE}pending> <{predicate}> ?o }}"
    assert sparql_server.query(stored, pending) == {"head": {}, "boolean": False}
    assert sparql_server.query(stored, pending, view="reviewed") == {"head": {}, "boolean": False}
    assert sparql_server.query(stored, pending, view="full") == {"head": {}, "boolean": True}
    status = provenance.terms().review_status
    result = sparql_server.query(stored, f"SELECT ?status WHERE {{ <{BASE}pending> <{status}> ?status }}")
    assert result["results"]["bindings"] == [{"status": {
        "type": "uri", "value": provenance.terms().values["awaitingReview"]}}]


def test_query_opens_actual_read_only_source_before_materializing_view(stored, monkeypatch):
    opened = []
    original = ox.Store.read_only

    def observed(path):
        source = original(path)
        with pytest.raises(RuntimeError, match="read-write"):
            source.add(ox.Quad(N(BASE + "illegal"), N(LABEL), L("must not persist")))
        opened.append(Path(path))
        return source

    monkeypatch.setattr(sparql_server, "ox", SimpleNamespace(
        Store=SimpleNamespace(read_only=observed), QueryResultsFormat=ox.QueryResultsFormat))
    assert sparql_server.query(stored, "ASK {}") == {"head": {}, "boolean": True}
    assert opened == [stored]


SERVICE_QUERIES = [
    "SELECT * WHERE { SERVICE <https://example.invalid/sparql> { ?s ?p ?o } }",
    "ASK { SERVICE SILENT <https://example.invalid/sparql> { ?s ?p ?o } }",
    "SELECT * WHERE { SERVICE ?endpoint { ?s ?p ?o } }",
    "SELECT * WHERE { { SELECT * WHERE { SERVICE <https://example.invalid/> { ?s ?p ?o } } } }",
    "SELECT * WHERE { OPTIONAL { SERVICE <https://example.invalid/> { ?s ?p ?o } } }",
    "SELECT * WHERE { FILTER EXISTS { SERVICE <https://example.invalid/> { ?s ?p ?o } } }",
    "SELECT * WHERE { FILTER NOT EXISTS { SERVICE <https://example.invalid/> { ?s ?p ?o } } }",
    "SELECT * WHERE { {} UNION { SERVICE <https://example.invalid/> { ?s ?p ?o } } }",
    r"SELECT * WHERE { \u0053ERVICE <https://example.invalid/> { ?s ?p ?o } }",
    r"SELECT * WHERE { S\u0045RVICE SILENT <https://example.invalid/> { ?s ?p ?o } }",
    r"SELECT * WHERE { \U00000053ERVICE <https://example.invalid/> { ?s ?p ?o } }",
    "select * where { service# comment\n silent <https://example.invalid/> { ?s ?p ?o } }",
]
DATASET_QUERIES = [
    "SELECT * FROM <https://example.invalid/data> WHERE { ?s ?p ?o }",
    "ASK FROM NAMED <file:///not-a-real-dataset> { GRAPH ?g { ?s ?p ?o } }",
    "PREFIX ex: <https://example.invalid/> SELECT * FROM ex:data WHERE { ?s ?p ?o }",
    r"SELECT * FR\u004fM <https://example.invalid/data> WHERE { ?s ?p ?o }",
]


@pytest.mark.parametrize("sparql", SERVICE_QUERIES + DATASET_QUERIES)
def test_network_capable_forms_are_structurally_refused_before_store_open(stored, monkeypatch, sparql):
    def must_not_open(*args, **kwargs):
        raise AssertionError("unsafe query reached the store before preflight refusal")

    monkeypatch.setattr(sparql_server, "ox", SimpleNamespace(
        Store=SimpleNamespace(read_only=must_not_open)))
    with pytest.raises(ValueError, match="SERVICE|FROM dataset"):
        sparql_server.query(stored, sparql)


def test_service_and_from_in_literals_comments_and_iris_remain_local(stored):
    result = sparql_server.query(stored, """
        PREFIX service: <https://example.test/>
        SELECT ("SERVICE FROM" AS ?text) (service:FROM AS ?iri) WHERE {
            # SERVICE <https://example.invalid/> and FROM are only a comment
        }
    """)
    assert result["results"]["bindings"] == [{
        "text": {"type": "literal", "value": "SERVICE FROM"},
        "iri": {"type": "uri", "value": "https://example.test/FROM"}}]


@pytest.mark.parametrize("sparql", [
    "INSERT DATA { <urn:s> <urn:p> <urn:o> }", "DELETE WHERE { ?s ?p ?o }",
    "LOAD <https://example.invalid/data>", "CLEAR ALL", "ASK {}; CLEAR ALL",
    "SELECT WHERE {", "", None, b"ASK {}", True,
])
def test_updates_and_invalid_queries_fail_before_store_open(stored, monkeypatch, sparql):
    def must_not_open(*args, **kwargs):
        raise AssertionError("invalid query reached the store")

    monkeypatch.setattr(sparql_server, "ox", SimpleNamespace(
        Store=SimpleNamespace(read_only=must_not_open)))
    with pytest.raises(ValueError, match="query:"):
        sparql_server.query(stored, sparql)


@pytest.mark.parametrize("sparql", ["CONSTRUCT WHERE { ?s ?p ?o }", "DESCRIBE <urn:synthetic>"])
def test_graph_result_contracts_remain_explicitly_unsupported(stored, sparql):
    with pytest.raises(NotImplementedError, match="only SELECT and ASK"):
        sparql_server.query(stored, sparql)


@pytest.mark.parametrize("view", ["effective", "FULL", "", None])
def test_unknown_view_refuses_in_existing_review_api_without_fallback(stored, view):
    with pytest.raises(ValueError, match="view must be one of"):
        sparql_server.query(stored, "ASK {}", view=view)


@pytest.mark.parametrize("kind", ["missing", "file", "nonstore", "invalid-type"])
def test_unknown_store_paths_never_create_or_repair_a_store(tmp_path, kind):
    root = tmp_path.resolve() / "inputs"
    root.mkdir()
    path = root / kind
    if kind == "file":
        path.write_text("Synthetic input; preserve it.\n")
    elif kind == "nonstore":
        path.mkdir()
        (path / "source.txt").write_text("Synthetic nonstore; preserve it.\n")
    elif kind == "invalid-type":
        path = None
    before = snapshot(root)
    with pytest.raises(ValueError, match="query:"):
        sparql_server.query(path, "ASK {}")
    assert snapshot(root) == before


def test_http_server_and_cli_remain_stubs(stored):
    with pytest.raises(NotImplementedError):
        sparql_server.serve(stored)
    with pytest.raises(NotImplementedError):
        sparql_server.main([])
