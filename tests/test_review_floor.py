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


# ==========================================================================
# Node targets: a critical link in a node's own content (review of 6c0e583, B1)
# ==========================================================================
#
# A node target (marked whole by provenance.mark_derived) asserts its own
# content. When that content holds a floor predicate, the node is critical in
# effect: it is queued, stripped from the reviewed view, and no decided store
# keeps the link asserted unless a person accepted the node. A producer keeps
# such a link statement-only by reifying it with mark_statement instead.

CRITICAL_NODE_CONTENT = [("skos:broader", "https://example.test/id/smu/x"),               # membership
                         ("skos:exactMatch", "https://example.test/id/cu/x"),             # identity
                         ("iop:hasConstraint", "https://example.test/constraint/female")]  # decomposition


def proposed_node(content, *, confidence, criticality, name="proposed"):
    b = GraphBuilder()
    node = iri.profile_concept("fixture-scheme", name)
    b.type(node, "skos:Concept", GRAPH)
    for p, o in content:
        b.add(node, p, o, GRAPH)
    status = provenance.mark_derived(b, node, agent=iri.model_agent("fixture-model"),
                                     activity=iri.activity("agent-run", "fixture-run"), evidence="fixture",
                                     confidence=confidence, criticality=criticality, graph=GRAPH)
    return b, node, status


def link_of(node, p, o):
    return (N(node), N(p), N(o) if isinstance(o, str) else o)


def node_status(quads, node):
    return review._ReviewIndex(quads).statuses()[N(node)]


def test_a_pending_node_never_keeps_a_critical_link_asserted_in_a_decided_store(tmp_path):
    b, node, status = proposed_node(CRITICAL_NODE_CONTENT, confidence="medium", criticality="critical")
    assert status == "awaitingReview"
    links = [link_of(node, p, o) for p, o in CRITICAL_NODE_CONTENT]
    assert [(r.target, r.criticality, r.statement) for r in review.review_queue(b)] == [(node, "critical", "")]
    assert not any(live(review.view_quads(b, "reviewed"), t) for t in links)     # stripped to its record
    rejected, accepted = tmp_path / "rejected.csv", tmp_path / "accepted.csv"
    review.record_decision(b, node, "rejected", reviewer=REVIEWER, date=DAY, path=rejected)
    review.record_decision(b, node, "humanAccepted", reviewer=REVIEWER, date=DAY, path=accepted)
    for decisions, status in (([], "awaitingReview"), (review.load_decisions(rejected), "rejected")):
        with pytest.raises(review.LedgerError, match=f"statement-only rule: node target .* is {status} "
                                                     r"but its own content asserts <.*> .*mark_statement"):
            review.apply_ledger(b.quads, decisions, review_graph=REVIEW_GRAPH)
        with pytest.raises(review.LedgerError, match="statement-only rule: node target"):
            review.materialise_views(b.quads, decisions, review_graph=REVIEW_GRAPH)
    # A person's acceptance asserts the node's content, in both views; re-applying is a no-op.
    views = review.materialise_views(b.quads, review.load_decisions(accepted), review_graph=REVIEW_GRAPH)
    assert all(live(views.full, t) and live(views.reviewed, t) for t in links)
    assert node_status(views.full, node) == "humanAccepted" and review.review_queue(views.full) == []
    again = review.apply_ledger(views.full, review.load_decisions(accepted), review_graph=REVIEW_GRAPH)
    assert again.quads == views.full


