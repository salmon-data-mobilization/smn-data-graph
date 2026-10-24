"""The criticality floor (design review S6a) and the other fail-closed edges of the review module.

An agent may raise criticality, never lower it. A statement whose predicate
always makes it critical (``provenance.CRITICAL_PREDICATES``) is pending in
effect when its agent labelled it non-critical and agent-accepted it: it is in
the queue, the reviewed view leaves its triple out, and applying a ledger
refuses it while its triple is asserted, until a person decides it.

Every fixture is fictional; recorded decisions here are test data, not reviews.
"""

from __future__ import annotations

import socket

import pyoxigraph as ox
import pytest

from salmongraph import config, iri, provenance, review
from salmongraph.graph import GraphBuilder, L, N
from salmongraph.validate import validate

REVIEWER = "Fixture Reviewer"
DAY = "2026-10-24"
GRAPH = iri.corpus_graph("crosswalk", "fixture")
REVIEW_GRAPH = iri.corpus_graph("review", "fixture")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("review floor tests must be offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def marked(predicate, *, criticality="non-critical", confidence="high", builder=None, name="1"):
    """One agent statement ``<a> predicate <b>`` with the given self-declared marks."""
    b = builder or GraphBuilder()
    s, o = iri.ident("stock", "source-a", name), iri.ident("stock", "source-b", name)
    target = iri.xwalk("fixture", iri.stable_key(s, predicate, o))
    status = provenance.mark_statement(b, target, s, predicate, o, graph=GRAPH, agent=iri.model_agent("fixture-model"),
                                       activity=iri.activity("agent-run", "fixture-run"),
                                       evidence=f"Fixture evidence for {predicate}", confidence=confidence,
                                       criticality=criticality)
    return b, target, (N(s), N(predicate), N(o)), status


def live(quads, triple):
    return [q for q in quads if (q.subject, q.predicate, q.object) == triple]


FLOOR = ["skos:closeMatch", "skos:exactMatch", "owl:sameAs", "smn:populationOf", "gcdfo:conservationUnitOf",
         "skos:broader", "prov:hadMember", "iop:hasConstraint", "iop:hasStatisticalModifier", "qb:concept",
         "qudt:unit", "qb:dimension", "sosa:usedProcedure", "dcterms:license"]


# ==========================================================================
# The table itself (provenance)
# ==========================================================================

def test_the_floor_table_names_only_critical_aspects_and_no_corpus_iri():
    assert {"method", "statistical-modifier"} <= provenance.CRITICAL_ASPECTS
    assert provenance.criticality_of("method") == provenance.criticality_of("statistical-modifier") == "critical"
    assert set(provenance.CRITICAL_PREDICATES.values()) <= provenance.CRITICAL_ASPECTS
    base = config.current().base
    assert not any(p.startswith(base) for p in provenance.CRITICAL_PREDICATES)
    assert provenance.criticality_floor(N("skos:closeMatch")) == "identity-equivalence"
    assert provenance.criticality_floor(config.SMN_NS + "populationOf") == "membership"
    assert provenance.criticality_floor(N("iop:hasStatisticalModifier")) == "statistical-modifier"
    assert provenance.criticality_floor(N("sosa:usedProcedure")) == "method"
    for free in ("rdfs:label", "rdfs:seeAlso", "dcterms:description", "csvw:title"):
        assert provenance.criticality_floor(N(free)) is None
    with pytest.raises(TypeError):
        provenance.CRITICAL_PREDICATES["https://example.test/p"] = "label"     # read-only


def test_membership_and_identity_predicates_in_the_floor_are_declared_at_the_pins():
    """Positive control on the table's smn and gcdfo entries (they are matched, never written)."""
    smn = config.SMN_NS
    declared = {smn + p for p in ("populationOf", "hasPopulation", "demeOf", "hasDeme")}
    assert declared <= set(provenance.CRITICAL_PREDICATES)
    gcdfo = {p for p in provenance.CRITICAL_PREDICATES if p.startswith(config.GCDFO_NS)}
    assert gcdfo == {config.GCDFO_NS + "conservationUnitOf", config.GCDFO_NS + "hasConservationUnit"}


# ==========================================================================
# A mislabelled agent acceptance is pending in effect
# ==========================================================================

@pytest.mark.parametrize("predicate", FLOOR)
def test_an_agent_cannot_lower_a_floor_predicate_to_non_critical(predicate, tmp_path):
    b, target, triple, status = marked(predicate)
    assert status == "agentAccepted" and live(b.quads, triple)      # the agent's label, recorded as given
    rows = review.review_queue(b.quads)
    assert [(r.target, r.status, r.criticality, r.confidence) for r in rows] == \
        [(target, "agentAccepted", "critical", "high")]
    review.write_review_queue(rows, tmp_path / "queue.csv")         # a pending row, written as such
    assert not live(review.view_quads(b, "reviewed"), triple)
    assert live(review.view_quads(b, "full"), triple)
    with pytest.raises(review.LedgerError, match="criticality floor.*never lower"):
        review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH)
    accepted, rejected = tmp_path / "accepted.csv", tmp_path / "rejected.csv"
    review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=accepted)
    review.record_decision(b, target, "rejected", reviewer=REVIEWER, date=DAY, path=rejected)
    views = review.materialise_views(b.quads, review.load_decisions(accepted), review_graph=REVIEW_GRAPH)
    assert live(views.reviewed, triple) and review.review_queue(views.full) == []
    again = review.apply_ledger(views.full, review.load_decisions(accepted), review_graph=REVIEW_GRAPH)
    assert again.quads == views.full                                  # re-applying is a no-op
    gone = review.materialise_views(b.quads, review.load_decisions(rejected), review_graph=REVIEW_GRAPH)
    assert not live(gone.full, triple) and not live(gone.reviewed, triple)


