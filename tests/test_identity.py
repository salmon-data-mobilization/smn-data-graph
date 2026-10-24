"""Identity layers: authority nodes, membership, crosswalks, selection sets, DFO ingestion.

Fixture vocabularies (``fixtures/salmongraph/identity``) declare only the
identity terms; the real smn/gcdfo pins are checked separately as positive
controls. The DFO crosswalk fixture has the real header and schema structure
with fictional rows. No test reaches the network.
"""

from __future__ import annotations

import csv
import io
import shutil
import socket
from pathlib import Path

import pyoxigraph as ox
import pytest

from salmongraph import config, identity, iri, provenance, review, validate
from salmongraph.config import GCDFO_NS, PSC_VOCAB_NS, SMN_NS, STATIC_NS
from salmongraph.graph import RDF_REIFIES, GraphBuilder, L, N
from salmongraph.vocab import PSC_DOCUMENT_PATTERNS, UndeclaredIRIError, VocabIndex, VocabSource

FIX = Path(__file__).resolve().parent / "fixtures" / "salmongraph"
IDFIX = FIX / "identity"
DFO_DIR = IDFIX / "dfo-smu-cu-du"
DFO_CSV = DFO_DIR / identity.DFO_SMU_CU_DU_FILE
SDG = "https://w3id.org/smn-data-graph/"      # the instance base (its own root, not under smn)
CV = "2026.10.27"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
SOURCE = "https://example.test/registers/units/v1"
SKOS = STATIC_NS["skos"]
RDFS = STATIC_NS["rdfs"]
DCT = STATIC_NS["dcterms"]
PROV = STATIC_NS["prov"]
SSSOM = STATIC_NS["sssom"]
SEMAPV = STATIC_NS["semapv"]
PROBE = GCDFO_NS + "UndeclaredIdentityGuardProbe"   # a negative control no vocabulary declares


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("identity tests must be offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


@pytest.fixture
def cfg():
    with config.override(base=SDG) as c:
        yield c


def _sources(gcdfo=IDFIX / "identity-gcdfo.ttl"):
    return [
        VocabSource("smn", SMN_NS, "identity smn", IDFIX / "identity-smn.ttl",
                    ontology_iri="https://w3id.org/smn", version="test-smn"),
        VocabSource("gcdfo", GCDFO_NS, "identity gcdfo", gcdfo,
                    ontology_iri="https://w3id.org/gcdfo/salmon", version="test-gcdfo"),
        VocabSource("psc", PSC_VOCAB_NS, "tiny psc", FIX / "tiny-psc.ttl", ontology_iri=PSC_VOCAB_NS,
                    version="test-psc", non_term=PSC_DOCUMENT_PATTERNS),
    ]


@pytest.fixture
def vocab(cfg):
    return VocabIndex(_sources(), cfg=cfg, offline=True)


@pytest.fixture
def b(vocab, cfg):
    return GraphBuilder(vocab, cfg=cfg)


def graphs():
    return {name: iri.corpus_graph(name, CV) for name in ("identity", "membership", "crosswalk", "review")}


def run_nodes(b):
    """A model agent and a dated agent-run activity, as an agent run records them."""
    g = graphs()["review"]
    agent = provenance.ai_agent(b, "fixture-model", graph=g)
    act = provenance.activity_node(b, iri.activity("agent-run", "fixture-run"), graph=g,
                                   label="fixture run", date="2026-10-24", associated_with=[agent])
    return agent, act


def cu(local, authority="dfo"):
    return iri.ident("cu", authority, local)


def smu(local):
    return iri.ident("smu", "dfo", local)


def objects(b, s, p, graph=None):
    return {q.object for q in b.quads if q.subject == N(s) and q.predicate == N(p)
            and (graph is None or q.graph_name == N(graph))}


def live(b, s, p, o):
    """Graphs that assert ``s p o`` (empty = statement-only everywhere)."""
    return {q.graph_name.value for q in b.quads
            if q.subject == N(s) and q.predicate == N(p) and q.object == N(o)}


def reified(b, reifier):
    return {q.object for q in b.quads if q.subject == N(reifier) and q.predicate.value == RDF_REIFIES}


def assert_no_vocab_subjects(quads):
    """Never a triple (live or reified) whose subject is an smn, gcdfo or PSC IRI."""
    def subjects(term):
        if isinstance(term, ox.Triple):
            yield term.subject
            yield from subjects(term.object)
    for q in quads:
        for s in (q.subject, *subjects(q.object)):
            if isinstance(s, ox.NamedNode):
                assert not s.value.startswith((SMN_NS, GCDFO_NS, PSC_VOCAB_NS)), q


# ==========================================================================
# Layer 1: authority nodes
# ==========================================================================

def node_args(**changes):
    args = dict(graph=graphs()["identity"], label="TEST LAKE A", source=SOURCE,
                types=["gcdfo:ConservationUnit"], species=STATIC_NS["obo"] + "NCBITaxon_8023")
    args.update(changes)
    return args


def test_authority_node_states_the_source_once(b):
    g = graphs()["identity"]
    region = identity.authority_node(b, "region", "dfo", "NORTH COAST", graph=g, label="NORTH COAST",
                                     source=SOURCE, types=["dcterms:Location"])
    col = iri.column("test-register", "v1", "units", "CU_Type")
    node = identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(
        region=region, alt_labels=["Test Lake A", "TEST LAKE A"], attributes=[(col, "Current")]))
    assert node == SDG + "id/cu/dfo/SEL-T-01"
    assert region == SDG + "id/region/dfo/NORTH%20COAST"
    assert objects(b, node, "rdfs:label") == {ox.Literal("TEST LAKE A")}      # verbatim, no language tag
    assert objects(b, node, "dcterms:identifier") == {ox.Literal("SEL-T-01")}
    assert objects(b, node, "dcterms:source") == {N(SOURCE)}
    assert objects(b, node, "rdf:type") == {N(PROV + "Entity"), N(GCDFO_NS + "ConservationUnit")}
    assert objects(b, node, identity.IN_TAXON) == {N(STATIC_NS["obo"] + "NCBITaxon_8023")}
    assert objects(b, node, "dcterms:spatial") == {N(region)}
    assert objects(b, node, "skos:altLabel") == {ox.Literal("Test Lake A")}  # the label itself is not repeated
    assert objects(b, node, col) == {ox.Literal("Current")}
    assert set(b.graphs()) == {g}
    before = b.nquads()
    assert identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(
        region=region, alt_labels=["Test Lake A"], attributes=[(col, "Current")])) == node
    assert b.nquads() == before                                             # the same statement is a no-op
    b.assert_vocab()