@pytest.mark.parametrize("predicate", FLOOR + ["smn:broodYear"])
def test_an_agent_cannot_lower_a_node_with_a_floor_link_to_non_critical(predicate, tmp_path):
    obj = L("1990", "xsd:gYear") if predicate == "smn:broodYear" else iri.ident("stock", "source-b", "1")
    b, node, status = proposed_node([(predicate, obj)], confidence="high", criticality="non-critical")
    link = link_of(node, predicate, obj)
    assert status == "agentAccepted" and live(b.quads, link)        # the agent's label, recorded as given
    rows = review.review_queue(b.quads)
    assert [(r.target, r.status, r.criticality, r.confidence, r.statement) for r in rows] == \
        [(node, "agentAccepted", "critical", "high", "")]
    review.write_review_queue(rows, tmp_path / "queue.csv")         # a pending row, written as such
    reviewed = review.view_quads(b, "reviewed")
    assert not live(reviewed, link)
    assert any(q.subject == N(node) and q.predicate == N(provenance.terms().review_status) for q in reviewed)
    assert live(review.view_quads(b, "full"), link)
    with pytest.raises(review.LedgerError, match="criticality floor: node target .* is agentAccepted.*never lower"):
        review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH)
    accepted = tmp_path / "accepted.csv"
    review.record_decision(b, node, "humanAccepted", reviewer=REVIEWER, date=DAY, path=accepted)
    views = review.materialise_views(b.quads, review.load_decisions(accepted), review_graph=REVIEW_GRAPH)
    assert live(views.reviewed, link) and review.review_queue(views.full) == []
    assert review.apply_ledger(views.full, review.load_decisions(accepted), review_graph=REVIEW_GRAPH).quads == views.full


def test_the_same_link_is_withheld_whether_it_is_a_statement_or_a_node_s_content():
    node_store, node, _ = proposed_node([("skos:exactMatch", "https://example.test/id/cu/x")],
                                        confidence="high", criticality="non-critical")
    statement_store, target, triple, _ = marked("skos:exactMatch")
    assert not live(review.view_quads(node_store), link_of(node, "skos:exactMatch", "https://example.test/id/cu/x"))
    assert not live(review.view_quads(statement_store), triple)
    for store in (node_store, statement_store):
        with pytest.raises(review.LedgerError, match="criticality floor"):
            review.apply_ledger(store.quads, [], review_graph=REVIEW_GRAPH)


def test_a_canonical_year_an_acceptance_derives_onto_a_pending_node_is_refused(tmp_path):
    """The check reads the decided store: accepting a year basis must not assert a pending node's year."""
    meta, cube = "https://example.test/graph/metadata", "https://example.test/graph/cube"
    b = GraphBuilder()
    obs, year, component = ("https://example.test/obs/1", "https://example.test/column/year",
                            "https://example.test/component/year")
    b.type(year, "csvw:Column", meta)
    b.type(obs, "qb:Observation", cube)
    b.add(obs, year, L("1990", "xsd:gYear"), cube)
    b.add(obs, "prov:wasDerivedFrom", component, cube)
    b.add(component, "prov:wasDerivedFrom", year, meta)
    basis = iri.xwalk("fixture-observation", "year")
    provenance.mark_statement(b, basis, component, "qb:dimension", "smn:broodYear", graph=meta,
                              agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                              evidence="fixture", confidence="high", criticality="critical")
    provenance.mark_derived(b, obs, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence="fixture", confidence="medium", criticality="critical", graph=cube)
    assert review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH).applied == ()   # no floor link yet
    ledger = tmp_path / "decisions.csv"
    review.record_decision(b, basis, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    with pytest.raises(review.LedgerError, match=r"node target https://example.test/obs/1 is awaitingReview.*broodYear"):
        review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=REVIEW_GRAPH)
    review.record_decision(b, obs, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    result = review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=REVIEW_GRAPH)
    assert live(result.quads, link_of(obs, "smn:broodYear", L("1990", "xsd:gYear")))


def test_positive_control_a_node_with_only_non_critical_content_stays_agent_accepted():
    b, node, status = proposed_node([("rdfs:seeAlso", "https://example.test/doc"),
                                     ("skos:definition", L("Fixture definition", lang="en"))],
                                    confidence="high", criticality="non-critical")
    link = link_of(node, "rdfs:seeAlso", "https://example.test/doc")
    assert status == "agentAccepted" and review.review_queue(b) == []
    assert live(review.view_quads(b, "reviewed"), link)
    assert live(review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH).quads, link)