def test_a_floor_predicate_kept_unasserted_is_queued_but_applies_cleanly():
    b = GraphBuilder()
    s, o = iri.ident("stock", "source-a", "1"), iri.ident("stock", "source-b", "1")
    target = iri.xwalk("fixture", "unasserted")
    provenance.mark_statement(b, target, s, "skos:closeMatch", o, graph=GRAPH, agent=iri.model_agent("m"),
                              activity=iri.activity("agent-run", "r"), evidence="fixture", confidence="high",
                              criticality="non-critical", assert_triple=False)
    assert [r.criticality for r in review.review_queue(b)] == ["critical"]
    result = review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH)     # nothing leaks, nothing to refuse
    assert set(result.quads) == set(b.quads)


def test_a_floor_predicate_awaiting_review_is_listed_as_critical():
    b, target, _, status = marked("qudt:unit", confidence="low")
    assert status == "awaitingReview"
    assert [(r.status, r.criticality) for r in review.review_queue(b)] == [("awaitingReview", "critical")]


def test_positive_control_a_documentation_link_stays_agent_accepted():
    b, target, triple, status = marked("rdfs:seeAlso")
    assert status == "agentAccepted"
    assert review.review_queue(b) == []
    assert live(review.view_quads(b, "reviewed"), triple)
    assert live(review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH).quads, triple)


def test_the_queue_writer_still_refuses_a_legitimate_agent_acceptance(tmp_path):
    b, target, _, _ = marked("skos:closeMatch")
    row = review.review_queue(b)[0]
    from dataclasses import replace
    with pytest.raises(ValueError, match="non-pending"):
        review.write_review_queue([replace(row, criticality="non-critical")], tmp_path / "q.csv")
    assert not (tmp_path / "q.csv").exists()


# ==========================================================================
# Hand-set statuses that contradict their own marks (reviewer probe P4)
# ==========================================================================

def _set_status(quads, target, token):
    terms = provenance.terms()
    return [ox.Quad(q.subject, q.predicate, N(terms.values[token]), q.graph_name)
            if q.subject == N(target) and q.predicate == N(terms.review_status) else q for q in quads]


def test_a_critical_target_hand_set_to_agent_accepted_is_not_trusted():
    b, target, triple, _ = marked("rdfs:seeAlso", criticality="critical")
    quads = _set_status(b.quads, target, "agentAccepted") + [ox.Quad(*triple, N(GRAPH))]
    assert not live(review.view_quads(quads, "reviewed"), triple)
    with pytest.raises(review.LedgerError, match="criticality floor.*marks are not high confidence"):
        review.apply_ledger(quads, [], review_graph=REVIEW_GRAPH)
    assert [r.criticality for r in review.review_queue(quads)] == ["critical"]
    assert not validate(quads).conforms                               # the gate agrees