def test_a_node_is_minted_once_by_its_source(b):
    identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args())
    before = b.nquads()
    for changes in ({"label": "Another name"}, {"source": "https://example.test/other"}):
        with pytest.raises(ValueError, match="minted once"):
            identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(**changes))
    with pytest.raises(ValueError, match="minted once"):
        identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(identifier="SEL-T-1"))
    assert b.nquads() == before
    # A second builder learns what is already minted from the shared identity graph.
    other = GraphBuilder(b.vocab, cfg=b.cfg)
    other.extend(b.quads)
    with pytest.raises(ValueError, match="minted once"):
        identity.authority_node(other, "cu", "dfo", "SEL-T-01", **node_args(label="Renamed"))


@pytest.mark.parametrize("graph", ["dataset-identity", "membership", "not-a-graph"])
def test_authority_nodes_live_only_in_the_shared_identity_graph(b, graph):
    g = {"dataset-identity": iri.named_graph("some-dataset", "1", "identity"),
         "membership": graphs()["membership"], "not-a-graph": SDG + "graph/whatever"}[graph]
    with pytest.raises(ValueError, match="shared corpus identity graph"):
        identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(graph=g))
    assert len(b) == 0


def test_vocabulary_iris_are_checked_before_writing(b, cfg):
    with pytest.raises(UndeclaredIRIError) as err:
        identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(types=[PROBE]))
    assert err.value.iris == [PROBE] and len(b) == 0
    bare = GraphBuilder(cfg=cfg)
    with pytest.raises(ValueError, match="no VocabIndex"):
        identity.authority_node(bare, "cu", "dfo", "SEL-T-01", **node_args())
    assert len(bare) == 0
    # No guarded IRI, no vocabulary needed.
    identity.authority_node(bare, "stock", "test-agency", "7", **node_args(types=[]))


@pytest.mark.parametrize("predicate", ["gcdfo:hasConservationUnit", "skos:broader", "smn:populationOf",
                                       "skos:exactMatch", "owl:sameAs", "dcterms:type"])
def test_links_are_never_attributes(b, predicate):
    with pytest.raises(ValueError):
        identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(attributes=[(predicate, "x")]))
    assert len(b) == 0


def test_species_and_region_are_checked(b):
    for bad in ({"species": STATIC_NS["obo"] + "RO_0002162"}, {"species": "Sockeye"},
                {"region": cu("SEL-T-09")}, {"region": "https://example.test/area"},
                {"label": "  "}, {"source": "not an iri"}):
        with pytest.raises(ValueError):
            identity.authority_node(b, "cu", "dfo", "SEL-T-01", **node_args(**bad))
    assert len(b) == 0


def test_nothing_is_minted_under_smn():
    with config.override(base=SMN_NS + "data/") as c:
        vb = GraphBuilder(VocabIndex(_sources(), cfg=c, offline=True), cfg=c)
        g = iri.corpus_graph("identity", CV)
        with pytest.raises(iri.MintError, match="mints nothing"):
            identity.authority_node(vb, "stock", "test-agency", "7", graph=g, label="x", source=SOURCE)
        with pytest.raises(iri.MintError, match="mints nothing"):
            identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
        assert len(vb) == 0


# ==========================================================================
# Layer 2: membership
# ==========================================================================

def row(member=None, group=None, **changes):
    args = dict(member=member or cu("SEL-T-01"), group=group or smu("SEL-FIA-T1"), source="test-register",
                source_version="v1", key="SEL-T-01", source_iri=SOURCE,
                predicate="gcdfo:conservationUnitOf")
    args.update(changes)
    return identity.MembershipRow(**args)


def test_published_membership_is_asserted_and_cited(b):
    g = graphs()["membership"]
    r = identity.add_membership(b, row(), graph=g)
    assert r == SDG + "membership/test-register/v1/SEL-T-01"
    p = GCDFO_NS + "conservationUnitOf"
    assert live(b, cu("SEL-T-01"), p, smu("SEL-FIA-T1")) == {g}            # roll-ups work
    assert reified(b, r) == {ox.Triple(N(cu("SEL-T-01")), N(p), N(smu("SEL-FIA-T1")))}
    assert objects(b, r, "dcterms:source") == {N(SOURCE)}
    assert objects(b, r, "prov:wasDerivedFrom") == {N(SOURCE)}
    assert objects(b, r, "pav:version") == {ox.Literal("v1")}
    assert objects(b, r, "sssom:mapping_justification") == {N(identity.SOURCE_UNSTATED_JUSTIFICATION)}
    t = provenance.terms(b.cfg)
    for mark in (t.review_status, t.confidence, t.criticality, PROV + "wasAttributedTo"):
        assert objects(b, r, mark) == set()                                  # source-stated: no D6 marks
    for validity in ("schema:validFrom", "schema:validThrough"):
        assert objects(b, r, validity) == set()                              # a snapshot is a version
    assert review.review_queue(b.quads) == []
    assert validate.validate(b.quads).conforms
    b.assert_vocab()
    before = b.nquads()
    identity.add_membership(b, row(), graph=g)
    assert b.nquads() == before


def test_validity_is_written_only_when_the_source_states_it(b):
    r = identity.add_membership(b, row(valid_from="2020-01-01", valid_to="2024-12-31",
                                       justification=SEMAPV + "ManualMappingCuration"),
                                graph=graphs()["membership"])
    assert objects(b, r, "schema:validFrom") == {L("2020-01-01", "xsd:date")}
    assert objects(b, r, "schema:validThrough") == {L("2024-12-31", "xsd:date")}
    assert objects(b, r, "sssom:mapping_justification") == {N(SEMAPV + "ManualMappingCuration")}
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        identity.add_membership(b, row(key="SEL-T-02", member=cu("SEL-T-02"), valid_from="2020"),
                                graph=graphs()["membership"])


@pytest.mark.parametrize("predicate", ["skos:broader", "skos:broaderTransitive", "gcdfo:hasConservationUnit",
                                       "smn:hasPopulation", "skos:broadMatch", None])
def test_hierarchy_and_inverse_predicates_are_refused(b, predicate):
    with pytest.raises(ValueError):
        identity.add_membership(b, row(predicate=predicate), graph=graphs()["membership"])
    assert len(b) == 0


