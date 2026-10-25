"""Synthetic structural catalog controls; no source builds or network access."""
from __future__ import annotations

import socket

import pyoxigraph as ox
import pytest

from salmongraph import catalog, config, iri
from salmongraph.graph import GraphBuilder, L, N
from salmongraph.vocab import UndeclaredIRIError


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("local catalog must not use the network")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                 "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    yield
    assert attempts == []


def test_actual_named_counts_are_sorted_include_empty_and_ignore_default():
    store = ox.Store()
    a, z, empty = map(N, ("https://source.test/a", "https://source.test/z", "urn:source:empty"))
    q = ox.Quad(N("urn:s"), N("urn:p"), L("unchanged"), z)
    store.add(q)
    store.add(q)  # RDF duplicate insertion does not add another quad.
    store.add(ox.Quad(N("urn:s"), N("urn:p"), L(2), a))
    store.add(ox.Quad(N("urn:other"), N("urn:p"), L(3), a))
    store.add(ox.Quad(N("urn:default"), N("urn:p"), L(4)))
    store.add_graph(empty)
    before = set(store), set(store.named_graphs())
    assert catalog.graph_triple_counts(store) == {a.value: 2, z.value: 1, empty.value: 0}
    assert list(catalog.graph_triple_counts(store)) == sorted((a.value, z.value, empty.value))
    assert (set(store), set(store.named_graphs())) == before


def test_default_only_and_empty_store_have_no_named_counts():
    store = ox.Store()
    assert catalog.graph_triple_counts(store) == {}
    store.add(ox.Quad(N("urn:s"), N("urn:p"), L(1)))
    assert catalog.graph_triple_counts(store) == {} and len(store) == 1


@pytest.mark.parametrize("with_quad", [False, True])
def test_blank_named_graph_is_refused_without_changing_store(with_quad):
    store = ox.Store()
    name = ox.BlankNode("source-graph")
    store.add_graph(name)
    if with_quad:
        store.add(ox.Quad(N("urn:s"), N("urn:p"), L(1), name))
    before = set(store), set(store.named_graphs())
    with pytest.raises(ValueError, match="blank-node"):
        catalog.graph_triple_counts(store)
    assert (set(store), set(store.named_graphs())) == before


def test_counts_require_the_actual_store_interface():
    with pytest.raises(ValueError, match="Store"):
        catalog.graph_triple_counts([])


@pytest.mark.parametrize("alternate", [False, True])
def test_explicit_source_graphs_and_pending_statements_are_preserved(tiny_vocab, alternate):
    cfg = config.Config(base="https://alternate.test/instance/") if alternate else config.Config()
    builder = GraphBuilder(tiny_vocab, cfg=cfg)
    source = "https://legacy.test/graph/original-metadata"
    empty = "urn:legacy:empty"
    destination = iri.corpus_graph("catalog", "test-release", cfg=cfg)
    builder.add("urn:source-dataset", "dcterms:title", L("Source title"), source)
    builder.reify("urn:candidate", "urn:native-a", "skos:exactMatch", "urn:native-b", source)
    before = set(builder.quads)
    store = builder.to_store()
    store.add_graph(N(empty))
    counts = catalog.graph_triple_counts(store)
    result = catalog.describe_dataset_release(builder, slug="fixture", version="source edition 1",
        graphs={"original": source, "empty": empty}, counts=counts, graph=destination)
    assert result == iri.dataset("fixture", "source edition 1", cfg=cfg)
    assert set(q for q in builder if q.graph_name != N(destination)) == before
    assert ox.Quad(N("urn:native-a"), N("skos:exactMatch"), N("urn:native-b"), N(source)) not in builder.quads
    added = set(builder.quads) - before
    assert added == {
        ox.Quad(N(result), N("rdf:type"), N("dcat:Dataset"), N(destination)),
        ox.Quad(N(result), N("rdf:type"), N("void:Dataset"), N(destination)),
        *(ox.Quad(N(result), N("void:subset"), N(member), N(destination)) for member in (source, empty)),
        *(ox.Quad(N(member), N("rdf:type"), N("void:Dataset"), N(destination)) for member in (source, empty)),
        *(ox.Quad(N(member), N("void:triples"), L(counts[member]), N(destination)) for member in (source, empty)),
    }
    once = builder.nquads()
    catalog.describe_dataset_release(builder, slug="fixture", version="source edition 1",
        graphs={"empty": empty, "original": source}, counts=dict(reversed(list(counts.items()))), graph=destination)
    assert builder.nquads() == once


def test_empty_explicit_membership_does_not_invent_graphs_or_counts():
    builder = GraphBuilder()
    result = catalog.describe_dataset_release(builder, slug="empty", version="1",
        graphs={}, counts={}, graph="urn:catalog")
    assert result == iri.dataset("empty", "1") and len(builder) == 2
    assert {q.predicate for q in builder} == {N("rdf:type")}


