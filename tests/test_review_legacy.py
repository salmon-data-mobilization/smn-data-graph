"""The legacy NuSEDS RDF 1.1 candidates become RDF 1.2 reifiers without losing anything.

Candidates are produced by the pipeline's own ``review_assertion`` (the
Codex-owned legacy code, called unchanged), with fictional identifiers.
"""

from __future__ import annotations

import importlib.util
import json
import socket
from pathlib import Path

import pyoxigraph as ox
import pytest

from salmongraph import config, iri, provenance, review
from salmongraph.graph import RDF_REIFIES, N

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nuseds_pipeline_for_review", ROOT / "pipelines/psf-nuseds-cleaned.py")
nuseds = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(nuseds)
C = nuseds.C
RDF = config.STATIC_NS["rdf"]
LEGACY_PARTS = {RDF + "subject", RDF + "predicate", RDF + "object"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("legacy conversion tests must be offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def candidates():
    """Three genuine legacy candidates plus one unmarked source rdf:Statement."""
    g = C.G()
    xw, identity, metadata = nuseds.GRAPHS["crosswalk"], nuseds.GRAPHS["identity"], nuseds.GRAPHS["metadata"]
    cu, dcu = C.ident("cu", "psf", 9001), C.ident("cu", "dfo", "FIXTURE-01")
    context = {"cuid": 9001, "FULL_CU_IN": "FIXTURE-01", "IndexId": ["9001-PKE"], "observed_year_bounds": [1990, 1999]}
    made = {
        "crosswalk": nuseds.review_assertion(
            g, cu, "skos:closeMatch", dcu, xw, evidence=[nuseds.SRC_DS, nuseds.META_URL], confidence="lowConfidence",
            justification=nuseds.SEMAPV_AGENT,
            note="Candidate PSF-to-DFO CU correspondence from source row pairings. " + json.dumps(context, sort_keys=True)),
        "membership": nuseds.review_assertion(
            g, C.ident("population", "dfo-nuseds", 77), "smn:populationOf", cu, identity,
            evidence=[nuseds.SRC_DS, nuseds.META_URL], note='Source population-to-CU pairing. {"POP_ID": 77}'),
        "label": nuseds.review_assertion(
            g, f"{C.BASE}id/variable/fixture/MAX_ESTIMATE", "rdfs:label", C.L("Maximum estimate", lang="en"), metadata,
            evidence=[nuseds.SRC_DS], note="Critical source-field interpretation awaiting review."),
    }
    source_statement = "https://example.test/source-statement"
    for p, o in (("rdf:type", "rdf:Statement"), ("rdf:subject", "https://example.test/a"),
                 ("rdf:predicate", "skos:related"), ("rdf:object", "https://example.test/b")):
        g.add(source_statement, p, o, metadata)
    return list(g.quads), made, source_statement


def statement(quads, node):
    found = [q.object for q in quads if q.subject == N(node) and q.predicate == N(RDF_REIFIES)]
    assert len(found) == 1
    return found[0]


def test_candidates_become_reifiers_keeping_sources_context_and_pairings():
    quads, made, source_statement = candidates()
    original = {node: {(q.predicate, q.object, q.graph_name) for q in quads if q.subject == N(node)}
                for node in made.values()}
    converted = review.convert_legacy_statements(quads)
    out = list(converted.quads)
    assert converted.converted == tuple(sorted(made.values()))
    for name, node in made.items():
        props = {(q.predicate.value, q.object): q.graph_name for q in out if q.subject == N(node)}
        spo = {q.predicate.value: q.object for q in quads if q.subject == N(node) and q.predicate.value in LEGACY_PARTS}
        triple = statement(out, node)
        assert (triple.subject, triple.predicate, triple.object) == (spo[RDF + "subject"], spo[RDF + "predicate"],
                                                                     spo[RDF + "object"])
        assert not any(p in LEGACY_PARTS for p, _ in props)
        assert (RDF + "type", N(RDF + "Statement")) not in props
        kept = {(p, o, g) for p, o, g in original[node] if p.value not in LEGACY_PARTS and p.value != RDF + "type"}
        assert kept <= {(q.predicate, q.object, q.graph_name) for q in out if q.subject == N(node)}
        for _, source, _ in [x for x in original[node] if x[0] == N("dcterms:source")]:
            assert (config.STATIC_NS["prov"] + "wasDerivedFrom", source) in props
        assert not any((q.subject, q.predicate, q.object) == (triple.subject, triple.predicate, triple.object) for q in out)
    untouched = {q for q in quads if q.subject == N(source_statement)}
    assert untouched <= set(out)                                        # unmarked source data is left alone
    queue = review.review_queue(out)
    assert {row.target for row in queue} == set(made.values())
    crosswalk = next(row for row in queue if row.target == made["crosswalk"])
    assert '"FULL_CU_IN": "FIXTURE-01"' in crosswalk.evidence and nuseds.SRC_DS in crosswalk.evidence
    assert (crosswalk.criticality, crosswalk.confidence) == ("critical", "low")
    again = review.convert_legacy_statements(out)
    assert again.quads == converted.quads and again.converted == ()


def test_unconverted_candidates_are_refused_by_decisions_and_views(tmp_path):
    quads, made, _ = candidates()
    for call in (lambda: review.apply_ledger(quads, [], review_graph=iri.corpus_graph("review", "fixture")),
                 lambda: review.view_quads(quads, "reviewed"),
                 lambda: review.record_decision(quads, made["crosswalk"], "rejected", reviewer="Fixture Reviewer",
                                                date="2026-10-24", path=tmp_path / "d.csv")):
        with pytest.raises(review.LedgerError, match="convert_legacy_statements"):
            call()
    assert not (tmp_path / "d.csv").exists()


def test_a_converted_candidate_is_decided_by_content_and_keeps_its_pairing(tmp_path):
    quads, made, _ = candidates()
    out = review.convert_legacy_statements(quads).quads
    ledger = tmp_path / "decisions.csv"
    row = review.record_decision(out, made["crosswalk"], "humanAccepted", reviewer="Fixture Reviewer",
                                 date="2026-10-24", path=ledger)
    assert row.mapping_set == f"{C.BASE}assertion/{nuseds.SLUG}/"
    review_graph = iri.corpus_graph("review", "fixture")
    views = review.materialise_views(out, review.load_decisions(ledger), review_graph=review_graph)
    triple = statement(views.full, made["crosswalk"])
    assert ox.Quad(triple.subject, triple.predicate, triple.object, N(nuseds.GRAPHS["crosswalk"])) in views.reviewed
    for other in ("membership", "label"):
        t = statement(views.full, made[other])
        assert not any((q.subject, q.predicate, q.object) == (t.subject, t.predicate, t.object) for q in views.reviewed)
    assert any(q.subject == N(made["crosswalk"]) and q.predicate == N("rdfs:comment") and "FIXTURE-01" in q.object.value
               for q in views.reviewed)
    reviewer = N(iri.person_agent("Fixture Reviewer"))
    assert ox.Quad(N(made["crosswalk"]), N("sssom:reviewer_id"), reviewer, N(review_graph)) in views.full
    activity = N(iri.activity("review", review.decision_id(row)))
    assert {q.object for q in views.full if q.subject == activity and q.predicate == N("rdf:type")} == \
        {N("prov:Activity"), N("semapv:MappingReview")}                 # SEMAPV's human review of a mapping
    assert ox.Quad(N(made["crosswalk"]), N("sssom:mapping_justification"), N(nuseds.SEMAPV_AGENT),
                   N(nuseds.GRAPHS["crosswalk"])) in views.full          # how the mapping was made is kept


def test_a_legacy_profile_namespace_is_mapped_explicitly_never_silently():
    quads, made, _ = candidates()
    with config.override(base="https://w3id.org/smn-data-graph/"):
        with pytest.raises(review.LedgerError, match="profile namespace"):
            review.convert_legacy_statements(quads)
        converted = review.convert_legacy_statements(quads, legacy_profile=nuseds.PROFILE)
        terms = provenance.terms()
        assert terms.review_status.startswith("https://w3id.org/smn-data-graph/")
        rows = review.review_queue(converted.quads)
        assert {row.target for row in rows} == set(made.values())
        assert not any(q.predicate.value.startswith(nuseds.PROFILE) for q in converted.quads
                       if q.subject.value in made.values())


def test_under_the_binding_base_unconverted_candidates_are_refused_everywhere_not_hidden(tmp_path):
    """The legacy graph keeps its original profile IRIs when the base moves (reviewer probe P3).

    Its marks are then in another profile namespace. Every reader of review
    marks refuses them instead of seeing no targets at all, so nothing builds a
    reviewed graph, a queue or counts that silently leave the candidates out.
    """
    quads, made, _ = candidates()
    assert nuseds.PROFILE.startswith("https://w3id.org/salmon-demo-corpus/")
    ledger = tmp_path / "d.csv"
    with config.override(base="https://w3id.org/smn-data-graph/"):
        assert not provenance.terms().review_status.startswith(nuseds.PROFILE)
        calls = {
            "reviewed view": lambda: review.view_quads(quads, "reviewed"),
            "view store": lambda: review.view_store(quads, "reviewed"),
            "apply": lambda: review.apply_ledger(quads, [], review_graph=iri.corpus_graph("review", "x")),
            "materialise": lambda: review.materialise_views(quads, [], review_graph=iri.corpus_graph("review", "x")),
            "queue": lambda: review.review_queue(quads),
            "counts": lambda: review.status_counts(quads),
            "keys": lambda: review.review_keys(quads),
            "node content": lambda: review.node_content(quads, made["crosswalk"]),
            "record": lambda: review.record_decision(quads, made["crosswalk"], "rejected", reviewer="Fixture Reviewer",
                                                     date="2026-10-24", path=ledger),
        }
        for name, call in calls.items():
            with pytest.raises(review.LedgerError, match="another profile namespace.*legacy_profile"):
                call()
        assert not ledger.exists()
        assert set(review.view_quads(quads, "full")) == set(quads)            # the store as given
        converted = review.convert_legacy_statements(quads, legacy_profile=nuseds.PROFILE).quads
        assert {row.target for row in review.review_queue(converted)} == set(made.values())
        assert review.status_counts(converted) == {"awaitingReview": 3}
        decided = review.apply_ledger(converted, [], review_graph=iri.corpus_graph("review", "x"))
        reviewed = review.view_quads(decided.quads, "reviewed")
        for target in made.values():
            t = statement(converted, target)
            assert not any((q.subject, q.predicate, q.object) == (t.subject, t.predicate, t.object) for q in reviewed)


def test_conversion_keeps_the_pairing_context_with_its_language_tag():
    quads, made, _ = candidates()
    out = review.convert_legacy_statements(quads).quads
    node = N(made["crosswalk"])
    comment = next(q.object for q in out if q.subject == node and q.predicate == N("rdfs:comment"))
    values = [q.object for q in out if q.predicate == N("prov:value")
              and any(e.subject == node and e.object == q.subject for e in out)]
    assert comment.language == "en" and values == [comment]                  # same literal, tag kept


@pytest.mark.parametrize("fault", ["two-objects", "mixed-encoding", "blank-subject", "asserted", "no-evidence"])
def test_ambiguous_or_unsafe_legacy_statements_fail_closed(fault):
    quads, made, _ = candidates()
    node, graph = N(made["membership"]), N(nuseds.GRAPHS["identity"])
    spo = {q.predicate.value: q.object for q in quads if q.subject == node and q.predicate.value in LEGACY_PARTS}
    if fault == "two-objects":
        quads.append(ox.Quad(node, N("rdf:object"), N("https://example.test/other-cu"), graph))
    elif fault == "mixed-encoding":
        quads.append(ox.Quad(node, N(RDF_REIFIES), ox.Triple(spo[RDF + "subject"], spo[RDF + "predicate"],
                                                               spo[RDF + "object"]), graph))
    elif fault == "blank-subject":
        quads = [ox.Quad(q.subject, q.predicate, ox.BlankNode("anonymous"), q.graph_name)
                 if q.subject == node and q.predicate == N("rdf:subject") else q for q in quads]
    elif fault == "asserted":
        quads.append(ox.Quad(spo[RDF + "subject"], spo[RDF + "predicate"], spo[RDF + "object"], graph))
    else:
        quads = [q for q in quads if not (q.subject == node and q.predicate.value in
                                          (config.STATIC_NS["dcterms"] + "source", config.STATIC_NS["rdfs"] + "comment"))]
    with pytest.raises(review.LedgerError):
        review.convert_legacy_statements(quads)


@pytest.mark.parametrize("namespace", [config.SMN_DATA_SUBTREE, config.SMN_PROFILE_CORPUS_SUBTREE,
                                       config.PSC_CONCEPT_NS, config.GCDFO_NS])
def test_a_legacy_statement_named_under_a_vocabulary_namespace_is_not_converted(namespace):
    """Converting writes triples about the statement node, so its IRI may not be smn, gcdfo or PSC."""
    quads, made, _ = candidates()
    node, moved = N(made["crosswalk"]), N(namespace + "assertion-fixture")
    renamed = [ox.Quad(moved if q.subject == node else q.subject, q.predicate, q.object, q.graph_name)
               for q in quads]
    with pytest.raises(review.LedgerError, match="smn, gcdfo or PSC"):
        review.convert_legacy_statements(renamed)


def test_a_urn_style_legacy_profile_is_refused_until_converted(tmp_path):
    """``legacy_profile`` may end in ':'; marks in such a namespace are not invisible (review of 6c0e583, N4)."""
    quads, made, _ = candidates()
    old = "urn:fixture:legacy-profile:"

    def moved(term):
        if isinstance(term, ox.NamedNode) and term.value.startswith(nuseds.PROFILE):
            return ox.NamedNode(old + term.value[len(nuseds.PROFILE):])
        return term
    urn = [ox.Quad(q.subject, moved(q.predicate), moved(q.object), q.graph_name) for q in quads]
    assert any(q.predicate.value == old + "reviewStatus" for q in urn)
    for call in (lambda: review.review_queue(urn), lambda: review.status_counts(urn),
                 lambda: review.view_quads(urn, "reviewed"),
                 lambda: review.apply_ledger(urn, [], review_graph=iri.corpus_graph("review", "x"))):
        with pytest.raises(review.LedgerError, match="another profile namespace.*legacy_profile"):
            call()
    with pytest.raises(review.LedgerError, match="unsupported review profile namespace"):
        review.convert_legacy_statements(urn)
    converted = review.convert_legacy_statements(urn, legacy_profile=old).quads
    assert review.status_counts(converted) == {"awaitingReview": 3}
    assert {row.target for row in review.review_queue(converted)} == set(made.values())