def test_membership_predicates_fit_their_domain_and_range(b):
    g = graphs()["membership"]
    pop = iri.ident("population", "dfo-nuseds", "47925")
    site = iri.ident("site", "dfo-nuseds", "220")
    ok = identity.add_membership(b, row(member=pop, group=cu("SEL-T-01"), key="47925",
                                        predicate="smn:populationOf"), graph=g)
    assert live(b, pop, SMN_NS + "populationOf", cu("SEL-T-01")) == {g}
    refused = [
        # gcdfo restates smn:populationOf's range as gcdfo:ConservationUnit, so only a DFO CU fits.
        row(member=pop, group=cu("180", "psf"), key="47925b", predicate="smn:populationOf"),
        row(member=pop, group=smu("SEL-FIA-T1"), key="47925c", predicate="smn:populationOf"),
        # A site is not a population; no membership predicate fits a site (review S2).
        row(member=site, group=cu("SEL-T-01"), key="220", predicate="smn:populationOf"),
        row(member=site, group=cu("SEL-T-01"), key="220b", predicate="gcdfo:conservationUnitOf"),
        # A PSF CU is not a gcdfo:ConservationUnit (review S2: the PSF-only Babine units).
        row(member=cu("180", "psf"), group=smu("SEL-FIA-T1"), key="180"),
        row(member=cu("SEL-T-01"), group=cu("SEL-T-01"), key="self"),
        row(member=SDG + "obs/x/1/2", key="obs"),
        row(member=GCDFO_NS + "ConservationUnit", key="vocab"),
    ]
    before = b.nquads()
    for bad in refused:
        with pytest.raises(ValueError):
            identity.add_membership(b, bad, graph=g)
    assert b.nquads() == before
    assert ok in {q.subject.value for q in b.quads}


def test_agent_membership_is_statement_only_and_queued(b):
    agent, act = run_nodes(b)
    g = graphs()["membership"]
    proposal = row(member=cu("SEL-T-02"), key="SEL-T-02", source="test-agent-proposals",
                   source_iri="https://example.test/evidence/report.pdf")
    r = identity.add_membership(b, proposal, graph=g, agent=agent, activity=act, confidence="high",
                                evidence="Report table 3 lists TEST LAKE B under TEST SOCKEYE SMU A.")
    p = GCDFO_NS + "conservationUnitOf"
    assert live(b, cu("SEL-T-02"), p, smu("SEL-FIA-T1")) == set()           # in no graph at all
    assert reified(b, r) == {ox.Triple(N(cu("SEL-T-02")), N(p), N(smu("SEL-FIA-T1")))}
    t = provenance.terms(b.cfg)
    assert objects(b, r, t.review_status) == {N(t.values["awaitingReview"])}
    assert objects(b, r, t.criticality) == {N(t.values["critical"])}
    assert objects(b, r, "dcterms:source") == set()                         # the agent read it; it is not the source
    assert N("https://example.test/evidence/report.pdf") in objects(b, r, "prov:wasDerivedFrom")
    assert objects(b, r, "sssom:mapping_justification") == {N(identity.AGENT_JUSTIFICATION)}
    queue = review.review_queue(b.quads)
    assert [(i.target, i.criticality) for i in queue] == [(r, "critical")]
    assert validate.validate(b.quads).conforms
    for bad in ({"assert_triple": True}, {"justification": "semapv:UnspecifiedMatching"},
                {"evidence": None}, {"confidence": None}):
        args = dict(graph=g, agent=agent, activity=act, confidence="high", evidence="e")
        args.update(bad)
        with pytest.raises(ValueError):
            identity.add_membership(b, row(member=cu("SEL-T-03"), key="SEL-T-03", source="x"), **args)
    with pytest.raises(ValueError, match="validity"):
        identity.add_membership(b, row(member=cu("SEL-T-03"), key="SEL-T-03", source="x", valid_from="2020-01-01"),
                                graph=g, agent=agent, activity=act, confidence="high", evidence="e")
    # Once a source asserts the membership, a pending proposal for it is refused.
    identity.add_membership(b, row(), graph=g)
    with pytest.raises(ValueError, match="already asserted"):
        identity.add_membership(b, row(source="test-agent-proposals"), graph=g, agent=agent, activity=act,
                                confidence="high", evidence="e")


def test_a_membership_key_names_one_statement(b):
    g = graphs()["membership"]
    identity.add_membership(b, row(), graph=g)
    with pytest.raises(ValueError, match="already reifies"):
        identity.add_membership(b, row(group=smu("OTHER")), graph=g)


# ==========================================================================
# Layer 3: crosswalks
# ==========================================================================

def test_published_exact_match_is_asserted_with_its_source(b):
    g = graphs()["crosswalk"]
    s, o = iri.ident("cu", "psf", "180"), cu("SEL-T-01")
    r = identity.add_crosswalk(b, s, "skos:exactMatch", o, mapping_set="psf-dfo-cu", graph=g,
                               justification="semapv:ManualMappingCuration", evidence=[SOURCE + "#table-2"],
                               published_source=SOURCE, source_version="v1", confidence_score=1.0)
    assert r.startswith(SDG + "xwalk/psf-dfo-cu/")
    assert live(b, s, SKOS + "exactMatch", o) == {g}
    assert objects(b, r, "dcterms:source") == {N(SOURCE)}
    assert objects(b, r, "prov:wasDerivedFrom") == {N(SOURCE), N(SOURCE + "#table-2")}
    assert objects(b, r, "sssom:confidence") == {L(1.0)}
    assert objects(b, r, provenance.terms(b.cfg).review_status) == set()
    assert validate.validate(b.quads).conforms
    assert review.review_queue(b.quads) == []


def test_agents_never_assert_exact_match(b):
    agent, act = run_nodes(b)
    before = b.nquads()
    with pytest.raises(ValueError, match="transitive"):
        identity.add_crosswalk(b, iri.ident("cu", "psf", "180"), "skos:exactMatch", cu("SEL-T-01"),
                               mapping_set="psf-dfo-cu", graph=graphs()["crosswalk"],
                               justification="semapv:AgentBasedMatching", evidence="same index string",
                               agent=agent, activity=act, confidence="high")
    assert b.nquads() == before


def test_agent_crosswalk_is_statement_only_and_queued(b):
    agent, act = run_nodes(b)
    g = graphs()["crosswalk"]
    s, o = iri.ident("stock", "sasap", "107"), iri.ident("stock", "psc-frsk", "7")
    args = dict(mapping_set="sasap-psc-fraser", graph=g, justification="semapv:AgentBasedMatching",
                evidence=["Totals agree within 0.5% for 66 of 68 brood years.", "https://example.test/fig-3"],
                agent=agent, activity=act, confidence="medium", confidence_score=0.8, date="2026-10-24")
    r = identity.add_crosswalk(b, s, "skos:closeMatch", o, **args)
    assert r == iri.xwalk("sasap-psc-fraser", iri.stable_key(s, SKOS + "closeMatch", o))   # content-keyed
    assert live(b, s, SKOS + "closeMatch", o) == set()                       # statement-only everywhere
    assert reified(b, r) == {ox.Triple(N(s), N(SKOS + "closeMatch"), N(o))}
    t = provenance.terms(b.cfg)
    assert objects(b, r, t.review_status) == {N(t.values["awaitingReview"])}
    assert objects(b, r, t.criticality) == {N(t.values["critical"])}
    assert objects(b, r, "sssom:mapping_justification") == {N(identity.AGENT_JUSTIFICATION)}
    assert objects(b, r, "sssom:confidence") == {L(0.8)}
    assert [i.target for i in review.review_queue(b.quads)] == [r]
    assert validate.validate(b.quads).conforms
    with pytest.raises(ValueError, match="already marked"):
        identity.add_crosswalk(b, s, "skos:closeMatch", o, **args)