@pytest.mark.parametrize("changes", [
    {"slug": "bad slug"}, {"version": ""}, {"version": 1},
    {"graph": "relative"}, {"graph": ox.BlankNode("catalog")},
    {"graphs": {"source": "relative"}}, {"graphs": {"": "urn:source"}},
    {"graphs": {"source": ox.BlankNode("source")}}, {"graphs": []},
    {"counts": {}}, {"counts": {"urn:source": -1}},
    {"counts": {"urn:source": True}}, {"counts": {"urn:source": 1.0}},
    {"counts": {"urn:source": "1"}}, {"counts": {"urn:source": None}},
    {"counts": {"urn:source": float("nan")}},
    {"counts": {"urn:source": 1, "relative": 3}}, {"counts": []},
    {"graph": "urn:source"},
])
def test_invalid_description_inputs_leave_caller_unchanged(changes):
    builder = GraphBuilder()
    builder.add("urn:prior", "urn:p", L("retain"), "urn:prior-graph")
    before = builder.quads, builder.nquads(), set(builder._guarded), dict(builder.marked)
    kwargs = dict(slug="fixture", version="1", graphs={"source": "urn:source"},
                  counts={"urn:source": 1}, graph="urn:catalog")
    kwargs.update(changes)
    with pytest.raises(ValueError):
        catalog.describe_dataset_release(builder, **kwargs)
    assert (builder.quads, builder.nquads(), set(builder._guarded), dict(builder.marked)) == before


def test_vocab_refusal_is_staged_before_caller_mutation(tiny_vocab):
    builder = GraphBuilder(tiny_vocab)
    builder.add("urn:prior", "urn:p", L("retain"), "urn:prior-graph")
    before = builder.quads, set(builder._guarded)
    undeclared = config.SMN_NS + "UndeclaredCatalogGraph"
    with pytest.raises(UndeclaredIRIError):
        catalog.describe_dataset_release(builder, slug="fixture", version="1",
            graphs={"source": undeclared}, counts={undeclared: 1}, graph="urn:catalog")
    assert (builder.quads, set(builder._guarded)) == before


def test_changed_count_on_repeated_description_is_refused_atomically():
    builder = GraphBuilder()
    kwargs = dict(slug="fixture", version="1", graphs={"source": "urn:source"}, graph="urn:catalog")
    catalog.describe_dataset_release(builder, counts={"urn:source": 1}, **kwargs)
    before = builder.quads, builder.nquads(), set(builder._guarded)
    with pytest.raises(ValueError, match="conflicting count"):
        catalog.describe_dataset_release(builder, counts={"urn:source": 2}, **kwargs)
    assert (builder.quads, builder.nquads(), set(builder._guarded)) == before


def test_preexisting_caller_count_conflict_is_refused_before_description():
    builder = GraphBuilder()
    builder.add("urn:source", "void:triples", L(9), "urn:catalog")
    before = builder.quads, builder.nquads(), set(builder._guarded)
    with pytest.raises(ValueError, match="conflicting count"):
        catalog.describe_dataset_release(builder, slug="fixture", version="1",
            graphs={"source": "urn:source"}, counts={"urn:source": 1}, graph="urn:catalog")
    assert (builder.quads, builder.nquads(), set(builder._guarded)) == before


def test_equal_count_and_overlapping_member_are_allowed_across_datasets():
    builder = GraphBuilder()
    kwargs = dict(version="1", graphs={"source": "urn:shared-source"},
                  counts={"urn:shared-source": 3}, graph="urn:catalog")
    first = catalog.describe_dataset_release(builder, slug="first", **kwargs)
    second = catalog.describe_dataset_release(builder, slug="second", **kwargs)
    assert {q.subject.value for q in builder if q.predicate == N("void:subset")} == {first, second}
    assert sum(q.predicate == N("void:triples") for q in builder) == 1
    before = builder.nquads()
    catalog.describe_dataset_release(builder, slug="second", **kwargs)
    assert builder.nquads() == before


def test_other_catalog_count_is_preserved_without_global_override():
    builder = GraphBuilder()
    prior = builder.add("urn:source", "void:triples", L(9), "urn:other-catalog")
    catalog.describe_dataset_release(builder, slug="fixture", version="1",
        graphs={"source": "urn:source"}, counts={"urn:source": 1}, graph="urn:catalog")
    assert prior in builder.quads
    assert ox.Quad(N("urn:source"), N("void:triples"), L(1), N("urn:catalog")) in builder.quads


def test_descriptions_require_a_builder():
    with pytest.raises(ValueError, match="GraphBuilder"):
        catalog.describe_dataset_release(None, slug="fixture", version="1", graphs={}, counts={}, graph="urn:catalog")
    with pytest.raises(ValueError, match="GraphBuilder"):
        catalog.describe_corpus_release(None, corpus_version="1", build_date="2000-01-01",
            datasets=[], shared_graphs={}, vocab=None, counts={}, graph="urn:catalog")
