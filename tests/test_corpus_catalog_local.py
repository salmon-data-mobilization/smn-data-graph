"""Synthetic offline corpus catalog contracts; no source builds or policy decisions."""
from __future__ import annotations

from copy import deepcopy
import socket

import pyoxigraph as ox
import pytest

from salmongraph import catalog, config, iri
from salmongraph.graph import GraphBuilder, L, N
from salmongraph.vocab import UndeclaredIRIError, VocabIndex


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("corpus catalog must not use the network")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                 "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    yield
    assert attempts == []


class ReadOnlyPins:
    """The agreed adapter surface, delegating the real pinned vocabulary guard."""

    def __init__(self, vocab):
        self.cfg = vocab.cfg
        self._vocab = vocab
        self.records = deepcopy(vocab.pins_dict())
        self.names = {key: vocab.graph_iri(key) for key in self.records}
        self.transform = lambda quads: quads
        self.include_paths = []

    def pins_dict(self):
        return deepcopy(self.records)

    def graph_iri(self, key):
        return self.names[key]

    def provenance(self, graph, *, include_paths=False):
        self.include_paths.append(include_paths)
        return self.transform(self._vocab.provenance(graph, include_paths=include_paths))

    def is_guarded(self, value):
        return self._vocab.is_guarded(value)

    def check(self, values):
        return self._vocab.check(values)


def request(vocab):
    return dict(
        corpus_version="fixture edition 1", build_date="2024-02-29",
        datasets=["urn:source:dataset:one", "https://legacy.test/dataset/original"],
        shared_graphs={"identity": "urn:source:identity", "empty": "urn:source:empty"},
        vocab=vocab,
        counts={"urn:source:identity": 2, "urn:source:empty": 0,
                **{vocab.graph_iri(key): pin["triples"]
                   for key, pin in vocab.pins_dict().items()}},
        graph=iri.corpus_graph("catalog", "fixture edition 1", cfg=vocab.cfg),
    )


def state(builder):
    return builder.quads, builder.nquads(), set(builder._guarded), dict(builder.marked)


def seed(builder):
    builder.add("urn:prior", "urn:p", L("retain"), "urn:prior-graph")
    builder.marked["urn:prior-mark"] = "awaitingReview"
    return state(builder)


@pytest.mark.parametrize("alternate", [False, True])
def test_explicit_membership_counts_and_exact_pins_preserve_source(tiny_vocab, alternate):
    cfg = config.Config(base="https://alternate.test/instance/") if alternate else tiny_vocab.cfg
    vocab = VocabIndex(tiny_vocab.sources, cfg=cfg, offline=True)
    builder = GraphBuilder(vocab, cfg=cfg)
    builder.add("urn:source:dataset:one", "dcterms:title", L("Source title", lang="fr"), "urn:source:metadata")
    builder.add("urn:source:dataset:one", "dcterms:license", "urn:source:licence", "urn:source:metadata")
    builder.reify("urn:pending", "urn:left", "skos:closeMatch", "urn:right", "urn:source:identity")
    builder.add("urn:pending", "corp:reviewStatus", "corp:awaitingReview", "urn:source:identity")
    before = set(builder.quads)
    store = builder.to_store()
    vocab.load_into(store)
    store.add_graph(N("urn:source:empty"))
    store.add_graph(N("urn:not-a-member"))
    args = request(vocab)
    store.add_graph(N(args["graph"]))
    args["counts"] = catalog.graph_triple_counts(store)
    store_before = set(store), set(store.named_graphs())

    result = catalog.describe_corpus_release(builder, **args)

    assert result == iri.release(args["corpus_version"], cfg=cfg)
    destination, release = N(args["graph"]), N(result)
    members = set(args["datasets"]) | set(args["shared_graphs"].values()) | {
        vocab.graph_iri(key) for key in vocab.pins_dict()}
    added = set(builder.quads) - before
    assert {q.graph_name for q in added} == {destination}
    assert {q.object.value for q in added if q.subject == release and q.predicate == N("void:subset")} == members
    assert ox.Quad(release, N("pav:version"), L(args["corpus_version"]), destination) in added
    assert ox.Quad(release, N("dcterms:issued"), L("2024-02-29", "xsd:date"), destination) in added
    for value in (result, *args["datasets"]):
        for cls in ("dcat:Dataset", "void:Dataset"):
            assert ox.Quad(N(value), N("rdf:type"), N(cls), destination) in added
    for value in members - set(args["datasets"]):
        assert ox.Quad(N(value), N("void:triples"), L(args["counts"][value]), destination) in added
    assert set(vocab.provenance(args["graph"], include_paths=False)) <= added
    assert {q for q in builder if q.graph_name != destination} == before
    assert (set(store), set(store.named_graphs())) == store_before
    assert not any(q.subject == N("urn:left") and q.predicate == N("skos:closeMatch") for q in builder)
    assert not any(q.subject == release and q.predicate in {
        N("dcterms:title"), N("dcterms:license"), N("dcterms:rights"), N("prov:wasGeneratedBy"),
        N("void:triples"), N("corp:reviewStatus", cfg=cfg)} for q in added)
    assert not any("not-a-member" in str(q) or "loaded from" in str(q) for q in added)
    parsed = set(ox.parse(builder.trig(), format=ox.RdfFormat.TRIG))
    assert parsed == set(builder.quads)