@pytest.mark.parametrize("route,justification", [
    ("agent", "semapv:UnspecifiedMatching"), ("agent", "semapv:ManualMappingCuration"),
    ("published", "semapv:AgentBasedMatching"), ("published", "https://example.test/notSemapv"),
])
def test_crosswalk_justifications(b, route, justification):
    agent, act = run_nodes(b)
    route_args = ({"agent": agent, "activity": act, "confidence": "high"} if route == "agent"
                  else {"published_source": SOURCE})
    before = b.nquads()
    with pytest.raises(ValueError, match="justif|AgentBasedMatching|SEMAPV"):
        identity.add_crosswalk(b, iri.ident("cu", "psf", "180"), "skos:closeMatch", cu("SEL-T-01"),
                               mapping_set="psf-dfo-cu", graph=graphs()["crosswalk"],
                               justification=justification, evidence="e", **route_args)
    assert b.nquads() == before


def test_crosswalk_inputs_are_checked(b):
    agent, act = run_nodes(b)
    g = graphs()["crosswalk"]
    s, o = iri.ident("cu", "psf", "180"), cu("SEL-T-01")
    base = dict(mapping_set="psf-dfo-cu", graph=g, justification="semapv:ManualMappingCuration", evidence="e")
    before = b.nquads()
    bad_calls = [
        (s, "skos:closeMatch", o, {}),                                                   # neither route
        (s, "skos:closeMatch", o, {"published_source": SOURCE, "agent": agent}),         # both routes
        (s, "skos:broader", o, {"published_source": SOURCE}),                            # hierarchy
        (s, "gcdfo:hasConservationUnit", o, {"published_source": SOURCE}),               # review S2
        (GCDFO_NS + "ConservationUnit", "skos:closeMatch", o, {"published_source": SOURCE}),  # vocab subject
        (s, "skos:closeMatch", PSC_VOCAB_NS + "concept/PSC-CV-000035", {"published_source": SOURCE}),
        (cu("SEL-T-02"), "skos:closeMatch", o, {"published_source": SOURCE}),            # one identity system
        (s, "skos:closeMatch", o, {"published_source": SOURCE, "confidence_score": 1.5}),
        (s, "skos:closeMatch", o, {"published_source": SOURCE, "evidence": []}),
        (s, "skos:closeMatch", o, {"published_source": SOURCE, "graph": graphs()["membership"]}),
    ]
    for subject, predicate, obj, extra in bad_calls:
        with pytest.raises(ValueError):
            identity.add_crosswalk(b, subject, predicate, obj, **{**base, **extra})
    assert b.nquads() == before


def test_a_pending_link_never_sits_beside_a_live_one(b):
    agent, act = run_nodes(b)
    g = graphs()["crosswalk"]
    s, o = iri.ident("cu", "psf", "180"), cu("SEL-T-01")
    identity.add_crosswalk(b, s, "skos:closeMatch", o, mapping_set="psf-dfo-cu", graph=g,
                           justification="semapv:UnspecifiedMatching", evidence="published row 4",
                           published_source=SOURCE)
    before = b.nquads()
    with pytest.raises(ValueError, match="already asserted"):
        identity.add_crosswalk(b, s, "skos:closeMatch", o, mapping_set="agent-psf-dfo", graph=g,
                               justification="semapv:AgentBasedMatching", evidence="e", agent=agent,
                               activity=act, confidence="high")
    assert b.nquads() == before


def test_skos_equivalent_forms_count_as_the_same_link(b):
    """closeMatch is symmetric and broadMatch inverts narrowMatch (SKOS S43, S44): a reasoner would make them live."""
    agent, act = run_nodes(b)
    g = graphs()["crosswalk"]
    published = dict(graph=g, justification="semapv:UnspecifiedMatching", evidence="published row 4",
                     published_source=SOURCE)
    proposed = dict(graph=g, justification="semapv:AgentBasedMatching", evidence="e", agent=agent,
                    activity=act, confidence="high")
    s, o = iri.ident("cu", "psf", "180"), cu("SEL-T-01")
    identity.add_crosswalk(b, s, "skos:closeMatch", o, mapping_set="psf-dfo-cu", **published)
    before = b.nquads()
    with pytest.raises(ValueError, match="already asserted"):
        identity.add_crosswalk(b, o, "skos:closeMatch", s, mapping_set="agent", **proposed)
    assert b.nquads() == before
    s2, o2 = iri.ident("stock", "sasap", "107"), iri.ident("stock", "psc-frsk", "7")
    identity.add_crosswalk(b, s2, "skos:broadMatch", o2, mapping_set="agent", **proposed)
    before = b.nquads()
    with pytest.raises(ValueError, match="awaiting review"):
        identity.add_crosswalk(b, o2, "skos:narrowMatch", s2, mapping_set="psc-sasap", **published)
    assert b.nquads() == before
    # Negative control: s2 narrowMatch o2 is a different claim, not an entailed form; it is written.
    identity.add_crosswalk(b, s2, "skos:narrowMatch", o2, mapping_set="psc-sasap", **published)
    assert live(b, s2, SKOS + "narrowMatch", o2) == {g}
    assert pending_live(b) == set() and validate.validate(b.quads).conforms


# ==========================================================================
# Pending critical assertions are never asserted, in either call order (S4)
# ==========================================================================

def pending_live(b):
    """Reifiers awaiting review (RDF 1.2 or legacy RDF 1.1 form) whose SPO is live in some graph."""
    t = provenance.terms(b.cfg)
    pending = {q.subject for q in b.quads if q.predicate.value == t.review_status
               and q.object.value == t.values["awaitingReview"]}
    def parts(r, name):
        return {q.object for q in b.quads if q.subject == r and q.predicate.value == STATIC_NS["rdf"] + name}
    spo = set()
    for r in pending:
        spo |= {(x.subject, x.predicate, x.object) for x in parts(r, "reifies")}
        legacy = [parts(r, name) for name in ("subject", "predicate", "object")]
        if all(len(v) == 1 for v in legacy):
            spo.add(tuple(next(iter(v)) for v in legacy))
    return {x for x in spo if any((q.subject, q.predicate, q.object) == x for q in b.quads)}


def XS():
    return iri.ident("cu", "psf", "180")


def XO():
    return cu("SEL-T-01")


def KEEP():
    """Minted when called, under the test's base (module constants would use the default)."""
    return iri.ident("stock", "psc-frsk", "7")