def test_positive_control_a_node_whose_critical_links_are_their_own_statements(tmp_path):
    """The selection-set shape (identity): entries reified with mark_statement, so the node holds no floor link."""
    b, node, status = proposed_node([("rdfs:label", L("Fixture selection", lang="en"))],
                                    confidence="high", criticality="non-critical")
    member = iri.ident("stock", "source-b", "1")
    entry = iri.xwalk("fixture-set", iri.stable_key(node, "prov:hadMember", member))
    provenance.mark_statement(b, entry, node, "prov:hadMember", member, graph=GRAPH, agent=iri.model_agent("m"),
                              activity=iri.activity("agent-run", "r"), evidence="entry", confidence="high",
                              criticality="critical", assert_triple=False)
    link = link_of(node, "prov:hadMember", member)
    assert status == "agentAccepted" and [r.target for r in review.review_queue(b)] == [entry]
    assert set(review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH).quads) == set(b.quads)
    ledger = tmp_path / "decisions.csv"
    review.record_decision(b, entry, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    views = review.materialise_views(b.quads, review.load_decisions(ledger), review_graph=REVIEW_GRAPH)
    assert live(views.full, link) and live(views.reviewed, link)
    assert node_status(views.full, node) == "agentAccepted"            # the accepted entry governs the link
    assert any(q.subject == N(node) and q.predicate == N("rdfs:label") for q in views.reviewed)


# ==========================================================================
# The floor closes over the property axioms a store asserts (review of 6c0e583, N2)
# ==========================================================================

LOCAL = "https://example.test/def/"


@pytest.mark.parametrize("axiom,declared", [
    ("rdfs:subPropertyOf", "gcdfo:hasConservationUnit"),       # the legacy def:conservationUnit shape
    ("owl:equivalentProperty", "skos:exactMatch"),
    ("owl:inverseOf", "smn:populationOf"),
    ("chain", "skos:broader"),                                  # local -> middle -> floor, transitively
])
def test_a_sub_equivalent_or_inverse_of_a_floor_predicate_is_critical(axiom, declared, tmp_path):
    b = GraphBuilder()
    local, identity = LOCAL + "relation", iri.corpus_graph("identity", "fixture")
    if axiom == "chain":
        b.add(local, "rdfs:subPropertyOf", LOCAL + "middle", identity)
        b.add(LOCAL + "middle", "rdfs:subPropertyOf", declared, identity)
    else:
        b.add(local, axiom, declared, identity)
    _, target, triple, status = marked(local, builder=b)
    assert status == "agentAccepted"
    assert [(r.status, r.criticality) for r in review.review_queue(b)] == [("agentAccepted", "critical")]
    assert not live(review.view_quads(b, "reviewed"), triple)
    with pytest.raises(review.LedgerError, match=f"criticality floor.*{local}.*always critical"):
        review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH)
    # The same predicate as a node's own content puts the node under the floor too.
    node_store, node, _ = proposed_node([(local, iri.ident("stock", "source-b", "1"))], confidence="high",
                                        criticality="non-critical")
    node_store.extend([q for q in b.quads if q.predicate.value in review._PROPERTY_AXIOMS])
    assert [r.target for r in review.review_queue(node_store)] == [node]


def test_without_the_axiom_the_local_predicate_is_free_and_a_super_property_is_not_entailed():
    """Positive controls: the closure follows only what a statement entails."""
    free, _, triple, _ = marked(LOCAL + "relation")
    assert review.review_queue(free) == [] and live(review.view_quads(free, "reviewed"), triple)
    b = GraphBuilder()
    b.add("skos:closeMatch", "rdfs:subPropertyOf", LOCAL + "looser", iri.corpus_graph("identity", "fixture"))
    _, _, looser, _ = marked(LOCAL + "looser", builder=b)       # closeMatch entails it, not the reverse
    assert review.review_queue(b) == [] and live(review.view_quads(b, "reviewed"), looser)
    # An axiom that is itself only a pending statement asserts nothing, so it has no effect.
    p = GraphBuilder()
    provenance.mark_statement(p, iri.xwalk("fixture-axiom", "1"), LOCAL + "relation", "rdfs:subPropertyOf",
                              "skos:broader", graph=GRAPH, agent=iri.model_agent("m"),
                              activity=iri.activity("agent-run", "r"), evidence="fixture", confidence="low",
                              criticality="critical")
    _, target, relation, _ = marked(LOCAL + "relation", builder=p)
    assert [r.target for r in review.review_queue(p)] == [iri.xwalk("fixture-axiom", "1")]