def test_read_only_adapter_order_duplicates_and_reapplication_are_deterministic(tiny_vocab):
    adapter = ReadOnlyPins(tiny_vocab)
    args = request(adapter)
    first = GraphBuilder(adapter)
    catalog.describe_corpus_release(first, **args)
    once = state(first)
    args["datasets"] = list(reversed(args["datasets"])) + args["datasets"]
    args["shared_graphs"] = {"alias": "urn:source:identity", **dict(reversed(list(args["shared_graphs"].items())))}
    args["counts"] = dict(reversed(list(args["counts"].items())))
    adapter.records = dict(reversed(list(adapter.records.items())))
    adapter.transform = lambda quads: list(reversed(quads))
    catalog.describe_corpus_release(first, **args)
    assert state(first) == once
    second = GraphBuilder(adapter)
    catalog.describe_corpus_release(second, **args)
    assert second.quads == first.quads
    assert second.nquads() == first.nquads() and second.trig() == first.trig()
    assert adapter.include_paths == [False, False, False]


def test_empty_explicit_dataset_and_shared_lists_do_not_invent_members(tiny_vocab):
    args = request(tiny_vocab)
    args.update(datasets=[], shared_graphs={})
    builder = GraphBuilder(tiny_vocab)
    result = catalog.describe_corpus_release(builder, **args)
    assert {q.object.value for q in builder if q.subject == N(result) and q.predicate == N("void:subset")} == {
        tiny_vocab.graph_iri(key) for key in tiny_vocab.pins_dict()}
    assert {q.subject.value for q in builder if q.predicate == N("void:triples")} == {
        tiny_vocab.graph_iri(key) for key in tiny_vocab.pins_dict()}


@pytest.mark.parametrize("changes", [
    {"corpus_version": None}, {"corpus_version": 1}, {"corpus_version": ""},
    {"build_date": None}, {"build_date": 20240229}, {"build_date": "2023-02-29"},
    {"build_date": "20240229"}, {"build_date": "2024-2-29"},
    {"build_date": "2024-02-29T00:00:00"}, {"build_date": "2024-02-29 "},
    {"graph": "relative"}, {"graph": ox.BlankNode("destination")},
    {"datasets": None}, {"datasets": "urn:dataset"}, {"datasets": b"urn:dataset"},
    {"datasets": {"urn:dataset"}}, {"datasets": ["relative"]},
    {"datasets": [None]}, {"datasets": [ox.BlankNode("dataset")]},
    {"shared_graphs": []}, {"shared_graphs": {"": "urn:source:identity"}},
    {"shared_graphs": {1: "urn:source:identity"}},
    {"shared_graphs": {"source": "relative"}},
    {"shared_graphs": {"source": ox.BlankNode("source")}},
    {"counts": []}, {"counts": {}}, {"vocab": None}, {"vocab": object()},
])
def test_invalid_requests_are_atomic(tiny_vocab, changes):
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    args = request(tiny_vocab)
    args.update(changes)
    with pytest.raises(ValueError):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("bad", [-1, True, 1.0, "1", None, float("nan")])