WRITERS = {
    "membership": (
        lambda b, agent, act: identity.add_membership(
            b, row(source="test-agent-proposals"), graph=graphs()["membership"], agent=agent, activity=act,
            confidence="high", evidence="Report table 3 lists TEST LAKE A under TEST SOCKEYE SMU A."),
        lambda b: identity.add_membership(b, row(), graph=graphs()["membership"])),
    "crosswalk": (
        lambda b, agent, act: identity.add_crosswalk(
            b, XS(), "skos:closeMatch", XO(), mapping_set="agent-psf-dfo", graph=graphs()["crosswalk"],
            justification="semapv:AgentBasedMatching", evidence="same index string", agent=agent,
            activity=act, confidence="high"),
        lambda b: identity.add_crosswalk(
            b, XS(), "skos:closeMatch", XO(), mapping_set="psf-dfo-cu", graph=graphs()["crosswalk"],
            justification="semapv:UnspecifiedMatching", evidence="published row 4", published_source=SOURCE)),
    "selection set": (
        lambda b, agent, act: identity.selection_set(
            b, "reference", "1", graph=graphs()["membership"], label="Reference",
            includes={KEEP(): "Complete series."}, excludes={}, agent=agent, activity=act, confidence="high",
            evidence="Series completeness table."),
        lambda b: identity.selection_set(
            b, "reference", "1", graph=graphs()["membership"], label="Reference",
            includes={KEEP(): "Complete series."}, excludes={}, published_source=SOURCE)),
}


@pytest.mark.parametrize("kind", sorted(WRITERS))
@pytest.mark.parametrize("agent_first", [True, False], ids=["agent-first", "published-first"])
def test_a_pending_statement_is_never_live_in_either_order(b, kind, agent_first):
    agent, act = run_nodes(b)
    propose, publish = WRITERS[kind]
    first, second = ((lambda: propose(b, agent, act)), (lambda: publish(b)))
    if not agent_first:
        first, second = second, first
    first()
    before = b.nquads()
    with pytest.raises(ValueError, match="awaiting review" if agent_first else "already asserted"):
        second()
    assert b.nquads() == before                                            # all or nothing
    assert pending_live(b) == set()
    assert validate.validate(b.quads).conforms


def test_dfo_ingest_never_asserts_what_awaits_review(vocab, cfg):
    data = identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
    p = GCDFO_NS + "conservationUnitOf"
    # Agent first: a proposal of a CU -> SMU membership that the file then publishes.
    b = GraphBuilder(vocab, cfg=cfg)
    agent, act = run_nodes(b)
    identity.add_membership(b, row(member=cu("SEL-T-02"), key="SEL-T-02", source="agent-prop"),
                            graph=graphs()["membership"], agent=agent, activity=act, confidence="high",
                            evidence="Report table 3.")
    before = b.nquads()
    with pytest.raises(ValueError, match="awaiting review"):
        identity.ingest_dfo_smu_cu_du(b, data, corpus_version=CV)
    assert b.nquads() == before and live(b, cu("SEL-T-02"), p, smu("SEL-FIA-T1")) == set()
    assert validate.validate(b.quads).conforms
    # Published first: once the file is ingested, the same proposal is refused.
    b2, _, _ = _ingest(vocab, cfg)
    agent, act = run_nodes(b2)
    before = b2.nquads()
    with pytest.raises(ValueError, match="already asserted"):
        identity.add_membership(b2, row(member=cu("SEL-T-02"), key="SEL-T-02", source="agent-prop"),
                                graph=graphs()["membership"], agent=agent, activity=act, confidence="high",
                                evidence="Report table 3.")
    assert b2.nquads() == before


def _legacy_candidate(b, s, p, o, status):
    """An RDF 1.1 rdf:Statement candidate as Codex's NuSEDS pipeline emits it, loaded from another build."""
    t = provenance.terms(b.cfg)
    statement = SDG + "assertion/psf-nuseds-cleaned/" + iri.stable_key(s, p, o, length=64)
    g = iri.named_graph("psf-nuseds-cleaned", "1", "mappings")
    for pred, value in [("rdf:type", "rdf:Statement"), ("rdf:subject", s), ("rdf:predicate", p),
                        ("rdf:object", o), ("dcterms:source", SOURCE), (t.criticality, t.values["critical"]),
                        (t.review_status, t.values[status])]:
        b.add(statement, pred, value, g)
    return statement


@pytest.mark.parametrize("status,refused", [("awaitingReview", True), ("humanAccepted", False)])
def test_legacy_statement_candidates_are_read_from_the_quads(vocab, cfg, status, refused):
    """Marks loaded from another build are not in builder.marked; the gate reads the quads."""
    data = identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
    s, p, o = cu("SER-T-03"), SKOS + "relatedMatch", iri.ident("du", "dfo", "SEL-DU-103")
    b = GraphBuilder(vocab, cfg=cfg)
    _legacy_candidate(b, o, p, s, status)        # the inverse form: relatedMatch is symmetric
    assert b.marked == {}
    before = b.nquads()
    if refused:
        with pytest.raises(ValueError, match="awaiting review"):
            identity.ingest_dfo_smu_cu_du(b, data, corpus_version=CV)
        assert b.nquads() == before
    else:                                        # negative control: a decided candidate does not block
        identity.ingest_dfo_smu_cu_du(b, data, corpus_version=CV)
        assert live(b, s, p, o) == {graphs()["crosswalk"]}


def test_a_target_is_marked_once_and_never_both_stated_and_proposed(b):
    agent, act = run_nodes(b)
    g = graphs()["membership"]
    proposal = dict(graph=g, agent=agent, activity=act, evidence="e")
    r = identity.add_membership(b, row(source="agent-prop"), confidence="high", **proposal)
    with pytest.raises(ValueError, match="already marked"):          # one confidence per reifier
        identity.add_membership(b, row(source="agent-prop"), confidence="low", **proposal)
    assert objects(b, r, provenance.terms(b.cfg).confidence) == {N(provenance.terms(b.cfg).values["high"])}
    # An unasserted published row still holds its reifier, so no proposal may mark it ...
    stated = row(member=cu("SEL-T-03"), key="SEL-T-03")
    identity.add_membership(b, stated, graph=g, assert_triple=False)
    with pytest.raises(ValueError, match="source-stated"):
        identity.add_membership(b, stated, confidence="high", **proposal)
    # ... and a published row may not cite a proposal's reifier.
    proposed = row(member=cu("SEL-T-04"), key="SEL-T-04", source="agent-prop")
    identity.add_membership(b, proposed, confidence="high", **proposal)
    before = b.nquads()
    with pytest.raises(ValueError, match="agent proposal"):
        identity.add_membership(b, proposed, graph=g, assert_triple=False)
    assert b.nquads() == before
    # The same holds for a selection set: a published set's IRI is not an agent's to mark.
    identity.selection_set(b, "s", "1", graph=g, label="S", includes={KEEP(): "a"}, excludes={},
                           published_source=SOURCE)
    with pytest.raises(ValueError, match="source-stated"):
        identity.selection_set(b, "s", "1", graph=g, label="S", includes={}, excludes={XS(): "b"},
                               agent=agent, activity=act, confidence="high", evidence="e")
    assert validate.validate(b.quads).conforms


