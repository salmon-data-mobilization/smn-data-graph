"""Human review decisions: content keys, the append-only ledger, application and views.

Every fixture is fictional. A recorded decision in these tests is test data,
not a review of anything; the ledgers live only in temporary directories.
"""

from __future__ import annotations

import itertools
import socket
from dataclasses import replace

import pyoxigraph as ox
import pytest

from salmongraph import config, iri, provenance, review
from salmongraph.graph import GraphBuilder, L, N, RDF_REIFIES
from salmongraph.io import det
from salmongraph.validate import validate
from salmongraph.vocab import UndeclaredIRIError

RDF = config.STATIC_NS["rdf"]
REVIEWER = "Fixture Reviewer"
DAY = "2026-10-24"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("review decision tests must be offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "reviews" / "decisions.csv"


def graphs():
    return iri.corpus_graph("crosswalk", "fixture"), iri.corpus_graph("review", "fixture")


def build(pairs, *, order=None, mapping_set="fixture", numbered=False, criticality="critical",
          confidence="high", builder=None, predicate="skos:closeMatch"):
    """A builder with one pending (or agent-accepted) mapping per (subject, object) pair.

    ``numbered`` mints reifier IRIs from a sequence number in ``order``, as a
    careless rebuild would; otherwise from ``stable_key`` of the content.
    """
    b = builder or GraphBuilder()
    graph, _ = graphs()
    prov_graph = iri.named_graph("fixture", "v1", "provenance")
    agent = provenance.ai_agent(b, "fixture-model", graph=prov_graph)
    activity = provenance.activity_node(b, iri.activity("agent-run", "fixture-run"), graph=prov_graph,
                                        label="Fixture run", date=DAY, associated_with=[agent])
    targets = {}
    for n, index in enumerate(order or range(len(pairs)), start=1):
        s, o = (iri.ident("stock", "source-a", pairs[index][0]), iri.ident("stock", "source-b", pairs[index][1]))
        key = n if numbered else iri.stable_key(s, predicate, o)
        target = iri.xwalk(mapping_set, key)
        provenance.mark_statement(b, target, s, predicate, o, graph=graph, agent=agent,
                                  activity=activity, evidence=f"Fixture pairing {pairs[index]}",
                                  confidence=confidence, criticality=criticality)
        targets[pairs[index]] = target
    return b, targets


def triple_of(pair, predicate="skos:closeMatch"):
    return (N(iri.ident("stock", "source-a", pair[0])), N(predicate), N(iri.ident("stock", "source-b", pair[1])))


def live(quads, triple):
    return [q for q in quads if (q.subject, q.predicate, q.object) == triple]


def statuses(quads):
    return {t.value: s for t, s in review._ReviewIndex(quads).statuses().items()}


def assert_statement_only(quads):
    """No awaitingReview, rejected or amended-away triple (nor a floor-critical agentAccepted one) is asserted."""
    index = review._ReviewIndex(quads)
    asserted = {(q.subject, q.predicate, q.object) for q in quads}
    for target, status in index.statuses().items():
        statement = index.statement(target)
        floor = statement is not None and provenance.criticality_floor(statement.predicate) is not None
        if statement is not None and (status not in ("agentAccepted", "humanAccepted")
                                      or (status == "agentAccepted" and floor)):
            assert (statement.subject, statement.predicate, statement.object) not in asserted, (target, status)


# ==========================================================================
# Content keys (E6)
# ==========================================================================

def test_assertion_key_is_pinned_content_hash_not_the_reifier_iri():
    s, o = "https://example.test/id/a", "https://example.test/id/b"
    key = review.assertion_key(s, "skos:closeMatch", o, "https://example.test/xwalk/set/")
    payload = "\n".join([review.KEY_SCHEME, "statement", f"<{s}>",
                         "<http://www.w3.org/2004/02/skos/core#closeMatch>", f"<{o}>",
                         "https://example.test/xwalk/set/"])
    assert key == det.sha256_bytes(payload.encode())
    assert key == review.assertion_key(N(s), N("skos:closeMatch"), f"<{o}>", "https://example.test/xwalk/set/")
    variants = {review.assertion_key(s, "skos:closeMatch", o, "https://example.test/xwalk/other/"),
                review.assertion_key(s, "skos:broadMatch", o, "https://example.test/xwalk/set/"),
                review.assertion_key(o, "skos:closeMatch", s, "https://example.test/xwalk/set/"),
                review.assertion_key(s, "rdfs:label", '"b"@en', "https://example.test/xwalk/set/"),
                review.assertion_key(s, "rdfs:label", '"b"', "https://example.test/xwalk/set/"),
                review.node_key(s, det.sha256_bytes(b""))}
    assert key not in variants and len(variants) == 6


def test_node_key_is_pinned_over_the_iri_and_the_content_digest():
    s, content = "https://example.test/id/a", det.sha256_bytes(b"<https://example.test/id/a> <p> <o> .")
    payload = "\n".join([review.KEY_SCHEME, "node", s, content])
    assert review.node_key(s, content) == det.sha256_bytes(payload.encode())
    assert review.node_key(s, content) != review.node_key(s, det.sha256_bytes(b""))
    for bad in ("", "abc", content.upper(), content + "0"):
        with pytest.raises(review.LedgerError, match="digest"):
            review.node_key(s, bad)


def test_mapping_set_is_the_minting_namespace_and_survives_renumbering():
    assert review.mapping_set_of(iri.xwalk("sasap-psc-fraser", 7)) == iri.xwalk("sasap-psc-fraser", 7)[:-1]
    assert review.mapping_set_of(iri.membership("dfo-smu-cu", "2025-11-28", "CK-01")).endswith(
        "membership/dfo-smu-cu/2025-11-28/")
    assert review.mapping_set_of("urn:fixture:set:9") == "urn:fixture:set:"
    for bad in ("https://example.test", "not an iri"):
        with pytest.raises(review.LedgerError):
            review.mapping_set_of(bad)
    one, _ = build([("1", "1"), ("2", "2")], numbered=True, order=[0, 1])
    two, _ = build([("1", "1"), ("2", "2")], numbered=True, order=[1, 0])
    assert sorted(review.review_keys(one).values()) == sorted(review.review_keys(two).values())
    assert review.review_keys(one) != review.review_keys(two)   # same IRIs, swapped content


def test_blank_node_statements_have_no_key_and_cannot_be_decided(ledger):
    b, graph = GraphBuilder(), graphs()[0]
    target = iri.xwalk("fixture", "blank")
    b.reify(target, b.bnode("anonymous"), "skos:closeMatch", "https://example.test/id/b", graph)
    provenance.mark_derived(b, target, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence="fixture", confidence="high", criticality="critical", graph=graph)
    assert review.review_keys(b) == {target: None}
    with pytest.raises(review.LedgerError, match="stable key"):
        review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    with pytest.raises(review.LedgerError):
        review.assertion_key(b.bnode("x"), "skos:closeMatch", "https://example.test/id/b", "https://example.test/x/")
    assert not ledger.exists()


# ==========================================================================
# The append-only ledger
# ==========================================================================

def test_recorded_rows_are_canonical_append_only_bytes(ledger):
    b, targets = build([("1", "1"), ("2", "2")])
    first = review.record_decision(b, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY,
                                   reviewer_orcid="0000-0002-1825-0097", review_minutes=2.5, path=ledger)
    after_one = ledger.read_bytes()
    second = review.record_decision(b, targets[("2", "2")], "rejected", reviewer=REVIEWER,
                                    date="2026-10-24T10:30:00Z", note='Totals differ, "badly",\nsee notes', path=ledger)
    data = ledger.read_bytes()
    assert data.startswith(after_one)
    assert data == det.csv_bytes(review.DECISION_COLUMNS, [review._row_values(first), review._row_values(second)])
    rows = review.load_decisions(ledger)
    assert rows == [first, second]
    assert first.key == review.review_keys(b)[targets[("1", "1")]]
    assert first.subject == f"<{iri.ident('stock', 'source-a', '1')}>" and first.mapping_set.endswith("/xwalk/fixture/")
    assert review.decision_id(first) == review.decision_id(rows[0]) and len(review.decision_id(first)) == 16
    assert review.ledger_state(ledger)["status"] == "recorded_not_applied"


def valid_ledger(ledger):
    b, targets = build([("1", "1")])
    review.record_decision(b, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    return ledger.read_text()


@pytest.mark.parametrize("edit", [
    lambda t: t.replace("humanAccepted", "approved"),
    lambda t: t.replace(DAY, "2026-13-01"),
    lambda t: t.replace(",,2026", ",1234,2026"),                     # not an ORCID
    lambda t: t.replace("source-b/1>", "source-b/2>"),               # content no longer matches its key
    lambda t: t.replace("\n", "\r\n"),
    lambda t: "﻿" + t,
    lambda t: t.replace("<http://www.w3.org/2004/02/skos/core#closeMatch>", "skos:closeMatch"),
    lambda t: t.replace(",humanAccepted,", ",humanAmended,"),         # amendment without an amended object
    lambda t: t.replace(f",{DAY},,", f",{DAY},<https://example.test/other>,"),  # amended object on an acceptance
    lambda t: t.replace("key,target,", "key,target_iri,"),
    lambda t: "target,decision,reviewer,reviewer_orcid,date,amended_object,note\n",
    lambda t: t + t.splitlines()[1] + "\n",                          # the same row twice
    lambda t: t.rstrip("\n"),
])
def test_invalid_or_hand_edited_ledgers_fail_closed(ledger, edit):
    ledger.write_text(edit(valid_ledger(ledger)), encoding="utf-8")
    with pytest.raises(review.LedgerError):
        review.load_decisions(ledger)
    with pytest.raises(review.LedgerError):
        review.ledger_state(ledger)


def test_a_change_of_mind_must_supersede_the_row_it_replaces(ledger):
    b, targets = build([("1", "1")])
    target = targets[("1", "1")]
    first = review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    with pytest.raises(review.LedgerError, match="supersedes"):
        review.record_decision(b, target, "rejected", reviewer="Second Reviewer", date=DAY, path=ledger)
    with pytest.raises(review.LedgerError, match="before"):
        review.record_decision(b, target, "rejected", reviewer=REVIEWER, date="2026-10-23",
                               supersedes=review.decision_id(first), path=ledger)
    with pytest.raises(review.LedgerError):
        review.record_decision(b, target, "rejected", reviewer=REVIEWER, date=DAY, supersedes="0" * 16, path=ledger)
    second = review.record_decision(b, target, "rejected", reviewer=REVIEWER, date="2026-10-25",
                                    supersedes=review.decision_id(first), path=ledger)
    rows = review.load_decisions(ledger)
    assert rows == [first, second]
    assert review.effective_decisions(rows) == {first.key: second}
    assert len(ledger.read_text().splitlines()) == 3                 # nothing was rewritten


def test_snapshot_is_byte_identical_and_detects_any_rewrite(ledger, tmp_path):
    b, targets = build([("1", "1"), ("2", "2")])
    empty = review.snapshot_decisions(tmp_path / "release-0" / "decisions.csv", ledger)
    assert (empty["present"], empty["rows"]) == (False, 0)
    review.record_decision(b, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    record = review.snapshot_decisions(tmp_path / "release-1" / "decisions.csv", ledger)
    snapshot = tmp_path / "release-1" / "decisions.csv"
    assert snapshot.read_bytes() == ledger.read_bytes()
    assert record["sha256"] == det.sha256_file(ledger) and (record["rows"], record["effective"]) == (1, 1)
    assert review.verify_decisions_snapshot(tmp_path / "release-0" / "decisions.csv", ledger) == []
    review.record_decision(b, targets[("2", "2")], "rejected", reviewer=REVIEWER, date=DAY, path=ledger)
    assert review.verify_decisions_snapshot(snapshot, ledger) == []
    original = ledger.read_text()
    ledger.write_text(original.replace("humanAccepted", "rejected", 1))
    assert review.verify_decisions_snapshot(snapshot, ledger)
    lines = original.splitlines(keepends=True)
    ledger.write_text(lines[0] + lines[2])                             # first decision deleted
    assert any("append-only" in p for p in review.verify_decisions_snapshot(snapshot, ledger))


# ==========================================================================
# Applying decisions: the statement-only rule
# ==========================================================================

def decide(ledger, b, targets, plan):
    for pair, (decision, extra) in plan.items():
        review.record_decision(b, targets[pair], decision, reviewer=REVIEWER, date=DAY, path=ledger, **extra)
    return review.load_decisions(ledger)


def test_accepted_rejected_and_amended_assertions_materialise_as_specified(ledger):
    pairs = [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4")]
    b, targets = build(pairs)
    graph, review_graph = graphs()
    before = list(b.quads)
    decisions = decide(ledger, b, targets, {
        ("1", "1"): ("humanAccepted", {"note": "Totals agree."}),
        ("2", "2"): ("rejected", {}),
        ("3", "3"): ("humanAmended", {"amended_object": f"<{iri.ident('stock', 'source-b', '3-aggregate')}>"}),
    })
    result = review.apply_ledger(before, decisions, review_graph=review_graph)
    quads = list(result.quads)
    assert list(b.quads) == before                                    # input untouched
    found = statuses(quads)
    assert found == {targets[("1", "1")]: "humanAccepted", targets[("2", "2")]: "rejected",
                     targets[("3", "3")]: "humanAmended", targets[("4", "4")]: "awaitingReview"}
    assert live(quads, triple_of(("1", "1"))) == [ox.Quad(*triple_of(("1", "1")), N(graph))]
    for pair in (("2", "2"), ("3", "3"), ("4", "4")):
        assert live(quads, triple_of(pair)) == []
    amended = (triple_of(("3", "3"))[0], N("skos:closeMatch"), N(iri.ident("stock", "source-b", "3-aggregate")))
    assert live(quads, amended) == [ox.Quad(*amended, N(graph))]
    revision = [q.subject for q in quads if q.predicate == N(RDF_REIFIES) and q.object == ox.Triple(*amended)]
    assert len(revision) == 1 and revision[0].value.startswith(iri.xwalk("review-amendment", "x")[:-1])
    assert ox.Quad(revision[0], N("prov:wasRevisionOf"), N(targets[("3", "3")]), N(graph)) in quads
    accepted = N(targets[("1", "1")])
    person = N(iri.person_agent(REVIEWER))
    assert ox.Quad(accepted, N("pav:curatedBy"), person, N(review_graph)) in quads
    assert ox.Quad(accepted, N("dcterms:date"), L(DAY, "xsd:date"), N(review_graph)) in quads
    assert ox.Quad(accepted, N("skos:editorialNote"), L("Totals agree."), N(review_graph)) in quads
    assert ox.Quad(person, N("rdf:type"), N("prov:Person"), N(review_graph)) in quads
    activity = N(iri.activity("review", review.decision_id(decisions[0])))
    assert {q.object for q in quads if q.subject == activity and q.predicate == N("rdf:type")} == \
        {N("prov:Activity")}                     # not an SSSOM mapping, so not a semapv:MappingReview
    for target in targets.values():                                   # criticality/confidence never change
        assert {q.object for q in quads if q.subject == N(target) and q.predicate == N(provenance.terms().criticality)} \
            == {N(provenance.terms().values["critical"])}
    assert result.missing == () and result.retargeted == ()
    report = validate(quads)
    assert report.conforms, report.text
    assert_statement_only(quads)
    queue = review.review_queue(quads)
    assert [item.target for item in queue] == [targets[("4", "4")]] and queue[0].suggested_decision == ""
    assert review.status_counts(quads) == {"awaitingReview": 1, "humanAccepted": 1, "humanAmended": 1, "rejected": 1}


DECISION_CHOICES = [None, ("humanAccepted", {}), ("rejected", {}),
                    ("humanAmended", {"amended_object": "<https://example.test/id/amended>"})]


@pytest.mark.parametrize("plan", list(itertools.product(range(len(DECISION_CHOICES)), repeat=3)))
def test_no_pending_rejected_or_amended_assertion_is_a_triple_in_any_reviewed_output(tmp_path, plan):
    pairs = [("1", "1"), ("2", "2"), ("3", "3")]
    b, targets = build(pairs)
    ledger = tmp_path / "decisions.csv"
    chosen = {pair: DECISION_CHOICES[i] for pair, i in zip(pairs, plan) if DECISION_CHOICES[i]}
    decisions = decide(ledger, b, targets, chosen)
    _, review_graph = graphs()
    views = review.materialise_views(b.quads, decisions, review_graph=review_graph)
    builder = GraphBuilder()
    builder.extend(b.quads)
    assert review.apply_decisions(builder, decisions, graph=review_graph) == []
    assert set(builder.quads) == set(views.full)
    for quads in (views.full, views.reviewed, builder.quads, review.view_quads(builder, "reviewed")):
        assert_statement_only(list(quads))
        for pair in pairs:
            accepted = chosen.get(pair, (None,))[0] == "humanAccepted"
            assert bool(live(quads, triple_of(pair))) is accepted
    assert validate(list(views.full)).conforms


def test_reapplying_the_ledger_is_idempotent_and_order_independent(ledger):
    b, targets = build([("1", "1"), ("2", "2"), ("3", "3")])
    decisions = decide(ledger, b, targets, {("1", "1"): ("humanAccepted", {}), ("2", "2"): ("rejected", {}),
                                            ("3", "3"): ("humanAmended", {"amended_object": "<https://example.test/x>"})})
    _, review_graph = graphs()
    once = review.apply_ledger(b.quads, decisions, review_graph=review_graph)
    twice = review.apply_ledger(once.quads, decisions, review_graph=review_graph)
    reversed_input = review.apply_ledger(list(reversed(b.quads)), list(decisions), review_graph=review_graph)
    assert det.nquads_bytes(once.quads) == det.nquads_bytes(twice.quads) == det.nquads_bytes(reversed_input.quads)
    store = ox.Store()
    store.extend(once.quads)
    assert det.nquads_bytes(review.view_store(store, "full")) == det.nquads_bytes(once.quads)
    builder = GraphBuilder()
    builder.extend(b.quads)
    review.apply_decisions(builder, decisions, graph=review_graph)
    first = builder.nquads()
    review.apply_decisions(builder, decisions, graph=review_graph)
    assert builder.nquads() == first == det.nquads_bytes(once.quads)


def test_decision_follows_its_content_after_a_rebuild_renumbers_reifiers(ledger):
    pairs = [("1", "1"), ("2", "2")]
    first, targets = build(pairs, numbered=True, order=[0, 1])
    review.record_decision(first, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    decisions = review.load_decisions(ledger)
    # The rebuild gives xwalk/fixture/1 to the other pair: a decision keyed on
    # the IRI would now accept a pair nobody reviewed.
    second, rebuilt = build(pairs, numbered=True, order=[1, 0])
    assert rebuilt[("2", "2")] == targets[("1", "1")]
    _, review_graph = graphs()
    result = review.apply_ledger(second.quads, decisions, review_graph=review_graph)
    quads = list(result.quads)
    assert live(quads, triple_of(("1", "1"))) and not live(quads, triple_of(("2", "2")))
    assert statuses(quads) == {rebuilt[("1", "1")]: "humanAccepted", rebuilt[("2", "2")]: "awaitingReview"}
    assert result.retargeted == ((decisions[0].key, targets[("1", "1")], (rebuilt[("1", "1")],)),)
    # A rebuild where the reviewed pair is gone reports the decision as missing.
    third, _ = build([("2", "2")], numbered=True)
    gone = review.apply_ledger(third.quads, decisions, review_graph=review_graph)
    assert gone.missing_targets() == [targets[("1", "1")]] and gone.applied == ()
    assert_statement_only(list(gone.quads))
    # The same pair proposed in a different mapping set is a different record.
    other, _ = build(pairs, mapping_set="other-set")
    assert review.apply_ledger(other.quads, decisions, review_graph=review_graph).missing == tuple(decisions)


def test_store_decided_with_another_ledger_or_foreign_status_is_refused(ledger, tmp_path):
    b, targets = build([("1", "1")])
    target = targets[("1", "1")]
    first = review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    _, review_graph = graphs()
    decided = review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=review_graph)
    stale = list(decided.quads) + [ox.Quad(N(target), N("skos:editorialNote"), L("an older note"), N(review_graph))]
    with pytest.raises(review.LedgerError, match="different ledger"):
        review.apply_ledger(stale, review.load_decisions(ledger), review_graph=review_graph)
    review.record_decision(b, target, "rejected", reviewer=REVIEWER, date="2026-10-25",
                           supersedes=review.decision_id(first), path=ledger)
    newer = review.load_decisions(ledger)
    with pytest.raises(review.LedgerError, match="different ledger"):
        review.apply_ledger(decided.quads, newer, review_graph=review_graph)
    with pytest.raises(review.LedgerError, match="does not record"):
        review.apply_ledger(decided.quads, [], review_graph=review_graph)
    fresh = review.apply_ledger(b.quads, newer, review_graph=review_graph)
    assert statuses(fresh.quads) == {target: "rejected"} and not live(fresh.quads, triple_of(("1", "1")))
    curated = list(b.quads) + [ox.Quad(N(target), N("pav:curatedBy"), N("https://example.test/someone"), N(review_graph))]
    with pytest.raises(review.LedgerError, match="curation"):
        review.apply_ledger(curated, newer, review_graph=review_graph)


def test_accepting_one_of_two_proposals_of_the_same_triple_needs_both_decided(tmp_path):
    b, first = build([("1", "1")], mapping_set="set-a")
    _, second = build([("1", "1")], mapping_set="set-b", builder=b)
    ledger = tmp_path / "decisions.csv"
    review.record_decision(b, first[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    _, review_graph = graphs()
    with pytest.raises(review.LedgerError, match="statement-only"):
        review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=review_graph)
    review.record_decision(b, second[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    both = review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=review_graph)
    assert len(both.applied) == 2 and live(both.quads, triple_of(("1", "1")))


def test_rejecting_an_agent_accepted_statement_withdraws_its_triple(ledger):
    # A documentation link has no criticality floor, so agentAccepted is a legitimate status here
    # (an identity crosswalk labelled non-critical is not: see test_review_floor.py).
    b, targets = build([("1", "1")], criticality="non-critical", confidence="high", predicate="rdfs:seeAlso")
    assert live(b.quads, triple_of(("1", "1"), "rdfs:seeAlso"))         # agentAccepted is asserted
    review.record_decision(b, targets[("1", "1")], "rejected", reviewer=REVIEWER, date=DAY, path=ledger)
    _, review_graph = graphs()
    result = review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=review_graph)
    assert statuses(result.quads) == {targets[("1", "1")]: "rejected"}
    assert not live(result.quads, triple_of(("1", "1"), "rdfs:seeAlso"))
    assert validate(list(result.quads)).conforms


def test_a_duplicate_copy_of_the_graphs_changes_no_count(ledger):
    b, targets = build([("1", "1"), ("2", "2")])
    review.record_decision(b, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    decisions = review.load_decisions(ledger)
    copy = N(iri.corpus_graph("crosswalk", "fixture-copy"))
    doubled = list(b.quads) + [ox.Quad(q.subject, q.predicate, q.object, copy) for q in b.quads]
    _, review_graph = graphs()
    single = review.apply_ledger(b.quads, decisions, review_graph=review_graph)
    twice = review.apply_ledger(doubled, decisions, review_graph=review_graph)
    assert review.status_counts(twice.quads) == review.status_counts(single.quads) == {"awaitingReview": 1,
                                                                                         "humanAccepted": 1}
    assert [len(t) for _, _, t in twice.applied] == [1]
    assert len(live(twice.quads, triple_of(("1", "1")))) == 2          # asserted where each reifier is
    assert len(review.review_queue(twice.quads)) == len(review.review_queue(single.quads)) == 1
    assert_statement_only(list(twice.quads))


def test_nothing_is_decided_without_a_recorded_row():
    b, targets = build([("1", "1"), ("2", "2")])
    _, review_graph = graphs()
    result = review.apply_ledger(b.quads, [], review_graph=review_graph)
    assert set(result.quads) == set(b.quads) and result.applied == ()
    assert set(statuses(result.quads).values()) == {"awaitingReview"}
    assert all(item.suggested_decision == "" for item in review.review_queue(result.quads))


def test_node_targets_are_decided_and_pending_nodes_reduce_to_their_record(ledger):
    """Non-floor content (a critical node with a floor link is in test_review_floor.py)."""
    b, graph = GraphBuilder(), graphs()[0]
    concept = iri.profile_concept("fixture-scheme", "proposed")
    b.type(concept, "skos:Concept", graph)
    b.add(concept, "rdfs:seeAlso", "https://example.test/vocabulary/parent", graph)
    provenance.mark_derived(b, concept, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence="fixture", confidence="medium", criticality="critical", graph=graph)
    reviewed = review.view_quads(b, "reviewed")
    assert not any(q.subject == N(concept) and q.predicate in (N("rdf:type"), N("rdfs:seeAlso")) for q in reviewed)
    assert any(q.subject == N(concept) and q.predicate == N(provenance.terms().review_status) for q in reviewed)
    assert set(review.view_quads(b, "full")) == set(b.quads)
    with pytest.raises(review.LedgerError, match="humanAmended"):
        review.record_decision(b, concept, "humanAmended", reviewer=REVIEWER, date=DAY,
                               amended_object="<https://example.test/x>", path=ledger)
    row = review.record_decision(b, concept, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    content = review.node_content(b, concept)
    assert row.node_content == content and row.key == review.node_key(concept, content)
    assert row.subject == row.mapping_set == ""
    assert review.load_decisions(ledger) == [row]
    views = review.materialise_views(b.quads, [row], review_graph=graphs()[1])
    assert ox.Quad(N(concept), N("rdfs:seeAlso"), N("https://example.test/vocabulary/parent"), N(graph)) in views.reviewed
    # Undecided, the node's non-critical content stays in the decided store (and the full view).
    undecided = review.materialise_views(b.quads, [], review_graph=graphs()[1])
    assert set(undecided.full) == set(b.quads)
    assert not any(q.subject == N(concept) and q.predicate == N("rdfs:seeAlso") for q in undecided.reviewed)


def test_reviewed_view_drops_a_leaked_pending_triple_and_apply_refuses_it():
    b, targets = build([("1", "1")])
    leaked = list(b.quads) + [ox.Quad(*triple_of(("1", "1")), N(iri.corpus_graph("identity", "fixture")))]
    assert not live(review.view_quads(leaked, "reviewed"), triple_of(("1", "1")))
    assert live(review.view_quads(leaked, "full"), triple_of(("1", "1")))
    with pytest.raises(review.LedgerError, match="statement-only"):
        review.apply_ledger(leaked, [], review_graph=graphs()[1])
    with pytest.raises(ValueError):
        review.view_quads(leaked, "everything")


def test_accepting_never_adds_a_statement_about_a_vocabulary_term(ledger):
    b, graph = GraphBuilder(), graphs()[0]
    target = iri.xwalk("fixture", "about-psc")
    efs = config.PSC_CONCEPT_NS + "PSC-CV-000035"
    provenance.mark_statement(b, target, efs, "iop:hasConstraint", "https://example.test/constraint/female",
                              graph=graph, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                              evidence="fixture", confidence="high", criticality="critical")
    review.record_decision(b, target, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    with pytest.raises(review.LedgerError, match="vocabulary term"):
        review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=graphs()[1])
    # No sub-tree of smn is exempt: the corpus has its own root and mints nothing under smn.
    for iri_ in (efs, config.GCDFO_NS + "X", config.SMN_NS + "Abundance", config.SMN_DATA_SUBTREE + "stock/x",
                 config.SMN_PROFILE_CORPUS_SUBTREE + "concept/x", config.PSC_SCHEME_NS + "x"):
        assert review._vocabulary_term(N(iri_)), iri_
    assert not review._vocabulary_term(N(iri.ident("stock", "source-a", "1")))
    assert not review._vocabulary_term(N("https://w3id.org/smn-data-graph/id/stock/a/1"))   # a separate root


def test_invented_vocabulary_iri_in_an_amendment_is_refused(ledger, tiny_vocab):
    b, targets = build([("1", "1")])
    impossible = config.GCDFO_NS + "ZzSalmongraphNegativeControlNeverDeclared"
    review.record_decision(b, targets[("1", "1")], "humanAmended", reviewer=REVIEWER, date=DAY,
                           amended_object=impossible, path=ledger)
    with pytest.raises(UndeclaredIRIError):
        review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=graphs()[1], vocab=tiny_vocab)


def mark_pending(b, target, s, p, o, graph, *, evidence="fixture", criticality="critical"):
    provenance.mark_statement(b, target, s, p, o, graph=graph, agent=iri.model_agent("m"),
                              activity=iri.activity("agent-run", "r"), evidence=evidence, confidence="high",
                              criticality=criticality)


@pytest.mark.parametrize("subject", [config.SMN_DATA_SUBTREE + "stock/x",
                                     config.SMN_PROFILE_CORPUS_SUBTREE + "concept/x"])
@pytest.mark.parametrize("decision", ["humanAccepted", "humanAmended"])
def test_no_decision_asserts_a_triple_about_the_smn_data_or_profile_sub_trees(ledger, tiny_vocab, subject,
                                                                              decision):
    """The base is a separate root: the D10 sub-trees get no exemption, under the default layout too."""
    assert config.current().base == config.DEFAULT_BASE
    b, graph = GraphBuilder(), graphs()[0]
    target = iri.xwalk("fixture", "smn-subject")
    mark_pending(b, target, subject, "skos:closeMatch", "https://example.test/id/b", graph)
    extra = {"amended_object": "<https://example.test/id/c>"} if decision == "humanAmended" else {}
    review.record_decision(b, target, decision, reviewer=REVIEWER, date=DAY, path=ledger, **extra)
    for vocab in (None, tiny_vocab):
        with pytest.raises(review.LedgerError, match="vocabulary term"):
            review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=graphs()[1], vocab=vocab)
    # A rejection asserts nothing about the IRI, so it is recorded and the statement stays a reifier.
    rejected = ledger.parent / "rejected.csv"
    review.record_decision(b, target, "rejected", reviewer=REVIEWER, date=DAY, path=rejected)
    result = review.apply_ledger(b.quads, review.load_decisions(rejected), review_graph=graphs()[1], vocab=tiny_vocab)
    assert statuses(result.quads) == {target: "rejected"}
    assert not [q for q in result.quads if q.subject == N(subject)]


def test_a_base_under_smn_still_cannot_make_a_decision_write_there(tmp_path):
    """config still accepts the D10 base; the review guard refuses every statement it would add."""
    with config.override(base=config.SMN_DATA_SUBTREE, profile_base=config.SMN_PROFILE_CORPUS_SUBTREE):
        b, targets = build([("1", "1")])
        ledger = tmp_path / "decisions.csv"
        review.record_decision(b, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
        with pytest.raises(review.LedgerError, match="vocabulary term"):
            review.apply_ledger(b.quads, review.load_decisions(ledger), review_graph=graphs()[1])


# ==========================================================================
# Node targets are keyed by their content (E6)
# ==========================================================================

PARENT = "https://example.test/vocabulary/parent-reviewed"


def proposed_concept(parent=PARENT, *, extra=(), evidence="fixture", graph=None):
    """A pending node whose content has no floor predicate (a floor link would be refused undecided)."""
    b, graph = GraphBuilder(), graph or graphs()[0]
    concept = iri.profile_concept("fixture-scheme", "proposed")
    b.type(concept, "skos:Concept", graph)
    b.add(concept, "rdfs:seeAlso", parent, graph)
    for p, o in extra:
        b.add(concept, p, o, graph)
    provenance.mark_derived(b, concept, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence=evidence, confidence="medium", criticality="critical", graph=graph)
    return b, concept


def test_a_node_decision_does_not_follow_changed_content_after_a_rebuild(ledger):
    first, concept = proposed_concept()
    review.record_decision(first, concept, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    decisions = review.load_decisions(ledger)
    _, review_graph = graphs()
    # A rebuild with the same content, other evidence and another graph keeps the key.
    same, _ = proposed_concept(evidence="other fixture evidence", graph=iri.corpus_graph("crosswalk", "fixture-2"))
    kept = review.apply_ledger(same.quads, decisions, review_graph=review_graph)
    assert kept.missing == () and statuses(kept.quads) == {concept: "humanAccepted"}
    # The same IRI with content nobody reviewed: reported missing, still pending, stripped from the view.
    for changed in (proposed_concept("https://example.test/vocabulary/parent-NOT-reviewed")[0],
                    proposed_concept(extra=[("skos:definition", L("A fixture concept.", lang="en"))])[0]):
        result = review.apply_ledger(changed.quads, decisions, review_graph=review_graph)
        assert result.missing_targets() == [concept] and result.applied == ()
        assert statuses(result.quads) == {concept: "awaitingReview"}
        reviewed = review.view_quads(result.quads, "reviewed")
        assert not [q for q in reviewed if q.subject == N(concept) and q.predicate == N("rdfs:seeAlso")]
        assert review.node_content(changed, concept) != decisions[0].node_content
    # A hand edit of the recorded digest no longer matches the row's key.
    ledger.write_text(ledger.read_text().replace(decisions[0].node_content, "0" * 64))
    with pytest.raises(review.LedgerError, match="does not match"):
        review.load_decisions(ledger)


def test_node_content_ignores_marks_decisions_and_the_statements_they_govern(ledger):
    """A selection set (a node) whose entries are statements: deciding entries keeps the set's key."""
    b, graph = GraphBuilder(), graphs()[0]
    the_set = iri.selection("fixture-set", "v1")
    b.type(the_set, "prov:Collection", graph)
    b.label(the_set, "Fixture selection", graph)
    provenance.mark_derived(b, the_set, agent=iri.model_agent("m"), activity=iri.activity("agent-run", "r"),
                            evidence="fixture", confidence="medium", criticality="non-critical", graph=graph)
    units = {n: iri.ident("stock", "source-a", n) for n in ("1", "2", "3")}
    entries = {}
    for n in ("1", "2"):
        entries[n] = f"{the_set}/include/{iri.stable_key(the_set, 'prov:hadMember', units[n])}"
        mark_pending(b, entries[n], the_set, "prov:hadMember", units[n], graph, evidence=f"entry {n}")
    before = review.review_keys(b)[the_set]
    assert before == review.node_key(the_set, review.node_content(b, the_set))
    review.record_decision(b, the_set, "humanAccepted", reviewer=REVIEWER, date=DAY, note="Set reviewed.", path=ledger)
    review.record_decision(b, entries["1"], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    review.record_decision(b, entries["2"], "humanAmended", reviewer=REVIEWER, date=DAY,
                           amended_object=f"<{units['3']}>", path=ledger)
    decisions = review.load_decisions(ledger)
    _, review_graph = graphs()
    once = review.apply_ledger(b.quads, decisions, review_graph=review_graph)
    member = lambda n: (N(the_set), N("prov:hadMember"), N(units[n]))  # noqa: E731
    assert live(once.quads, member("1")) and live(once.quads, member("3")) and not live(once.quads, member("2"))
    assert review.review_keys(once.quads)[the_set] == before and once.missing == ()
    twice = review.apply_ledger(once.quads, decisions, review_graph=review_graph)
    assert twice.quads == once.quads and twice.missing == () and len(twice.applied) == 3
    doubled = list(b.quads) + [ox.Quad(q.subject, q.predicate, q.object, N(iri.corpus_graph("crosswalk", "copy")))
                               for q in b.quads]
    assert review.node_content(doubled, the_set) == review.node_content(b, the_set)


def test_a_node_whose_content_has_a_blank_node_cannot_be_decided(ledger):
    b, concept = proposed_concept(extra=[("dcterms:relation", GraphBuilder.bnode("fixture", "anonymous"))])
    assert review.review_keys(b) == {concept: None} and review.node_content(b, concept) is None
    with pytest.raises(review.LedgerError, match="stable key"):
        review.record_decision(b, concept, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    assert not ledger.exists()


def test_node_rows_need_their_content_digest_and_statement_rows_refuse_one(ledger, tmp_path):
    b, concept = proposed_concept()
    row = review.record_decision(b, concept, "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    with pytest.raises(review.LedgerError, match="node_content"):
        review.decision_id(replace(row, node_content="", key=""))
    s, targets = build([("1", "1")])
    statement_row = review.record_decision(s, targets[("1", "1")], "humanAccepted", reviewer=REVIEWER, date=DAY,
                                           path=tmp_path / "other.csv")
    assert statement_row.node_content == ""
    with pytest.raises(review.LedgerError, match="node_content"):
        review.decision_id(replace(statement_row, node_content=row.node_content))


# ==========================================================================
# A compiled-style observation whose year basis awaits review
# ==========================================================================

META = "https://example.test/graph/metadata"
CUBE = "https://example.test/graph/cube"


def observation_with_pending_semantics():
    """The validator's observation contract (tests/test_validate.py), with the compiler's reifier links."""
    b = GraphBuilder()
    obs, dataset, dsd = ("https://example.test/obs/1", "https://example.test/dataset", "https://example.test/dsd")
    measure, year, stock = ("https://example.test/column/count", "https://example.test/column/year",
                            "https://example.test/column/stock")
    yc, mc, sc = ("https://example.test/component/year", "https://example.test/component/measure",
                  "https://example.test/component/stock")
    for column, role in ((measure, "qb:MeasureProperty"), (year, "qb:DimensionProperty"), (stock, "qb:DimensionProperty")):
        b.type(column, "csvw:Column", META)
        b.type(column, role, META)
    b.type(obs, "qb:Observation", CUBE)
    b.type(obs, "sosa:Observation", CUBE)
    b.type(dataset, "qb:DataSet", META)
    b.type(dsd, "qb:DataStructureDefinition", META)
    b.add(dataset, "qb:structure", dsd, META)
    b.add(obs, "qb:dataSet", dataset, CUBE)
    b.add(obs, "sosa:observedProperty", measure, CUBE)
    b.add(obs, "sosa:hasSimpleResult", ox.Literal(12.0), CUBE)
    b.add(obs, year, ox.Literal("1990", datatype=N("xsd:gYear")), CUBE)
    b.add(obs, stock, "https://example.test/id/stock/001", CUBE)
    b.add(obs, "prov:wasDerivedFrom", yc, CUBE)
    for component in (yc, mc, sc):
        b.type(component, "qb:ComponentSpecification", META)
        b.add(dsd, "qb:component", component, META)
    b.add(mc, "qb:measure", measure, META)
    b.add(sc, "qb:dimension", stock, META)
    b.add(yc, "prov:wasDerivedFrom", year, META)
    b.add(yc, "prov:wasDerivedFrom", measure, META)
    agent = provenance.ai_agent(b, "fixture-model", graph=META)
    activity = provenance.activity_node(b, iri.activity("build", "observation-fixture"), graph=META,
                                        label="fixture", date=DAY)
    reifiers = {}
    for name, (s, p, o) in {"concept": (measure, "qb:concept", "https://example.test/vocabulary/source-count"),
                            "unit": (measure, "qudt:unit", "unit:NUM"),
                            "year": (yc, "qb:dimension", "smn:broodYear")}.items():
        reifiers[name] = iri.xwalk("fixture-observation", name)
        provenance.mark_statement(b, reifiers[name], s, p, o, graph=META, agent=agent, activity=activity,
                                  evidence="Source mapping pending fixture review.", confidence="high",
                                  criticality="critical")
        b.add(obs if name == "year" else s, "prov:wasDerivedFrom", reifiers[name], CUBE if name == "year" else META)
    return b, obs, reifiers


@pytest.mark.parametrize("year_decision", ["humanAccepted", "humanAmended"])
def test_accepting_a_year_basis_materialises_the_canonical_year_and_validates(ledger, year_decision):
    b, obs, reifiers = observation_with_pending_semantics()
    assert validate(b.quads).conforms
    for name in ("concept", "unit"):
        review.record_decision(b, reifiers[name], "humanAccepted", reviewer=REVIEWER, date=DAY, path=ledger)
    extra = {"amended_object": f"<{config.SMN_NS}returnYear>"} if year_decision == "humanAmended" else {}
    review.record_decision(b, reifiers["year"], year_decision, reviewer=REVIEWER, date=DAY, path=ledger, **extra)
    views = review.materialise_views(b.quads, review.load_decisions(ledger), review_graph=graphs()[1])
    basis = "returnYear" if year_decision == "humanAmended" else "broodYear"
    expected = ox.Quad(N(obs), N(config.SMN_NS + basis), ox.Literal("1990", datatype=N("xsd:gYear")), N(CUBE))
    for quads in (views.full, views.reviewed):
        assert expected in quads
        assert not any(q.subject == N(obs) and q.predicate == N("smn:broodYear" if basis == "returnYear"
                                                                 else "smn:returnYear") for q in quads)
        report = validate(list(quads))
        assert report.conforms, report.text
    pending = review.view_quads(b, "reviewed")
    assert not any(q.subject == N(obs) and q.predicate.value.startswith(config.SMN_NS) for q in pending)
    assert validate(pending).conforms                                # pending candidates stay statement-only


# ==========================================================================
# The build records the ledger but never applies it
# ==========================================================================

def test_ledger_state_records_presence_without_applying(ledger):
    assert review.ledger_state(ledger) == {"status": "none_present"}
    ledger.parent.mkdir(parents=True)
    ledger.write_bytes(det.csv_bytes(review.DECISION_COLUMNS, []))
    assert review.ledger_state(ledger) == {"status": "no_decision_rows", "sha256": det.sha256_file(ledger)}
    valid_ledger(ledger)
    state = review.ledger_state(ledger)
    assert state == {"status": "recorded_not_applied", "sha256": det.sha256_file(ledger), "rows": 1,
                     "effective": 1, "applied_by": "salmongraph.review.apply_ledger"}