def test_a_pending_node_hand_set_to_agent_accepted_is_stripped_to_its_record():
    b = GraphBuilder()
    concept = iri.profile_concept("fixture-scheme", "proposed")
    b.type(concept, "skos:Concept", GRAPH)
    b.add(concept, "skos:definition", L("Fixture definition", lang="en"), GRAPH)
    provenance.mark_derived(b, concept, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence="fixture", confidence="medium", criticality="critical", graph=GRAPH)
    quads = _set_status(b.quads, concept, "agentAccepted")
    reviewed = review.view_quads(quads, "reviewed")
    assert not any(q.subject == N(concept) and q.predicate == N("skos:definition") for q in reviewed)
    assert any(q.subject == N(concept) and q.predicate == N(provenance.terms().review_status) for q in reviewed)


def test_an_agent_acceptance_without_marks_is_no_proof():
    b, target, _, _ = marked("rdfs:seeAlso")
    terms = provenance.terms()
    quads = [q for q in b.quads if not (q.subject == N(target) and q.predicate == N(terms.confidence))]
    with pytest.raises(ValueError, match="missing or conflicting"):
        review.view_quads(quads, "reviewed")
    with pytest.raises(ValueError, match="missing or conflicting"):
        review.review_queue(quads)


# ==========================================================================
# The reviewed view leaves no orphaned content of a stripped node (probe P5)
# ==========================================================================

def test_stripping_a_pending_node_removes_the_blank_structure_only_it_reached():
    b = GraphBuilder()
    concept = iri.profile_concept("fixture-scheme", "proposed")
    measure, shared = GraphBuilder.bnode("fixture", "measure"), GraphBuilder.bnode("fixture", "shared")
    nested = GraphBuilder.bnode("fixture", "nested")
    b.type(concept, "skos:Concept", GRAPH)
    b.add(concept, "dqv:hasQualityMeasurement", measure, GRAPH)
    b.add(measure, "dqv:value", L("5", "xsd:integer"), GRAPH)
    b.add(measure, "prov:wasDerivedFrom", nested, GRAPH)
    b.add(nested, "prov:value", L("nested fixture content"), GRAPH)
    b.add(concept, "rdfs:seeAlso", shared, GRAPH)
    other = iri.ident("stock", "source-a", "kept")
    b.add(other, "rdfs:seeAlso", shared, GRAPH)                          # still referenced: stays
    b.add(shared, "rdfs:label", L("Shared fixture node"), GRAPH)
    provenance.mark_derived(b, concept, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence="fixture", confidence="medium", criticality="critical", graph=GRAPH)
    reviewed = review.view_quads(b, "reviewed")
    subjects = {q.subject for q in reviewed}
    assert measure not in subjects and nested not in subjects
    assert shared in subjects and ox.Quad(N(other), N("rdfs:seeAlso"), shared, N(GRAPH)) in reviewed
    evidence = {q.object for q in reviewed if q.subject == N(concept) and q.predicate == N("prov:wasDerivedFrom")}
    assert evidence and all(e in subjects for e in evidence if isinstance(e, ox.BlankNode))   # D6 record intact


# ==========================================================================
# Supersession compares instants (probe P9)
# ==========================================================================

def test_supersession_compares_instants_when_both_dates_have_zones(tmp_path):
    b, target, _, _ = marked("skos:closeMatch", criticality="critical")
    ledger = tmp_path / "decisions.csv"
    first = review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER,
                                   date="2026-10-25T01:00:00+00:00", path=ledger)
    # 2026-10-24T23:00-08:00 is 2026-10-25T07:00Z: later, although its calendar text reads earlier.
    later = review.record_decision(b, target, "rejected", reviewer=REVIEWER, date="2026-10-24T23:00:00-08:00",
                                   supersedes=review.decision_id(first), path=ledger)
    with pytest.raises(review.LedgerError, match="dated before"):
        review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date="2026-10-25T06:59:59Z",
                               supersedes=review.decision_id(later), path=ledger)
    with pytest.raises(review.LedgerError, match="dated before"):
        review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date="2026-10-23",
                               supersedes=review.decision_id(later), path=ledger)   # date-only: as written
    assert [d.decision for d in review.effective_decisions(review.load_decisions(ledger)).values()] == ["rejected"]