# ==========================================================================
# Layer 4: selection sets
# ==========================================================================

def test_published_selection_set(b):
    g = graphs()["identity"]
    keep, drop = iri.ident("stock", "psc-frsk", "7"), iri.ident("stock", "psc-frsk", "19")
    s = identity.selection_set(b, "fraser-sockeye-sr-reference", "2026-10", graph=g, label="Fraser sockeye SR reference",
                               includes={keep: "In the published reference set."},
                               excludes={drop: "Aggregate definition differs between sources."},
                               published_source=SOURCE)
    assert s == SDG + "selection/fraser-sockeye-sr-reference/2026-10"
    excludes = iri.profile_term("excludes")
    assert live(b, s, PROV + "hadMember", keep) == {g}
    assert live(b, s, excludes, drop) == {g}
    assert N(STATIC_NS["owl"] + "ObjectProperty") in objects(b, excludes, "rdf:type")   # declared where used
    entry = next(q.subject.value for q in b.quads if q.predicate.value == RDF_REIFIES
                 and q.object == ox.Triple(N(s), N(excludes), N(drop)))
    assert objects(b, entry, "skos:scopeNote") == {ox.Literal("Aggregate definition differs between sources.", language="en")}
    assert validate.validate(b.quads).conforms and review.review_queue(b.quads) == []


def test_agent_selection_set_entries_await_review(b):
    agent, act = run_nodes(b)
    g = graphs()["membership"]
    keep, drop = iri.ident("stock", "psc-frsk", "7"), iri.ident("stock", "psc-frsk", "19")
    s = identity.selection_set(b, "agent-proposal", "1", graph=g, label="Agent proposal",
                               includes={keep: "Complete series."}, excludes={drop: "Hatchery influence."},
                               agent=agent, activity=act, confidence="high",
                               evidence="Series completeness table.")
    assert live(b, s, PROV + "hadMember", keep) == set()
    assert live(b, s, iri.profile_term("excludes"), drop) == set()
    t = provenance.terms(b.cfg)
    assert objects(b, s, t.review_status) == {N(t.values["agentAccepted"])}     # the set node: non-critical
    queue = review.review_queue(b.quads)
    assert len(queue) == 2 and {i.criticality for i in queue} == {"critical"}
    for item in queue:                         # statement-only, with source, justification and status
        assert len(reified(b, item.target)) == 1
        assert objects(b, item.target, "sssom:mapping_justification") == {N(identity.AGENT_JUSTIFICATION)}
        assert objects(b, item.target, t.review_status) == {N(t.values["awaitingReview"])}
        assert objects(b, item.target, "prov:wasDerivedFrom")
    assert objects(b, s, "sssom:mapping_justification") == set()                # the set node is not a mapping
    assert validate.validate(b.quads).conforms
    before = b.nquads()
    for bad in ("semapv:UnspecifiedMatching", "semapv:ManualMappingCuration"):
        with pytest.raises(ValueError, match="AgentBasedMatching"):
            identity.selection_set(b, "agent-proposal", "2", graph=g, label="Agent proposal",
                                   includes={keep: "Complete series."}, excludes={}, agent=agent, activity=act,
                                   confidence="high", evidence="e", justification=bad)
    assert b.nquads() == before


def test_selection_set_inputs_are_checked(b):
    g = graphs()["identity"]
    u = iri.ident("stock", "psc-frsk", "7")
    for kwargs in ({"includes": {u: "a"}, "excludes": {u: "b"}}, {"includes": {}, "excludes": {}},
                   {"includes": {u: " "}, "excludes": {}}, {"includes": {GCDFO_NS + "X": "a"}, "excludes": {}}):
        with pytest.raises(ValueError):
            identity.selection_set(b, "s", "1", graph=g, label="s", published_source=SOURCE, **kwargs)
    with pytest.raises(ValueError, match="exactly one"):
        identity.selection_set(b, "s", "1", graph=g, label="s", includes={u: "a"}, excludes={})
    with pytest.raises(ValueError):
        identity.selection_set(b, "s", "1", graph=graphs()["crosswalk"], label="s", includes={u: "a"},
                               excludes={}, published_source=SOURCE)
    assert len(b) == 0


# ==========================================================================
# The DFO SMU-CU-DU crosswalk
# ==========================================================================

def test_read_dfo_fixture(cfg):
    data = identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
    assert data.source_iri == f"{identity.DFO_SMU_CU_DU_REPO}/blob/{COMMIT}/{identity.DFO_SMU_CU_DU_FILE}"
    assert data.counts == {"region": 3, "smu": 3, "cu": 5, "du": 4, "rows": 5, "memberships": 4, "du_links": 5}
    nodes = {n.iri: n for n in data.nodes}
    smu_split = smu("SEL/SER-NC-T1")
    assert smu_split == SDG + "id/smu/dfo/SEL%2FSER-NC-T1"                     # '/' kept, reversibly
    assert nodes[smu_split].label == "TEST SPLIT SMU"
    assert nodes[smu("SEL-FIA-T1")].region == iri.ident("region", "dfo", "FRASER AND INTERIOR")
    river = nodes[cu("SER-T-03")]
    assert river.alt_labels == ("Test River C ",)                            # verbatim, trailing space kept
    assert river.types == (GCDFO_NS + "ConservationUnit",)
    bin_cu = nodes[cu("CK-T-9000")]
    col = iri.column("dfo-smu-cu-du", COMMIT, "pacific_salmon_smu_cu_du_x_walk", "CU_Type")
    assert (col, "Bin") in bin_cu.attributes                                 # category kept as the source's field
    du9 = nodes[iri.ident("du", "dfo", "CK-DU-09")]
    assert du9.types == () and du9.label == "Test Chinook DU 9"              # no smn/gcdfo DU class exists
    assert {(m.member, m.group) for m in data.memberships} == {
        (cu("SEL-T-01"), smu("SEL-FIA-T1")), (cu("SEL-T-02"), smu("SEL-FIA-T1")),
        (cu("SER-T-03"), smu_split), (cu("CK-T-04"), smu("CK-SC-T1"))}       # the blank-SMU bin has none
    assert {(l.subject, l.object) for l in data.du_links} == {
        (cu("SEL-T-01"), iri.ident("du", "dfo", "SEL-DU-101")),
        (cu("SEL-T-02"), iri.ident("du", "dfo", "SEL-DU-102")),
        (cu("SEL-T-02"), iri.ident("du", "dfo", "SEL-DU-103")),
        (cu("SER-T-03"), iri.ident("du", "dfo", "SEL-DU-103")),             # many-to-many: not a roll-up
        (cu("CK-T-04"), iri.ident("du", "dfo", "CK-DU-09"))}
    assert {l.predicate for l in data.du_links} == {"skos:relatedMatch"}
    rows = identity.load_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
    assert rows == list(data.memberships)
    assert {r.predicate for r in rows} == {"gcdfo:conservationUnitOf"}
    assert {r.valid_from for r in rows} == {None}