@pytest.mark.parametrize("predicate,obj", [
    ("skos:mappingRelation", None),
    ("schema:validFrom", L("2025-11-28", "xsd:date")),
    ("schema:validThrough", L("2026-11-27", "xsd:date")),
])
def test_the_mapping_super_property_and_membership_validity_are_floor_predicates(predicate, obj):
    assert provenance.criticality_floor(N(predicate)) in ("identity-equivalence", "membership")
    b = GraphBuilder()
    s = iri.ident("population", "dfo-nuseds", "77")
    o = obj if obj is not None else iri.ident("cu", "psf", "9001")
    t = iri.xwalk("fixture", iri.stable_key(s, predicate, str(o)))
    status = provenance.mark_statement(b, t, s, predicate, o, graph=GRAPH, agent=iri.model_agent("m"),
                                       activity=iri.activity("agent-run", "r"), evidence="fixture",
                                       confidence="high", criticality="non-critical")
    assert status == "agentAccepted"
    triple = (N(s), N(predicate), N(o) if isinstance(o, str) else o)
    assert [r.criticality for r in review.review_queue(b)] == ["critical"]
    assert not live(review.view_quads(b, "reviewed"), triple)


# ==========================================================================
# A human status needs its decision record in the reviewed view (review of 6c0e583, N3)
# ==========================================================================

def test_a_hand_set_human_status_is_no_proof_for_the_reviewed_view(tmp_path):
    b, target, triple, _ = marked("rdfs:seeAlso", criticality="critical", confidence="medium")
    for token in ("humanAccepted", "rejected"):
        forged = _set_status(b.quads, target, token) + [ox.Quad(*triple, N(GRAPH))]
        with pytest.raises(review.LedgerError, match="without its decision record.*materialise_views"):
            review.view_quads(forged, "reviewed")
        assert set(review.view_quads(forged, "full")) == set(forged)   # the store as given
        with pytest.raises(review.LedgerError, match="ledger does not record"):
            review.apply_ledger(forged, [], review_graph=REVIEW_GRAPH)
    # A store apply_ledger decided carries the record, and its reviewed view keeps the triple.
    ledger = tmp_path / "decisions.csv"
    review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    views = review.materialise_views(b.quads, review.load_decisions(ledger), review_graph=REVIEW_GRAPH)
    assert live(review.view_quads(views.full, "reviewed"), triple)
    # Without the activity that used it, the record is incomplete.
    used = N(config.STATIC_NS["prov"] + "used")
    stripped = [q for q in views.full if not (q.predicate == used and q.object == N(target))]
    with pytest.raises(review.LedgerError, match="without its decision record"):
        review.view_quads(stripped, "reviewed")


def test_an_accepted_axiom_that_puts_an_agent_acceptance_under_the_floor_is_refused(tmp_path):
    """apply_ledger reads floors from the decided store, as the reviewed view of that store does."""
    b = GraphBuilder()
    axiom = iri.xwalk("fixture-axiom", "1")
    provenance.mark_statement(b, axiom, LOCAL + "relation", "rdfs:subPropertyOf", "skos:broader", graph=GRAPH,
                              agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                              evidence="fixture", confidence="low", criticality="critical")
    _, target, triple, status = marked(LOCAL + "relation", builder=b)
    assert status == "agentAccepted" and live(review.apply_ledger(b.quads, [], review_graph=REVIEW_GRAPH).quads,
                                              triple)
    ledger = tmp_path / "decisions.csv"
    review.record_decision(b, axiom, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    with pytest.raises(review.LedgerError, match=f"criticality floor: {target} is agentAccepted.*always critical"):
        review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=REVIEW_GRAPH)
    review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    views = review.materialise_views(b.quads, review.load_decisions(ledger), review_graph=REVIEW_GRAPH)
    assert live(views.reviewed, triple)
