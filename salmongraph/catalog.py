"""Structural VoID/DCAT descriptions of explicit datasets and corpus releases.

Descriptions preserve supplied member IRIs, counts and vocabulary provenance.
Dataset helpers add only types, membership and counts. Corpus descriptions add
an explicit release version/date and supplied path-free vocabulary pin facts;
no title, aggregate licence, review status or scientific compatibility is
inferred. Counts are a caller snapshot, not an audit by this module. Equal
reapplication is idempotent; conflicting destination metadata is refused before
caller mutation. RDF source graphs remain distinct from these descriptions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Mapping, Sequence

import pyoxigraph as ox

from . import iri
from .graph import GraphBuilder, L

if TYPE_CHECKING:  # pragma: no cover
    from .vocab import VocabIndex

__all__ = ["graph_triple_counts", "describe_dataset_release", "describe_corpus_release"]


def graph_triple_counts(store: "ox.Store") -> dict[str, int]:
    """Actual quad counts per IRI-named graph, sorted by graph IRI.

    Explicitly empty named graphs count as zero. Default-graph quads are
    outside this named-graph scope; this is not a total-store audit. A blank
    graph name is refused rather than omitted or assigned an invented IRI.
    The supplied store is only read.
    """
    if not isinstance(store, ox.Store):
        raise ValueError("catalog: counts require a pyoxigraph Store")
    names = list(store.named_graphs())
    if any(not isinstance(name, ox.NamedNode) for name in names):
        raise ValueError("catalog: named graphs must have IRIs, not blank-node names")
    return {name.value: sum(1 for _ in store.quads_for_pattern(None, None, None, name))
            for name in sorted(names, key=lambda name: name.value)}


def _graph_iri(value: object, label: str) -> ox.NamedNode:
    # Do not expand CURIEs or mint replacements for explicitly supplied IRIs.
    if not isinstance(value, str) or not value:
        raise ValueError(f"catalog: {label} must be a nonempty IRI string")
    try:
        return ox.NamedNode(value)
    except ValueError as exc:
        raise ValueError(f"catalog: {label} must be an absolute IRI") from exc


def describe_dataset_release(builder: "GraphBuilder", *, slug: str, version: str,
                             graphs: Mapping[str, str], counts: Mapping[str, int], graph: str) -> str:
    """VoID/DCAT for one dataset release and its named graphs; returns the dataset IRI.

    The DCAT core (title, licence, attribution, distributions) is already in
    the dataset's own ``metadata`` graph; this adds only structural types,
    explicit ``void:subset`` membership and supplied ``void:triples`` counts.
    Member graph IRIs are preserved verbatim, including source graph names
    outside the current layout. Counts may include other graphs, but every
    member needs an explicit nonnegative integer count; no zero is guessed.

    Counts describe the caller's snapshot (use :func:`graph_triple_counts`);
    this function has no source store with which to verify that snapshot.
    The destination must differ from the members so writing the description
    cannot invalidate a member count. A different count already recorded for
    a member in that destination is refused, never overwritten; counts in
    other catalog graphs are untouched. All inputs and vocabulary are checked
    before the caller is extended. No source metadata, rights, provenance,
    identity or scientific approval is inferred.
    """
    if not isinstance(builder, GraphBuilder):
        raise ValueError("catalog: description requires a GraphBuilder")
    if not isinstance(slug, str) or not isinstance(version, str):
        raise ValueError("catalog: slug and version must be strings")
    dataset = ox.NamedNode(iri.dataset(slug, version, cfg=builder.cfg))
    destination = _graph_iri(graph, "destination graph")
    if not isinstance(graphs, Mapping) or not isinstance(counts, Mapping):
        raise ValueError("catalog: graphs and counts must be mappings")
    supplied_graphs, supplied_counts = dict(graphs), dict(counts)
    members: set[ox.NamedNode] = set()
    for part, value in supplied_graphs.items():
        if not isinstance(part, str) or not part:
            raise ValueError("catalog: graph labels must be nonempty strings")
        members.add(_graph_iri(value, "member graph"))
    for value, count in supplied_counts.items():
        _graph_iri(value, "count graph")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError("catalog: graph counts must be nonnegative integers")
    if destination in members:
        raise ValueError("catalog: destination graph must not be a counted member")
    if any(member.value not in supplied_counts for member in members):
        raise ValueError("catalog: every member graph needs an explicit count")
    expected_counts = {member: L(supplied_counts[member.value]) for member in members}
    count_predicate = ox.NamedNode(builder.cfg.ns["void"] + "triples")
    for quad in builder:
        if (quad.graph_name == destination and quad.predicate == count_predicate
                and quad.subject in expected_counts
                and quad.object != expected_counts[quad.subject]):
            raise ValueError("catalog: member graph has a conflicting count in the destination")

    staged = GraphBuilder(builder.vocab, cfg=builder.cfg)
    staged.type(dataset, "dcat:Dataset", destination)
    staged.type(dataset, "void:Dataset", destination)
    for member in sorted(members, key=lambda node: node.value):
        staged.add(dataset, "void:subset", member, destination)
        staged.type(member, "void:Dataset", destination)
        staged.add(member, "void:triples", expected_counts[member], destination)
    staged.assert_vocab()
    builder.extend(staged.quads)
    return dataset.value


def describe_corpus_release(builder: "GraphBuilder", *, corpus_version: str, build_date: str,
                            datasets: Sequence[str], shared_graphs: Mapping[str, str],
                            vocab: "VocabIndex", counts: Mapping[str, int], graph: str) -> str:
    """Describe explicit corpus membership and supplied vocabulary pins.

    Returns ``iri.release(corpus_version)``. Dataset IRIs and named graph
    identities are used verbatim. Only the release's types, version, issued
    date, explicit subsets, dataset types, named graph types/counts and the
    supplied path-free vocabulary provenance are added. No title, aggregate
    licence, analytical compatibility or review decision is inferred.

    ``counts`` is the caller's snapshot, not an audit of a source store.
    Every shared/vocabulary graph requires an explicit nonnegative integer
    count; vocabulary counts must also agree with the supplied pins and
    provenance. Other snapshot entries are validated but not catalogued.
    The destination cannot count itself. Dataset graph descriptions belong
    to :func:`describe_dataset_release`, not a guess from dataset IRIs.

    ``vocab`` may be a VocabIndex or the read-only release adapter exposing
    ``cfg``, ``pins_dict()``, ``graph_iri(key)``, ``provenance(graph,
    include_paths=False)``, ``is_guarded(iri)`` and ``check(iris)``. Its
    provenance is preserved as RDF terms; no original source is loaded or
    rehashed. Both its guard and any caller vocabulary guard check additions.

    All checks precede caller mutation. In this destination an existing
    versioned corpus description must retain its membership, and conflicting
    dates, counts or pin facts are refused. Equal reapplication is idempotent;
    descriptions in other named graphs remain untouched.
    """
    import datetime as dt

    from .io.det import sorted_quads

    if not isinstance(builder, GraphBuilder):
        raise ValueError("catalog: description requires a GraphBuilder")
    if not isinstance(corpus_version, str):
        raise ValueError("catalog: corpus_version must be a string")
    release = ox.NamedNode(iri.release(corpus_version, cfg=builder.cfg))
    try:
        if not isinstance(build_date, str) or dt.date.fromisoformat(build_date).isoformat() != build_date:
            raise ValueError
    except ValueError as exc:
        raise ValueError("catalog: build_date must be a valid YYYY-MM-DD date") from exc
    destination = _graph_iri(graph, "destination graph")
    if isinstance(datasets, (str, bytes)) or not isinstance(datasets, Sequence):
        raise ValueError("catalog: datasets must be a sequence of IRI strings")
    dataset_nodes = {_graph_iri(value, "dataset") for value in datasets}
    if not isinstance(shared_graphs, Mapping) or not isinstance(counts, Mapping):
        raise ValueError("catalog: shared_graphs and counts must be mappings")
    shared_nodes: set[ox.NamedNode] = set()
    for label, value in dict(shared_graphs).items():
        if not isinstance(label, str) or not label:
            raise ValueError("catalog: graph labels must be nonempty strings")
        shared_nodes.add(_graph_iri(value, "shared graph"))
    supplied_counts = dict(counts)
    for value, count in supplied_counts.items():
        _graph_iri(value, "count graph")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError("catalog: graph counts must be nonnegative integers")

    methods = ("pins_dict", "graph_iri", "provenance", "is_guarded", "check")
    if any(not callable(getattr(vocab, name, None)) for name in methods):
        raise ValueError("catalog: vocab must supply pin provenance and vocabulary guard methods")
    if getattr(vocab, "cfg", None) != builder.cfg:
        raise ValueError("catalog: vocabulary configuration must match the builder")
    pins = vocab.pins_dict()
    if not isinstance(pins, Mapping):
        raise ValueError("catalog: vocabulary pins must be a mapping")
    pin_counts: dict[ox.NamedNode, int] = {}
    for key, pin in dict(pins).items():
        if not isinstance(key, str) or not key or not isinstance(pin, Mapping):
            raise ValueError("catalog: vocabulary pins need named mapping records")
        node = _graph_iri(vocab.graph_iri(key), "vocabulary graph")
        count = pin.get("triples")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError("catalog: vocabulary pin counts must be nonnegative integers")
        if node in pin_counts:
            raise ValueError("catalog: vocabulary keys must identify distinct graphs")
        pin_counts[node] = count
    counted_nodes = shared_nodes | set(pin_counts)
    if destination in counted_nodes:
        raise ValueError("catalog: destination graph must not be a counted member")
    if release in dataset_nodes | counted_nodes:
        raise ValueError("catalog: a corpus release cannot be its own subset")
    if any(node.value not in supplied_counts for node in counted_nodes):
        raise ValueError("catalog: every member graph needs an explicit count")
    if any(supplied_counts[node.value] != count for node, count in pin_counts.items()):
        raise ValueError("catalog: vocabulary pin count disagrees with supplied graph count")

    ns = builder.cfg.ns
    count_predicate = ox.NamedNode(ns["void"] + "triples")
    type_predicate = ox.NamedNode(ns["rdf"] + "type")
    subset_predicate = ox.NamedNode(ns["void"] + "subset")
    version_predicate = ox.NamedNode(ns["pav"] + "version")
    issued_predicate = ox.NamedNode(ns["dcterms"] + "issued")
    void_dataset = ox.NamedNode(ns["void"] + "Dataset")
    try:
        pin_quads = list(vocab.provenance(destination.value, include_paths=False))
    except TypeError as exc:
        raise ValueError("catalog: vocabulary provenance must supply quads") from exc
    pin_facts: dict[tuple[ox.NamedNode, ox.NamedNode], set] = {}
    for quad in pin_quads:
        if (not isinstance(quad, ox.Quad) or quad.graph_name != destination
                or quad.subject not in pin_counts):
            raise ValueError("catalog: vocabulary provenance must describe its graphs in the destination")
        pin_facts.setdefault((quad.subject, quad.predicate), set()).add(quad.object)
    for node, count in pin_counts.items():
        if (pin_facts.get((node, count_predicate)) != {L(count)}
                or void_dataset not in pin_facts.get((node, type_predicate), set())):
            raise ValueError("catalog: vocabulary provenance must include matching graph type and count")

    staged = GraphBuilder(vocab, cfg=builder.cfg)
    staged.extend(sorted_quads(pin_quads))
    staged.type(release, "dcat:Dataset", destination)
    staged.type(release, "void:Dataset", destination)
    staged.add(release, version_predicate, L(corpus_version), destination)
    staged.add(release, issued_predicate, L(build_date, "xsd:date"), destination)
    for node in sorted(dataset_nodes, key=lambda node: node.value):
        staged.type(node, "dcat:Dataset", destination)
        staged.type(node, "void:Dataset", destination)
    for node in sorted(counted_nodes, key=lambda node: node.value):
        staged.type(node, "void:Dataset", destination)
        staged.add(node, count_predicate, L(supplied_counts[node.value]), destination)
    members = dataset_nodes | counted_nodes
    for node in sorted(members, key=lambda node: node.value):
        staged.add(release, subset_predicate, node, destination)

    expected: dict[tuple[ox.NamedNode, ox.NamedNode], set] = {}
    for quad in staged:
        expected.setdefault((quad.subject, quad.predicate), set()).add(quad.object)
    # These optional fields come from VocabIndex.provenance, including their
    # absence. A stale optional pin claim must not survive a new description.
    pin_predicates = {predicate for _, predicate in pin_facts} | {
        ox.NamedNode(ns[prefix] + local) for prefix, local in (
            ("pav", "version"), ("owl", "versionInfo"), ("pav", "retrievedFrom"),
            ("dcterms", "source"), ("rdfs", "seeAlso"))}
    existing_members: set = set()
    described = False
    for quad in builder:
        if quad.graph_name != destination:
            continue
        if quad.subject == release:
            if quad.predicate == subset_predicate:
                existing_members.add(quad.object)
                described = True
            elif quad.predicate in (version_predicate, issued_predicate):
                described = True
                if quad.object not in expected[(release, quad.predicate)]:
                    raise ValueError("catalog: corpus has a conflicting version or date in the destination")
        if (quad.subject in counted_nodes and quad.predicate == count_predicate
                and quad.object not in expected[(quad.subject, count_predicate)]):
            raise ValueError("catalog: member graph has a conflicting count in the destination")
        if (quad.subject in pin_counts and quad.predicate in pin_predicates
                and quad.object not in expected.get((quad.subject, quad.predicate), set())):
            raise ValueError("catalog: vocabulary has conflicting provenance in the destination")
    if described and existing_members != members:
        raise ValueError("catalog: corpus has conflicting subset membership in the destination")

    staged.assert_vocab()
    if builder.vocab is not None and builder.vocab is not vocab:
        caller_guard = GraphBuilder(builder.vocab, cfg=builder.cfg)
        caller_guard.extend(staged.quads)
        caller_guard.assert_vocab()
    builder.extend(sorted_quads(staged.quads))
    return release.value