def _edited(tmp_path, edit, *, schema=True):
    text = DFO_CSV.read_text(encoding="utf-8")
    rows = list(csv.reader(io.StringIO(text)))
    rows = edit(rows) or rows
    out = io.StringIO()
    csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n").writerows(rows)
    path = tmp_path / identity.DFO_SMU_CU_DU_FILE
    path.write_text(out.getvalue(), encoding="utf-8")
    if schema:
        shutil.copy(DFO_DIR / "DataDictionary.schema.yaml", tmp_path / "DataDictionary.schema.yaml")
    return path


def _cell(rows, n, column, value):
    rows[n][rows[0].index(column)] = value


@pytest.mark.parametrize("case,edit,match", [
    ("header", lambda r: _cell(r, 0, "CU_Type", "CU_Status"), "header"),
    ("enum", lambda r: _cell(r, 1, "DFO_Area", "PACIFIC"), "dfo_area_enum"),
    ("duplicate", lambda r: _cell(r, 2, "CU_Full_Index", "SEL-T-01"), "repeats"),
    ("blank-key", lambda r: _cell(r, 2, "CU_Full_Index", ""), "blank"),
    ("whitespace", lambda r: _cell(r, 1, "SMU_Full_Index", "SEL-FIA-T1 "), "whitespace"),
    ("du-number", lambda r: _cell(r, 1, "DU_Number", "110"), "does not match"),
    ("du-count", lambda r: _cell(r, 2, "DU_Name", "Only one name"), "indexes"),
    ("smu-conflict", lambda r: _cell(r, 2, "SMU_Name", "RENAMED SMU"), "stated differently"),
    ("du-conflict", lambda r: _cell(r, 3, "DU_Name", "Another DU 103"), "stated differently"),
    ("smu-name-only", lambda r: _cell(r, 4, "SMU_Name", "ORPHAN NAME"), "SMU_Name without"),
])
def test_read_dfo_refuses_what_it_cannot_state(cfg, tmp_path, case, edit, match):
    path = _edited(tmp_path, edit)
    with pytest.raises(ValueError, match=match):
        identity.read_dfo_smu_cu_du(path, source_version=COMMIT)


def test_read_dfo_needs_its_schema_and_a_version(cfg, tmp_path):
    path = _edited(tmp_path, lambda r: None, schema=False)
    with pytest.raises(FileNotFoundError):
        identity.read_dfo_smu_cu_du(path, source_version=COMMIT)
    with pytest.raises(ValueError, match="source_iri is required"):
        identity.read_dfo_smu_cu_du(DFO_CSV, source_version="2025.11.28")
    dated = identity.read_dfo_smu_cu_du(DFO_CSV, source_version="2025.11.28", source_iri=SOURCE)
    assert {m.source_version for m in dated.memberships} == {"2025.11.28"}
    assert {m.source_iri for m in dated.memberships} == {SOURCE}
    bad_schema = tmp_path / "bad.yaml"
    bad_schema.write_text("slots: {}\nclasses: {CrosswalkRecord: {slots: [CU_Full_Index]}}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="CrosswalkRecord"):
        identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT, schema_path=bad_schema)


def _ingest(vocab, cfg):
    builder = GraphBuilder(vocab, cfg=cfg)
    data = identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
    return builder, identity.ingest_dfo_smu_cu_du(builder, data, corpus_version=CV), data


def test_ingest_dfo_is_source_stated_deterministic_and_valid(vocab, cfg):
    b1, summary, data = _ingest(vocab, cfg)
    b2, _, _ = _ingest(vocab, cfg)
    assert b1.nquads() == b2.nquads() and b1.trig() == b2.trig()           # byte-reproducible
    first = b1.nquads()
    identity.ingest_dfo_smu_cu_du(b1, data, corpus_version=CV)
    assert b1.nquads() == first                                            # idempotent
    g = graphs()
    assert set(b1.graphs()) == {g["identity"], g["membership"], g["crosswalk"]}
    assert summary["sha256"] == data.sha256 and len(data.sha256) == 64
    b1.assert_vocab()
    assert_no_vocab_subjects(b1.quads)
    assert review.review_queue(b1.quads) == []                             # nothing awaits review
    assert provenance.terms(cfg).review_status not in {q.predicate.value for q in b1.quads}
    assert validate.validate(b1.quads).conforms
    assert identity.identity_restatements(b1.quads, identity_graph=g["identity"]) == []
    # Labels live only in the identity graph; memberships are live for roll-ups.
    labelled = {q.graph_name.value for q in b1.quads if q.predicate.value == RDFS + "label"}
    assert labelled == {g["identity"]}
    assert live(b1, cu("SEL-T-02"), GCDFO_NS + "conservationUnitOf", smu("SEL-FIA-T1")) == {g["membership"]}
    assert live(b1, cu("SER-T-03"), SKOS + "relatedMatch", iri.ident("du", "dfo", "SEL-DU-103")) == {g["crosswalk"]}
    for forbidden in (SKOS + "broader", GCDFO_NS + "hasConservationUnit", SKOS + "exactMatch"):
        assert forbidden not in {q.predicate.value for q in b1.quads}


def test_ingest_dfo_is_all_or_nothing(cfg, tmp_path):
    partial = tmp_path / "gcdfo-without-smu.ttl"
    partial.write_text((IDFIX / "identity-gcdfo.ttl").read_text(encoding="utf-8").replace(
        "gcdfo:StockManagementUnit a owl:Class", "gcdfo:SomethingElse a owl:Class"), encoding="utf-8")
    builder = GraphBuilder(VocabIndex(_sources(gcdfo=partial), cfg=cfg, offline=True), cfg=cfg)
    builder.add(SDG + "id/stock/test/1", "rdfs:label", L("kept"), graphs()["identity"])
    before = builder.nquads()
    data = identity.read_dfo_smu_cu_du(DFO_CSV, source_version=COMMIT)
    with pytest.raises(UndeclaredIRIError) as err:
        identity.ingest_dfo_smu_cu_du(builder, data, corpus_version=CV)
    assert err.value.iris == [GCDFO_NS + "StockManagementUnit"]
    assert builder.nquads() == before