@pytest.mark.parametrize("unrelated", [False, True])
def test_all_supplied_counts_are_checked_before_mutation(tiny_vocab, bad, unrelated):
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    args = request(tiny_vocab)
    args["counts"]["urn:unrelated" if unrelated else "urn:source:identity"] = bad
    with pytest.raises(ValueError, match="nonnegative integers"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


def test_relative_unrelated_count_key_is_refused(tiny_vocab):
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    args = request(tiny_vocab)
    args["counts"]["relative"] = 0
    with pytest.raises(ValueError, match="absolute IRI"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("member", ["shared", "vocabulary"])
def test_missing_member_count_is_not_guessed(tiny_vocab, member):
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    args = request(tiny_vocab)
    del args["counts"]["urn:source:identity" if member == "shared" else tiny_vocab.graph_iri("smn")]
    with pytest.raises(ValueError, match="explicit count"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("member", ["destination", "dataset-self", "graph-self"])
def test_self_membership_and_destination_counts_are_refused(tiny_vocab, member):
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    args = request(tiny_vocab)
    if member == "dataset-self":
        args["datasets"].append(iri.release(args["corpus_version"]))
    else:
        value = args["graph"] if member == "destination" else iri.release(args["corpus_version"])
        args["shared_graphs"]["bad"] = value
        args["counts"][value] = 0
    with pytest.raises(ValueError, match="counted member|own subset"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


def test_shared_vocabulary_overlap_is_counted_once(tiny_vocab):
    args = request(tiny_vocab)
    value = tiny_vocab.graph_iri("smn")
    args["shared_graphs"]["explicit-vocab"] = value
    builder = GraphBuilder(tiny_vocab)
    catalog.describe_corpus_release(builder, **args)
    assert sum(q.subject == N(value) and q.predicate == N("void:triples") for q in builder) == 1


def test_supplied_provenance_terms_are_preserved_verbatim(tiny_vocab):
    adapter = ReadOnlyPins(tiny_vocab)
    args = request(adapter)
    note = ox.Quad(N(tiny_vocab.graph_iri("smn")), N("rdfs:comment"),
                   L("Note de la source épinglée", lang="fr"), N(args["graph"]))
    adapter.transform = lambda quads: [*quads, note]
    builder = GraphBuilder(adapter)
    catalog.describe_corpus_release(builder, **args)
    assert note in builder.quads
    before = state(builder)
    catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("count", [2, 3])
def test_preexisting_shared_count_is_retained_or_refused_atomically(tiny_vocab, count):
    args = request(tiny_vocab)
    builder = GraphBuilder(tiny_vocab)
    prior = builder.add("urn:source:identity", "void:triples", L(count), args["graph"])
    before = seed(builder)
    if count == 2:
        catalog.describe_corpus_release(builder, **args)
        assert prior in builder.quads
        assert sum(q.subject == N("urn:source:identity") and q.predicate == N("void:triples")
                   for q in builder) == 1
    else:
        with pytest.raises(ValueError, match="conflicting count"):
            catalog.describe_corpus_release(builder, **args)
        assert state(builder) == before


@pytest.mark.parametrize("kind", ["pin-count", "pin-record", "pin-key", "pin-map", "graph-iri", "duplicate-graph", "cfg"])
def test_malformed_adapter_pins_are_atomic(tiny_vocab, kind):
    adapter = ReadOnlyPins(tiny_vocab)
    args = request(adapter)
    if kind == "pin-count":
        adapter.records["smn"]["triples"] = True
    elif kind == "pin-record":
        adapter.records["smn"] = []
    elif kind == "pin-key":
        adapter.records[""] = adapter.records.pop("smn")
    elif kind == "pin-map":
        adapter.records = []
    elif kind == "graph-iri":
        adapter.names["smn"] = "relative"
    elif kind == "duplicate-graph":
        adapter.names["smn"] = adapter.names["psc"]
    else:
        adapter.cfg = config.Config(base="https://different.test/")
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    with pytest.raises(ValueError):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


def test_pin_snapshot_count_mismatch_is_refused(tiny_vocab):
    args = request(tiny_vocab)
    args["counts"][tiny_vocab.graph_iri("smn")] += 1
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    with pytest.raises(ValueError, match="pin count disagrees"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("kind", ["not-iterable", "not-quad", "default", "other-graph", "other-subject", "missing-count", "wrong-count", "missing-type"])
def test_invalid_provenance_is_atomic(tiny_vocab, kind):
    adapter = ReadOnlyPins(tiny_vocab)
    args = request(adapter)
    target = N(tiny_vocab.graph_iri("smn"))

    def alter(quads):
        if kind == "not-iterable":
            return None
        if kind == "not-quad":
            return ["quad"]
        if kind in {"default", "other-graph", "other-subject"}:
            graph = ox.DefaultGraph() if kind == "default" else N("urn:other-graph") if kind == "other-graph" else N(args["graph"])
            return [*quads, ox.Quad(N("urn:other") if kind == "other-subject" else target, N("urn:p"), L("value"), graph)]
        if kind in {"missing-count", "wrong-count"}:
            out = [q for q in quads if not (q.subject == target and q.predicate == N("void:triples"))]
            if kind == "wrong-count":
                out.append(ox.Quad(target, N("void:triples"), L(9999), N(args["graph"])))
            return out
        return [q for q in quads if not (q.subject == target and q.predicate == N("rdf:type") and q.object == N("void:Dataset"))]

    adapter.transform = alter
    builder = GraphBuilder(tiny_vocab)
    before = seed(builder)
    with pytest.raises(ValueError, match="provenance"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("predicate,value", [
    ("pav:version", L("wrong")), ("dcterms:issued", L("2024-03-01", "xsd:date")),
])
def test_existing_corpus_scalar_conflicts_are_atomic(tiny_vocab, predicate, value):
    args = request(tiny_vocab)
    builder = GraphBuilder(tiny_vocab)
    builder.add(iri.release(args["corpus_version"]), predicate, value, args["graph"])
    before = seed(builder)
    with pytest.raises(ValueError, match="conflicting version or date"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


@pytest.mark.parametrize("change", ["date", "add-dataset", "remove-dataset", "shared", "count"])
def test_changed_descriptions_are_refused_after_equal_reapplication(tiny_vocab, change):
    args = request(tiny_vocab)
    builder = GraphBuilder(tiny_vocab)
    catalog.describe_corpus_release(builder, **args)
    once = state(builder)
    catalog.describe_corpus_release(builder, **args)
    assert state(builder) == once
    if change == "date":
        args["build_date"] = "2024-03-01"
    elif change == "add-dataset":
        args["datasets"].append("urn:new-dataset")
    elif change == "remove-dataset":
        args["datasets"].pop()
    elif change == "shared":
        del args["shared_graphs"]["empty"]
    else:
        args["counts"]["urn:source:identity"] += 1
    with pytest.raises(ValueError, match="conflicting"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == once


@pytest.mark.parametrize("predicate,value", [
    ("void:triples", L(9999)), ("dcterms:title", L("Wrong title", lang="en")),
    ("dcterms:identifier", L("sha256:wrong")), ("pav:version", L("wrong-version")),
    ("pav:retrievedFrom", N("https://wrong.test/source")),
])
def test_existing_pin_fact_conflicts_are_atomic(tiny_vocab, predicate, value):
    args = request(tiny_vocab)
    builder = GraphBuilder(tiny_vocab)
    builder.add(tiny_vocab.graph_iri("smn"), predicate, value, args["graph"])
    before = seed(builder)
    with pytest.raises(ValueError, match="conflicting"):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


def test_other_catalog_conflicts_are_preserved(tiny_vocab):
    args = request(tiny_vocab)
    builder = GraphBuilder(tiny_vocab)
    prior = builder.add("urn:source:identity", "void:triples", L(123), "urn:other-catalog")
    other = builder.add(iri.release(args["corpus_version"]), "dcterms:issued", L("1999-01-01", "xsd:date"), "urn:other-catalog")
    catalog.describe_corpus_release(builder, **args)
    assert prior in builder.quads and other in builder.quads


@pytest.mark.parametrize("source", ["dataset", "shared", "provenance"])
def test_supplied_vocab_guard_checks_all_new_iri_positions(tiny_vocab, source):
    adapter = ReadOnlyPins(tiny_vocab)
    args = request(adapter)
    undeclared = config.SMN_NS + "UndeclaredCatalogTerm"
    if source == "dataset":
        args["datasets"].append(undeclared)
    elif source == "shared":
        args["shared_graphs"]["bad"] = undeclared
        args["counts"][undeclared] = 0
    else:
        adapter.transform = lambda quads: [*quads, ox.Quad(N(tiny_vocab.graph_iri("smn")), N("rdfs:seeAlso"), N(undeclared), N(args["graph"]))]
    builder = GraphBuilder(cfg=tiny_vocab.cfg)
    before = seed(builder)
    with pytest.raises(UndeclaredIRIError):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


def test_caller_guard_is_checked_independently(tiny_vocab):
    caller_vocab = VocabIndex(tiny_vocab.sources, cfg=tiny_vocab.cfg, offline=True)
    # The caller has a narrower pin declaration; the supplied guard still
    # checks the real source pin instead of disabling guarding for this test.
    declared = config.SMN_NS + "TermA"
    assert tiny_vocab.exists(declared)
    caller_vocab._declared["smn"] = frozenset()
    args = request(tiny_vocab)
    args["datasets"].append(declared)
    builder = GraphBuilder(caller_vocab)
    before = seed(builder)
    with pytest.raises(UndeclaredIRIError):
        catalog.describe_corpus_release(builder, **args)
    assert state(builder) == before


def test_description_requires_a_builder(tiny_vocab):
    with pytest.raises(ValueError, match="GraphBuilder"):
        catalog.describe_corpus_release(None, **request(tiny_vocab))