def test_restatements_that_change_roll_up_counts_are_reported(vocab, cfg):
    """Counting through the shared graphs gives one row per unit; every restatement that would not is named (E1, E10).

    The check detects double counting; it does not prevent it (combine's job).
    """
    b, summary, _ = _ingest(vocab, cfg)
    store = b.to_store()
    query = f"""
        PREFIX gcdfo: <{GCDFO_NS}> PREFIX rdfs: <{RDFS}>
        SELECT ?smu (COUNT(?cu) AS ?n) WHERE {{
          ?cu gcdfo:conservationUnitOf ?smu . ?cu rdfs:label ?label .
        }} GROUP BY ?smu ORDER BY ?smu"""
    def counts(s):
        return [(r["smu"].value, int(r["n"].value)) for r in s.query(query, use_default_graph_as_union=True)]
    expected = counts(store)
    assert expected == sorted([(smu("CK-SC-T1"), 1), (smu("SEL-FIA-T1"), 2), (smu("SEL/SER-NC-T1"), 1)])
    # A dataset graph that only refers to the nodes (here: an observation) adds nothing to the counts.
    obs_graph = iri.named_graph("some-dataset", "1", "cube")
    store.add(ox.Quad(N(SDG + "obs/some-dataset/1/a"), N(SDG + "dataset/some-dataset/1/table/t/column/cu"),
                      N(cu("SEL-T-01")), N(obs_graph)))
    assert counts(store) == expected
    # Restating a label in a dataset graph would double it; the check names the restatement.
    store.add(ox.Quad(N(cu("SEL-T-01")), N(RDFS + "label"), ox.Literal("TEST LAKE A"),
                      N(iri.named_graph("some-dataset", "1", "identity"))))
    assert counts(store) != expected
    dg = iri.named_graph("some-dataset", "1", "identity")
    assert identity.identity_restatements(store, identity_graph=summary["graphs"]["identity"]) == [
        (cu("SEL-T-01"), RDFS + "label", dg)]


def test_a_restated_link_or_attribute_is_reported(vocab, cfg):
    b, summary, _ = _ingest(vocab, cfg)
    ig, mg = summary["graphs"]["identity"], summary["graphs"]["membership"]
    p = GCDFO_NS + "conservationUnitOf"
    store = b.to_store()
    query = f"PREFIX gcdfo: <{GCDFO_NS}> SELECT (COUNT(*) AS ?n) WHERE {{ ?cu gcdfo:conservationUnitOf ?smu }}"
    def count():
        return int(next(iter(store.query(query, use_default_graph_as_union=True)))["n"].value)
    n = count()
    assert identity.identity_restatements(store, identity_graph=ig) == []
    # A dataset graph restating a membership the shared graph states doubles the roll-up.
    dg = iri.named_graph("some-dataset", "1", "identity")
    store.add(ox.Quad(N(cu("SEL-T-01")), N(p), N(smu("SEL-FIA-T1")), N(dg)))
    assert count() == n + 1
    assert identity.identity_restatements(store, identity_graph=ig) == [(cu("SEL-T-01"), p, dg)]
    # With no shared membership graph named as home, neither copy is the original.
    assert identity.identity_restatements(store, identity_graph=ig, link_graphs=[]) == sorted(
        [(cu("SEL-T-01"), p, dg), (cu("SEL-T-01"), p, mg)])
    # A source-column attribute restated elsewhere, even with another value, is a restatement.
    cu_type = iri.column("dfo-smu-cu-du", COMMIT, "pacific_salmon_smu_cu_du_x_walk", "CU_Type")
    store.add(ox.Quad(N(cu("SEL-T-02")), N(cu_type), ox.Literal("Something else"), N(dg)))
    assert (cu("SEL-T-02"), cu_type, dg) in identity.identity_restatements(store, identity_graph=ig)
    # A whole copy of the identity graph under a dataset graph is reported quad for quad.
    copy = N(iri.named_graph("dup", "1", "identity"))
    store.extend([ox.Quad(q.subject, q.predicate, q.object, copy)
                  for q in store.quads_for_pattern(None, None, None, N(ig)) if q.subject.value.startswith(SDG + "id/")])
    copied = {(q.subject.value, q.predicate.value) for q in store.quads_for_pattern(None, None, None, copy)}
    reported = {(s, p_) for s, p_, g in identity.identity_restatements(store, identity_graph=ig) if g == copy.value}
    assert reported == copied


def test_dataset_graphs_refer_to_identity_nodes_without_restating_them(vocab, cfg):
    b, summary, _ = _ingest(vocab, cfg)
    dg = iri.named_graph("some-dataset", "1", "identity")
    col = iri.column("some-dataset", "1", "t", "cu")
    b.add(cu("SEL-T-01"), "prov:wasDerivedFrom", col, dg)       # a reference: allowed
    b.add(SDG + "obs/some-dataset/1/a", col, cu("SEL-T-01"), dg)
    assert identity.identity_restatements(b.quads, identity_graph=summary["graphs"]["identity"]) == []
    b.add(cu("SEL-T-01"), "dcterms:identifier", L("SEL-T-01"), dg)
    b.add(cu("SEL-T-01"), "rdf:type", "prov:Entity", dg)
    assert identity.identity_restatements(b.quads, identity_graph=summary["graphs"]["identity"]) == [
        (cu("SEL-T-01"), DCT + "identifier", dg), (cu("SEL-T-01"), STATIC_NS["rdf"] + "type", dg)]


# ==========================================================================
# Positive controls against the real pins
# ==========================================================================

def test_real_vocabularies_declare_every_identity_term(real_vocab):
    used = [GCDFO_NS + "ConservationUnit", GCDFO_NS + "StockManagementUnit"]
    used += [N(k).value for k in identity.MEMBERSHIP_PREDICATES]
    for term in used:
        assert real_vocab.is_guarded(term) and real_vocab.exists(term), term
    assert real_vocab.check(used + [PROBE]) == [PROBE]
    # Why gcdfo:hasConservationUnit is refused for anything but an SMU (review S2),
    # and why smn:populationOf only reaches a DFO CU: the pinned domains and ranges.
    gcdfo_graph = real_vocab.graph_iri("gcdfo")
    store = real_vocab.store
    def values(s, p):
        return {q.object.value for q in store.quads_for_pattern(N(s), N(p), None, N(gcdfo_graph))}
    assert values(GCDFO_NS + "hasConservationUnit", RDFS + "domain") == {GCDFO_NS + "StockManagementUnit"}
    assert values(GCDFO_NS + "conservationUnitOf", RDFS + "domain") == {GCDFO_NS + "ConservationUnit"}
    assert values(SMN_NS + "populationOf", RDFS + "range") == {GCDFO_NS + "ConservationUnit"}
