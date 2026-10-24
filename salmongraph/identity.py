"""Identity layers: authority nodes, published membership, crosswalks, selection sets.

The identity model of architecture.md section 8 (ADR-0001 D5). Four layers,
never collapsed into one hierarchy:

1. **Authority nodes** (:func:`authority_node`) -- one per unit per authority,
   ``iri.ident(kind, authority, local_id)``, with the source's label verbatim,
   its key, species (NCBITaxon), region where the source states it, and
   ``dcterms:source``. Never merged. **Minted once, in the shared identity
   graph** (``iri.corpus_graph("identity", cv)``): a dataset graph refers to
   the node by IRI and does not restate its label, key or type, so a query
   over the union of graphs counts each node once (design review E1, E10).
   :func:`identity_restatements` finds restatements.
2. **Published membership** (:func:`add_membership`) -- roll-ups a source
   publishes, each reified at ``iri.membership(source, version, key)`` with
   ``dcterms:source``, ``prov:wasDerivedFrom``, ``pav:version`` and
   ``sssom:mapping_justification``, and asserted, so roll-up queries work.
   The predicate is one of :data:`MEMBERSHIP_PREDICATES`, whose domains and
   ranges fit: ``gcdfo:conservationUnitOf`` (CU to SMU), ``smn:populationOf``
   (population to DFO CU) and ``smn:demeOf``. Never ``skos:broader`` (it
   chains with ``skos:broadMatch`` crosswalks into one transitive hierarchy,
   review S5) and never ``gcdfo:hasConservationUnit``, whose domain is
   ``gcdfo:StockManagementUnit`` (review S2). Validity
   (``schema:validFrom`` / ``schema:validThrough``) is written only when the
   source states it; a dated snapshot is a version, not a validity period.
   Membership is never inferred transitively.
3. **Crosswalks** (:func:`add_crosswalk`) -- mapping assertions between the
   nodes of different authorities, reified at ``iri.xwalk(mapping_set, key)``
   where ``key`` is ``iri.stable_key`` of the content (review E6), with
   ``sssom:mapping_justification`` (a ``semapv:`` IRI) and evidence.
   ``skos:exactMatch`` (transitive) only when a source publishes the
   equivalence (review S5). A published crosswalk cites its source and is
   asserted. An agent-made one is always critical, so it is a statement-only
   reifier awaiting review (review S4): never a live triple in any graph
   until a person accepts it. Its justification is
   ``semapv:AgentBasedMatching``; ``semapv:UnspecifiedMatching`` is refused
   for a known process.
4. **Selection sets** (:func:`selection_set`) -- named, versioned sets for one
   analysis, ``iri.selection(name, version)``: a ``prov:Collection`` with
   ``prov:hadMember`` per included unit; an exclusion is ``<set>
   corp:excludes <unit>`` (no PROV, DCAT, SKOS, SSSOM or schema.org term
   says "deliberately not a member"; INTERFACES.md 6.4). Each inclusion and
   exclusion is reified, with its rationale as ``skos:scopeNote``.
   Agent-proposed entries are critical, so statement-only until reviewed.

Statements a source makes are **source-stated**: their reifiers carry the
source, no D6 marks and no review status, and the reviewed view keeps them.
Statements an agent makes carry the D6 marks of ``provenance.mark_statement``.

Rules this module enforces before it changes a builder (each call is all or
nothing): nothing is minted under ``https://w3id.org/smn/`` (the instance base
is its own root), and the graphs are the shared corpus graphs. Every write
then passes one gate (``_commit``) that reads all quads already in the
builder, whoever wrote them, and refuses:

* a subject in the smn, gcdfo or PSC namespace, and any smn, gcdfo or PSC IRI
  it would write (types, predicates, evidence, sources) that the pins of the
  builder's ``VocabIndex`` do not declare;
* asserting an SPO that a reifier states awaiting review (RDF 1.2
  ``rdf:reifies`` or a legacy RDF 1.1 ``rdf:Statement``, with its review mark
  under any profile base), in either call order, and recording a pending
  statement beside a live one. Forms one RDFS/OWL step apart count: the
  symmetric ``closeMatch``/``exactMatch``/``relatedMatch``, inverse pairs
  (``broadMatch``/``narrowMatch`` and every ``owl:inverseOf`` the pins
  declare) and ``exactMatch`` as a sub-property of ``closeMatch``. Chains of
  ``exactMatch`` are not followed; ``validate`` remains the backstop;
* a legacy statement awaiting review without exactly one subject, predicate
  and object (it fails closed);
* a reifier that would reify a second statement, and an identity node that
  would carry a second label, source or key;
* marking a target twice, or making one both source-stated and agent-marked.

The first published identity source is the DFO SMU-CU-DU crosswalk
(``pacific_salmon_smu_cu_du_x_walk.csv`` with ``DataDictionary.schema.yaml``,
GitHub ``dfo-pacific-science/Salmon-SMU-CU-DU-Crosswalk``):
:func:`read_dfo_smu_cu_du` parses and checks it, :func:`ingest_dfo_smu_cu_du`
writes it. Its DU cell pairs a CU with one or more DUs, and several DUs pair
with more than one CU, so the file publishes an association, not a roll-up:
the pairs are written as published ``skos:relatedMatch`` crosswalk rows, not
as membership. Later sources: PSC Fraser production stock definitions, NOAA
ESU/DPS lists, ADF&G stock lists, PSC CTC registers.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as _dt
import hashlib
import io
import re
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence

import pyoxigraph as ox

from . import config as _config
from . import iri as _iri
from . import provenance
from .graph import RDF_REIFIES, GraphBuilder, L, N

if TYPE_CHECKING:  # pragma: no cover
    from .vocab import VocabIndex

__all__ = [
    "MembershipRule", "MEMBERSHIP_PREDICATES", "CROSSWALK_PREDICATES", "PUBLISHED_ONLY_PREDICATES",
    "AGENT_JUSTIFICATION", "SOURCE_UNSTATED_JUSTIFICATION", "SEMAPV_JUSTIFICATIONS",
    "IN_TAXON", "DFO_SMU_CU_DU_REPO", "DFO_SMU_CU_DU_FILE", "DFO_SMU_CU_DU_COLUMNS",
    "DFO_SPECIES_TAXA", "IdentityNode", "MembershipRow", "CrosswalkRow", "DfoSmuCuDu",
    "authority_node", "read_dfo_smu_cu_du", "load_dfo_smu_cu_du", "ingest_dfo_smu_cu_du",
    "add_membership", "add_crosswalk", "selection_set", "identity_restatements",
]

# --------------------------------------------------------------------------
# Predicates and justifications
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class MembershipRule:
    """Which member and group nodes a membership predicate may link.

    ``member_kinds`` / ``group_kinds`` are ``iri.ident`` kinds;
    ``*_authorities`` (None = any) are ``iri.ident`` authorities. The kinds
    and authorities stand in for the predicate's ``rdfs:domain`` and
    ``rdfs:range`` at the pins, so a store with RDFS inference never types a
    population, site or observation as something it is not.
    """

    member_kinds: frozenset[str]
    group_kinds: frozenset[str]
    member_authorities: frozenset[str] | None
    group_authorities: frozenset[str] | None
    note: str


#: Membership predicates (member -> group) and their domain/range fit.
MEMBERSHIP_PREDICATES: Mapping[str, MembershipRule] = {
    "gcdfo:conservationUnitOf": MembershipRule(
        frozenset({"cu"}), frozenset({"smu"}), frozenset({"dfo"}), frozenset({"dfo"}),
        "gcdfo: domain gcdfo:ConservationUnit, range gcdfo:StockManagementUnit; DFO's own units only."),
    "smn:populationOf": MembershipRule(
        frozenset({"population"}), frozenset({"cu"}), None, frozenset({"dfo"}),
        "smn: domain smn:Population, range smn:ReportingOrManagementStratum; gcdfo restates the "
        "range as gcdfo:ConservationUnit, so the group must be a DFO CU."),
    "smn:demeOf": MembershipRule(
        frozenset({"deme"}), frozenset({"population"}), None, None,
        "smn: domain smn:Deme, range smn:Population."),
}

#: Crosswalk predicates. ``skos:exactMatch`` is in :data:`PUBLISHED_ONLY_PREDICATES`.
CROSSWALK_PREDICATES = ("skos:exactMatch", "skos:closeMatch", "skos:broadMatch",
                        "skos:narrowMatch", "skos:relatedMatch")
#: Only a published source may state these (transitive equivalence; review S5).
PUBLISHED_ONLY_PREDICATES = frozenset({"skos:exactMatch"})

#: Predicates that would rebuild a merged hierarchy or misuse a domain; refused everywhere here.
_REFUSED_LINKS = ("skos:broader", "skos:narrower", "skos:broaderTransitive", "skos:narrowerTransitive",
                  "skos:related", "owl:sameAs", "gcdfo:hasConservationUnit", "smn:hasPopulation",
                  "smn:hasDeme")

_SEMAPV = _config.STATIC_NS["semapv"]
#: The justification of every agent-made mapping (metasalmonpy 943fe1f accepts it).
AGENT_JUSTIFICATION = _SEMAPV + "AgentBasedMatching"
#: For a published statement whose source does not say how it was established.
SOURCE_UNSTATED_JUSTIFICATION = _SEMAPV + "UnspecifiedMatching"
#: The SEMAPV justifications metasalmonpy's SSSOM writer accepts.
SEMAPV_JUSTIFICATIONS = frozenset(_SEMAPV + name for name in (
    "AgentBasedMatching", "MappingReview", "ManualMappingCuration", "LogicalReasoning",
    "LexicalMatching", "CompositeMatching", "UnspecifiedMatching",
    "SemanticSimilarityThresholdMatching", "LexicalSimilarityThresholdMatching", "MappingChaining",
    "MappingInversion", "StructuralMatching", "InstanceBasedMatching",
    "BackgroundKnowledgeBasedMatching"))

#: OBO Relation Ontology "in taxon": unit -> NCBITaxon species. smn and gcdfo
#: have no unit-to-species property, and ``smn:observedTaxonSpecies`` has
#: domain ``sosa:Observation``.
IN_TAXON = _config.STATIC_NS["obo"] + "RO_0002162"
_NCBI_TAXON = re.compile(r"^http://purl\.obolibrary\.org/obo/NCBITaxon_[1-9][0-9]*$")

# --------------------------------------------------------------------------
# The DFO SMU-CU-DU crosswalk
# --------------------------------------------------------------------------

DFO_SMU_CU_DU_REPO = "https://github.com/dfo-pacific-science/Salmon-SMU-CU-DU-Crosswalk"
DFO_SMU_CU_DU_FILE = "pacific_salmon_smu_cu_du_x_walk.csv"
#: The published header, in file order (DataDictionary.schema.yaml ``CrosswalkRecord``).
DFO_SMU_CU_DU_COLUMNS = ("DFO_Area", "Species_Name", "SMU_Name", "SMU_Full_Index",
                         "SMU_Life_History_Type", "CU_Name", "CU_Common_Name", "CU_Full_Index",
                         "CU_Life_History_Type", "CU_Type", "DU_Name", "DU_Number", "DU_Full_Index",
                         "DU_Acronym")
#: ``Species_Name`` values (the schema's ``species_enum``) -> NCBI Taxonomy species.
DFO_SPECIES_TAXA: Mapping[str, str] = {
    "Chinook": _config.STATIC_NS["obo"] + "NCBITaxon_74940",   # Oncorhynchus tshawytscha
    "Chum": _config.STATIC_NS["obo"] + "NCBITaxon_8018",       # Oncorhynchus keta
    "Coho": _config.STATIC_NS["obo"] + "NCBITaxon_8019",       # Oncorhynchus kisutch
    "Pink": _config.STATIC_NS["obo"] + "NCBITaxon_8017",       # Oncorhynchus gorbuscha
    "Sockeye": _config.STATIC_NS["obo"] + "NCBITaxon_8023",    # Oncorhynchus nerka
}
_DFO_SLUG = "dfo-smu-cu-du"            # source-local column IRIs: iri.column(_DFO_SLUG, version, ...)
_DFO_TABLE = "pacific_salmon_smu_cu_du_x_walk"
_DFO_MEMBERSHIP = "dfo-smu-cu"         # iri.membership(_DFO_MEMBERSHIP, version, CU_Full_Index)
_DFO_DU_SET = "dfo-cu-du"              # iri.xwalk(_DFO_DU_SET, key)
#: In-cell list separator the file uses (also in its life-history enums).
_LIST_SEP = ";"


# --------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class IdentityNode:
    """One authority node as a source publishes it (arguments of :func:`authority_node`)."""

    iri: str
    kind: str
    authority: str
    local_id: str
    label: str
    source: str
    types: tuple[str, ...] = ()
    species: str | None = None
    region: str | None = None
    identifier: str | None = None
    alt_labels: tuple[str, ...] = ()
    attributes: tuple[tuple[str, str], ...] = ()   # (source-column IRI, verbatim value), sorted


@dataclass(frozen=True)
class MembershipRow:
    """One published membership: ``member`` belongs to ``group`` per ``source`` at ``source_version``."""

    member: str            # identity node IRI (e.g. iri.ident("cu", "dfo", "CK-01"))
    group: str             # identity node IRI (e.g. iri.ident("smu", "dfo", "CK-FIA-01"))
    source: str            # membership source name, kebab (e.g. "dfo-smu-cu")
    source_version: str    # e.g. "2025.11.28" or a git commit
    key: str               # the member's key in the source; becomes the reifier IRI's last segment
    source_iri: str        # where it is published (dcterms:source)
    valid_from: str | None = None    # only when the source states it (YYYY-MM-DD)
    valid_to: str | None = None
    predicate: str | None = None     # a MEMBERSHIP_PREDICATES key; add_membership's predicate= wins
    justification: str | None = None  # semapv IRI the source states; default SOURCE_UNSTATED_JUSTIFICATION
    evidence: tuple[str, ...] = ()   # extra IRIs (prov:wasDerivedFrom) or text (dcterms:description)


@dataclass(frozen=True)
class CrosswalkRow:
    """One published crosswalk row (arguments of :func:`add_crosswalk` with ``published_source``)."""

    subject: str
    predicate: str
    object: str
    mapping_set: str
    published_source: str
    source_version: str
    justification: str
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class DfoSmuCuDu:
    """A parsed, checked DFO SMU-CU-DU crosswalk (:func:`read_dfo_smu_cu_du`)."""

    source_version: str
    source_iri: str
    sha256: str                              # of the CSV bytes read
    rows: int
    columns: tuple[tuple[str, str, str], ...]  # (column IRI, column name, schema description)
    nodes: tuple[IdentityNode, ...]          # sorted by IRI: regions, SMUs, CUs, DUs
    memberships: tuple[MembershipRow, ...]   # CU -> SMU, sorted by member
    du_links: tuple[CrosswalkRow, ...]       # CU skos:relatedMatch DU, sorted
    counts: Mapping[str, int] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Checks shared by every writer
# --------------------------------------------------------------------------

_IRI_RE = re.compile(r"^(https?://|urn:)[^\s<>\"{}|\\^`]+$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def _expand(builder: GraphBuilder, x: object) -> str:
    return N(x, cfg=builder.cfg).value if not isinstance(x, ox.NamedNode) else x.value


def _absolute(x: object, what: str) -> str:
    value = x.value if isinstance(x, ox.NamedNode) else x
    if not isinstance(value, str) or not _IRI_RE.match(value):
        raise ValueError(f"{what} must be an absolute IRI, got {x!r}")
    return value


def _not_under_smn(value: str, what: str) -> str:
    # Binding decision (2026-10-24): the instance base is its own root; the
    # corpus mints nothing under smn, whatever the configured base says.
    if value.startswith(_config.SMN_NS):
        raise _iri.MintError(f"{what} {value!r} is under {_config.SMN_NS}; the corpus mints nothing "
                             "there (configure SALMONGRAPH_BASE as its own root)")
    return value


def _minted(value: str, cfg, what: str) -> str:
    return _not_under_smn(_iri.check_mintable(value, cfg=cfg), what)


def _identity_iri(value: object, cfg, what: str) -> _iri.ParsedIRI:
    text = _absolute(value, what)
    parsed = _iri.parse(text, cfg=cfg)
    if parsed is None or parsed.kind != "id" or set(parsed.parts) != {"kind", "authority", "local"}:
        raise ValueError(f"{what} must be an identity node IRI (iri.ident), got {text!r}")
    try:
        canonical = _iri.ident(parsed.parts["kind"], parsed.parts["authority"], parsed.parts["local"], cfg=cfg)
    except _iri.MintError:
        canonical = None
    if canonical != text:
        raise ValueError(f"{what} {text!r} is not a canonical iri.ident IRI")
    _minted(text, cfg, what)
    return parsed


def _shared_graph(graph: object, cfg, names: Sequence[str], what: str) -> str:
    text = _absolute(graph, f"{what} graph")
    parsed = _iri.parse(text, cfg=cfg)
    if parsed is None or parsed.kind != "corpus_graph" or parsed.parts.get("name") not in names:
        raise ValueError(f"{what} must be written to the shared corpus {' or '.join(names)} graph "
                         f"(iri.corpus_graph), not {text!r}: an identity node is minted once and "
                         "dataset graphs only refer to it")
    if text != _iri.corpus_graph(parsed.parts["name"], parsed.parts["version"], cfg=cfg):
        raise ValueError(f"{text!r} is not a canonical shared graph IRI")
    return text


def _vocab_check(builder: GraphBuilder, iris: Iterable[str]) -> None:
    guarded = sorted({i for i in iris if any(i.startswith(ns) for ns in _config.VOCAB_NAMESPACES.values())})
    if not guarded:
        return
    if builder.vocab is None:
        raise ValueError("this builder has no VocabIndex; the identity layer writes smn/gcdfo IRIs "
                         f"({', '.join(guarded)}) only after checking them at their pins")
    bad = builder.vocab.check(guarded)
    if bad:
        from .vocab import UndeclaredIRIError
        raise UndeclaredIRIError(bad)


def _refuse_link(builder: GraphBuilder, predicate: str, what: str) -> None:
    refused = {_expand(builder, p) for p in _REFUSED_LINKS}
    if predicate in refused:
        raise ValueError(f"{what}: {predicate} is refused (skos:broader-family links chain into one "
                         "transitive hierarchy; gcdfo:hasConservationUnit has domain "
                         "gcdfo:StockManagementUnit; owl:sameAs merges identities)")


def _text_or_iri(items: object, what: str, *, required: bool) -> list[str]:
    values = [items] if isinstance(items, str) else list(items or ())
    values = [str(v).strip() for v in values if str(v).strip()]
    if required and not values:
        raise ValueError(f"{what} is required: the source row, passage, statistics or rule used")
    return values


def _date(value: object, what: str) -> ox.Literal:
    text = value.isoformat() if isinstance(value, _dt.date) else str(value)
    try:
        _dt.date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{what} must be YYYY-MM-DD, got {value!r}") from None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(f"{what} must be YYYY-MM-DD, got {value!r}")
    return L(text, "xsd:date")


def _justification(builder: GraphBuilder, value: object | None, *, agent: bool) -> str:
    j = _expand(builder, value) if value is not None else (
        AGENT_JUSTIFICATION if agent else SOURCE_UNSTATED_JUSTIFICATION)
    if j not in SEMAPV_JUSTIFICATIONS:
        raise ValueError(f"justification must be a SEMAPV IRI, one of {sorted(SEMAPV_JUSTIFICATIONS)}; got {j!r}")
    if agent and j != AGENT_JUSTIFICATION:
        raise ValueError(f"an agent-made link is justified by {AGENT_JUSTIFICATION}, not {j} "
                         "(never UnspecifiedMatching for a known process)")
    if not agent and j == AGENT_JUSTIFICATION:
        raise ValueError("AgentBasedMatching is for agent-made links; a published link cites its "
                         "source's own justification (or UnspecifiedMatching when it states none)")
    return j


# --------------------------------------------------------------------------
# What a builder already states, and the gate every write passes
# --------------------------------------------------------------------------

_RDF = _config.STATIC_NS["rdf"]
_SKOS = _config.STATIC_NS["skos"]
_REIFIES = ox.NamedNode(RDF_REIFIES)
_OWL_INVERSE_OF = ox.NamedNode(_config.STATIC_NS["owl"] + "inverseOf")
#: RDF 1.1 statement parts (Codex's legacy NuSEDS candidates use them).
_LEGACY_PARTS = tuple(ox.NamedNode(_RDF + part) for part in ("subject", "predicate", "object"))
_DCT_SOURCE = ox.NamedNode(_config.STATIC_NS["dcterms"] + "source")
#: What "minted once" compares: one label, one source and one key per identity node.
_MINT_PREDICATES = (ox.NamedNode(_config.STATIC_NS["rdfs"] + "label"), _DCT_SOURCE,
                    ox.NamedNode(_config.STATIC_NS["dcterms"] + "identifier"))
#: SKOS Reference S44: closeMatch, exactMatch and relatedMatch are symmetric.
_SYMMETRIC = frozenset(_SKOS + name for name in ("closeMatch", "exactMatch", "relatedMatch"))
#: SKOS Reference S43: narrowMatch is owl:inverseOf broadMatch. The pins'
#: own owl:inverseOf pairs are added per vocabulary (:func:`_inverses`).
_SKOS_INVERSES = {_SKOS + "broadMatch": frozenset({_SKOS + "narrowMatch"}),
                  _SKOS + "narrowMatch": frozenset({_SKOS + "broadMatch"})}
#: SKOS Reference S42: exactMatch is an rdfs:subPropertyOf closeMatch.
_SUPER = {_SKOS + "exactMatch": _SKOS + "closeMatch"}
_SUB = {sup: sub for sub, sup in _SUPER.items()}
#: Review marks are read under any profile base, not only the current one,
#: so a legacy build marked under an earlier base (for example
#: ``https://w3id.org/salmon-demo-corpus/profile/``) still counts: the gate
#: fails closed on marks it did not write.
_STATUS_LOCAL, _AWAITING_LOCAL = "reviewStatus", "awaitingReview"


def _local(term: ox.Term) -> str | None:
    return re.split(r"[/#]", term.value)[-1] if isinstance(term, ox.NamedNode) else None


@dataclass
class _Index:
    """The statements one builder holds, as the gate reads them (see :func:`_index`)."""

    review_status: ox.NamedNode
    awaiting: ox.NamedNode
    cfg: object
    seen: int = 0
    live: set = field(default_factory=set)       # (s, p, o) asserted in some graph
    reifies: dict = field(default_factory=dict)  # reifier -> {Triple} (RDF 1.2 rdf:reifies)
    legacy: dict = field(default_factory=dict)   # reifier -> {rdf:subject|predicate|object -> {term}}
    status: dict = field(default_factory=dict)   # target -> {review status value, any profile base}
    sourced: set = field(default_factory=set)    # targets with dcterms:source (source-stated)
    pending: dict = field(default_factory=dict)  # (s, p, o) -> {reifier awaiting review}
    malformed: set = field(default_factory=set)  # legacy reifiers awaiting review without one s, p and o
    minted: dict = field(default_factory=dict)   # node -> {label|source|identifier -> {term}} in a shared identity graph
    identity_graphs: dict = field(default_factory=dict)  # graph term -> is a shared identity graph

    def is_status(self, p: ox.NamedNode) -> bool:
        return p == self.review_status or (p.value.endswith(_STATUS_LOCAL) and _local(p) == _STATUS_LOCAL)

    def is_awaiting(self, value: ox.Term) -> bool:
        return value == self.awaiting or (isinstance(value, ox.NamedNode) and value.value.endswith(_AWAITING_LOCAL)
                                          and _local(value) == _AWAITING_LOCAL)

    def in_identity_graph(self, graph: ox.Term) -> bool:
        known = self.identity_graphs.get(graph)
        if known is None:
            known = self.identity_graphs[graph] = _is_shared_identity_graph(graph, self.cfg)
        return known


#: Per builder, read incrementally: a GraphBuilder only appends, and keeps insertion order.
_INDEX: "weakref.WeakKeyDictionary[GraphBuilder, _Index]" = weakref.WeakKeyDictionary()


def _is_shared_identity_graph(graph: object, cfg) -> bool:
    if not isinstance(graph, ox.NamedNode):
        return False
    parsed = _iri.parse(graph.value, cfg=cfg)
    return parsed is not None and parsed.kind == "corpus_graph" and parsed.parts.get("name") == "identity"


def _statements(idx: _Index, reifier: ox.NamedNode) -> list[tuple]:
    out = [(t.subject, t.predicate, t.object) for t in idx.reifies.get(reifier, ())]
    parts = idx.legacy.get(reifier)
    if parts and all(len(parts.get(part, ())) == 1 for part in _LEGACY_PARTS):
        out.append(tuple(next(iter(parts[part])) for part in _LEGACY_PARTS))
    return out


def _index(builder: GraphBuilder) -> _Index:
    """Index ``builder.quads`` (all of them, whoever wrote them: marks loaded from other builds count)."""
    idx = _INDEX.get(builder)
    quads = builder.quads
    if idx is None or len(quads) < idx.seen:
        t = provenance.terms(builder.cfg)
        idx = _INDEX[builder] = _Index(ox.NamedNode(t.review_status), ox.NamedNode(t.values["awaitingReview"]),
                                       builder.cfg)
    touched = set()
    for q in quads[idx.seen:]:
        s, p, o = q.subject, q.predicate, q.object
        idx.live.add((s, p, o))
        if p == _REIFIES:
            if isinstance(o, ox.Triple):
                idx.reifies.setdefault(s, set()).add(o)
                touched.add(s)
        elif idx.is_status(p):
            idx.status.setdefault(s, set()).add(o)
            touched.add(s)
        elif p in _LEGACY_PARTS:
            idx.legacy.setdefault(s, {}).setdefault(p, set()).add(o)
            touched.add(s)
        if p == _DCT_SOURCE:
            idx.sourced.add(s)
        if p in _MINT_PREDICATES and isinstance(s, ox.NamedNode) and idx.in_identity_graph(q.graph_name):
            idx.minted.setdefault(s, {}).setdefault(p, set()).add(o)
    idx.seen = len(quads)
    for r in touched:
        idx.malformed.discard(r)
        if any(idx.is_awaiting(v) for v in idx.status.get(r, ())):
            for spo in _statements(idx, r):
                idx.pending.setdefault(spo, set()).add(r)
            parts = idx.legacy.get(r)
            if parts and not all(len(parts.get(part, ())) == 1 for part in _LEGACY_PARTS):
                idx.malformed.add(r)
    return idx


#: Per VocabIndex: predicate IRI -> the predicates declared its owl:inverseOf (either direction).
_PIN_INVERSES: "weakref.WeakKeyDictionary[VocabIndex, dict[str, frozenset[str]]]" = weakref.WeakKeyDictionary()


def _inverses(builder: GraphBuilder) -> Mapping[str, frozenset[str]]:
    """SKOS S43 plus every ``owl:inverseOf`` pair the builder's pins declare (read once per index).

    Measured 2026-10-24 in the pinned gcdfo and smn: ``gcdfo:conservationUnitOf``
    / ``gcdfo:hasConservationUnit``, ``smn:populationOf`` / ``smn:hasPopulation``
    and ``smn:demeOf`` / ``smn:hasDeme``. Read from the pins, not listed here.
    """
    vocab = builder.vocab
    if vocab is None:
        return _SKOS_INVERSES
    known = _PIN_INVERSES.get(vocab)
    if known is None:
        pairs: dict[str, set[str]] = {p: set(q) for p, q in _SKOS_INVERSES.items()}
        for key in sorted(vocab.pins):
            for quad in vocab.quads(key):
                if (quad.predicate == _OWL_INVERSE_OF and isinstance(quad.subject, ox.NamedNode)
                        and isinstance(quad.object, ox.NamedNode)):
                    a, b = quad.subject.value, quad.object.value
                    pairs.setdefault(a, set()).add(b)
                    pairs.setdefault(b, set()).add(a)
        known = _PIN_INVERSES[vocab] = {p: frozenset(q) for p, q in pairs.items()}
    return known


def _one_step(spo: tuple, inverses: Mapping[str, frozenset[str]], related: Mapping[str, str]) -> set[tuple]:
    s, p, o = spo
    out = {spo}
    if p.value in _SYMMETRIC:
        out.add((o, p, s))
    for q in inverses.get(p.value, ()):
        out.add((o, ox.NamedNode(q), s))
    if p.value in related:
        r = ox.NamedNode(related[p.value])
        out.add((s, r, o))
        if r.value in _SYMMETRIC:
            out.add((o, r, s))
    return out


def _entails(spo: tuple, inverses: Mapping[str, frozenset[str]]) -> set[tuple]:
    """``spo`` and what one RDFS/OWL step entails from it: symmetric, inverse and super-property forms."""
    return _one_step(spo, inverses, _SUPER)


def _entailed_by(spo: tuple, inverses: Mapping[str, frozenset[str]]) -> set[tuple]:
    """The converse of :func:`_entails`: the forms from which one step entails ``spo``."""
    return _one_step(spo, inverses, _SUB)


def _spo_text(spo: tuple) -> str:
    return " ".join(str(term) for term in spo)


def _iris(quads: Iterable[ox.Quad]) -> set[str]:
    out: set[str] = set()

    def walk(term: object) -> None:
        if isinstance(term, ox.NamedNode):
            out.add(term.value)
        elif isinstance(term, ox.Triple):
            walk(term.subject), walk(term.predicate), walk(term.object)

    for q in quads:
        walk(q.subject), walk(q.predicate), walk(q.object), walk(q.graph_name)
    return out


def _subjects(quads: Iterable[ox.Quad]) -> set[str]:
    out: set[str] = set()

    def walk(term: object) -> None:
        if isinstance(term, ox.Triple):
            if isinstance(term.subject, ox.NamedNode):
                out.add(term.subject.value)
            walk(term.subject), walk(term.object)

    for q in quads:
        if isinstance(q.subject, ox.NamedNode):
            out.add(q.subject.value)
        walk(q.object)
    return out


def _record(fields: Mapping[ox.NamedNode, set]) -> tuple[str, str, str]:
    return tuple(" | ".join(sorted(v.value for v in fields.get(p, ()))) for p in _MINT_PREDICATES)


def _commit(builder: GraphBuilder, staged: GraphBuilder, what: str = "this write") -> None:
    """Add ``staged`` to ``builder`` all at once, after the gate (review S4); else change nothing.

    Reads every quad of both builders (so marks loaded from other builds are
    seen, whatever ``builder.marked`` says) and refuses:

    1. a subject in the smn, gcdfo or PSC namespace, and any smn, gcdfo or
       PSC IRI (subject, predicate, object or inside a reified triple) that
       the builder's pins do not declare;
    2. a legacy RDF 1.1 statement awaiting review without exactly one
       ``rdf:subject``, ``rdf:predicate`` and ``rdf:object``: the gate cannot
       tell what it states, so it fails closed;
    3. asserting an SPO when a reifier awaiting review (RDF 1.2 or legacy RDF
       1.1, marked under any profile base) states it or something one
       RDFS/OWL step from it entails: a pending critical assertion is
       asserted only when a review decision accepts it;
    4. a pending statement that a live triple entails in one step;
    5. a reifier that would reify a second, different statement;
    6. an identity node minted with a second label, source or key in a
       shared identity graph (review E10);
    7. marking a target twice, or making one target both source-stated
       (``dcterms:source``) and agent-marked (``corp:reviewStatus``).

    "One step" is the symmetric SKOS mapping predicates (S44), inverse pairs
    (SKOS S43 and every ``owl:inverseOf`` at the pins) and
    ``skos:exactMatch`` ``rdfs:subPropertyOf`` ``skos:closeMatch`` (S42). It
    does not chain: a pending ``a closeMatch c`` beside live ``a exactMatch
    b`` and ``b exactMatch c`` is not refused here.
    """
    vocab_ns = tuple(_config.VOCAB_NAMESPACES.values())
    bad_subjects = sorted(s for s in _subjects(staged.quads) if s.startswith(vocab_ns))
    if bad_subjects:
        raise ValueError(f"{what}: refusing triples whose subject is an smn, gcdfo or PSC IRI: "
                         f"{', '.join(bad_subjects)}")
    _vocab_check(staged, _iris(staged.quads))
    have, new = _index(builder), _index(staged)
    malformed = sorted(r.value for r in have.malformed | new.malformed)
    if malformed:
        raise ValueError(f"{what}: {malformed[0]} awaits review but does not state one rdf:subject, "
                         "rdf:predicate and rdf:object; refusing to write beside a candidate the gate "
                         "cannot read")
    inverses = _inverses(builder)
    if have.pending:
        clashes = sorted({(_spo_text(spo), r.value) for spo in new.live for form in _entails(spo, inverses)
                          for r in have.pending.get(form, ())})
        if clashes:
            spo, _ = clashes[0]
            raise ValueError(f"{what}: refusing to assert {spo}: {', '.join(r for s, r in clashes if s == spo)} "
                             f"states it (or a form it entails) awaiting review ({len(clashes)} such clash(es) "
                             "in all), and a pending critical assertion is asserted only when a review "
                             "decision accepts it; record the decision first, or build without the proposal")
    live = sorted(_spo_text(spo) for spo in new.pending
                  if any(form in have.live or form in new.live for form in _entailed_by(spo, inverses)))
    if live:
        raise ValueError(f"{what}: {live[0]} is already asserted in a graph (or a triple entailing it "
                         "is); a pending proposal must not sit beside a live triple")
    for r in sorted(set(new.reifies) | set(new.legacy), key=str):
        stated = set(_statements(have, r)) | set(_statements(new, r))
        if len(stated) > 1:
            raise ValueError(f"{what}: {r.value} already reifies {sorted(_spo_text(x) for x in stated)}; a "
                             "reifier states one statement (one membership per member key and version)")
    for node in sorted(new.minted, key=str):
        parsed = _iri.parse(node.value, cfg=builder.cfg)
        if parsed is None or parsed.kind != "id":
            continue
        old, add = have.minted.get(node, {}), new.minted[node]
        if any(len(old.get(p, set()) | add.get(p, set())) > 1 for p in _MINT_PREDICATES):
            raise ValueError(f"{node.value} is already minted with (label, source, key) {_record(old)!r}; "
                             f"refusing {_record(add)!r}: an identity node is minted once, by its "
                             "authority's source")
    marked = {N(t) for t in staged.marked} | set(new.status)
    for target in sorted(marked, key=str):
        if target.value in builder.marked or target in have.status:
            status = builder.marked.get(target.value) or sorted(v.value for v in have.status[target])
            raise ValueError(f"{target.value} is already marked ({status}); mark a target once")
        if target in have.sourced or target in have.reifies or target in have.legacy:
            raise ValueError(f"{target.value} is already written as a source-stated statement or node; an "
                             "agent proposal needs an IRI of its own (another source name or version)")
    for target in sorted(new.sourced - marked, key=str):
        if target.value in builder.marked or target in have.status:
            raise ValueError(f"{target.value} is an agent proposal; a source-stated statement or node "
                             "needs an IRI of its own")
    builder.extend(staged.quads)
    builder.marked.update(staged.marked)


def _source_statement(staged: GraphBuilder, reifier: str, s: str, p: str, o: str, *, graph: str,
                      source: str, justification: str, version: str | None, evidence: Sequence[str],
                      assert_triple: bool) -> None:
    """A source-stated statement: reifier with source, version, justification; no D6 marks."""
    staged.reify(reifier, s, p, o, graph, assert_triple=assert_triple)
    staged.add(reifier, "dcterms:source", source, graph)
    staged.add(reifier, "prov:wasDerivedFrom", source, graph)
    staged.add(reifier, "sssom:mapping_justification", justification, graph)
    if version is not None:
        staged.add(reifier, "pav:version", L(str(version)), graph)
    for item in evidence:
        if _IRI_RE.match(item):
            staged.add(reifier, "prov:wasDerivedFrom", item, graph)
        else:
            staged.add(reifier, "dcterms:description", L(item), graph)


# --------------------------------------------------------------------------
# Layer 1: authority nodes
# --------------------------------------------------------------------------

def authority_node(builder: GraphBuilder, kind: str, authority: str, local_id: object, *,
                   graph: str, label: str, source: str, types: Sequence[str] = (),
                   species: str | None = None, region: str | None = None,
                   identifier: str | None = None, alt_labels: Sequence[str] = (),
                   attributes: Sequence[tuple[str, object]] = ()) -> str:
    """Write one authority node (layer 1) into the shared identity graph; returns its IRI.

    Writes ``<node> a prov:Entity`` plus each of ``types`` (smn/gcdfo classes
    are checked at the builder's pins); ``rdfs:label`` = ``label``, the
    source's own name verbatim with no language tag; ``dcterms:identifier`` =
    the source key verbatim (``identifier``, default ``str(local_id)``);
    ``dcterms:source`` = ``source`` (the register or dataset IRI, versioned);
    ``obo:RO_0002162`` (in taxon) = ``species``, an NCBITaxon IRI;
    ``dcterms:spatial`` = ``region``, another identity node (a region the
    source names, typed ``dcterms:Location`` by its own call);
    ``skos:altLabel`` for each of ``alt_labels`` (verbatim); and each
    ``(predicate, value)`` of ``attributes`` as a plain literal, where the
    predicate is a corpus IRI, normally the source column's
    (``iri.column``) so the value stays the source's field.

    ``graph`` must be ``iri.corpus_graph("identity", cv)``: a node is minted
    once, there, and dataset graphs refer to it (review E10). Calling again
    with the same label, source and key is a no-op; a different label,
    source or key for the same node raises, because two sources never share
    a node (ADR-0001 D5): each authority's source mints its own. The check
    is the gate's (``_commit``): it reads every quad in the builder's shared
    identity graphs, including quads added after an earlier call by other
    means (``builder.extend`` of another build), and refuses a node that
    would carry a second label, source or key. Links
    (membership, crosswalk, ``skos:broader``, ``gcdfo:hasConservationUnit``)
    are refused as attributes; use :func:`add_membership` or
    :func:`add_crosswalk`.
    """
    cfg = builder.cfg
    node = _minted(_iri.ident(kind, authority, local_id, cfg=cfg), cfg, "identity node")
    g = _shared_graph(graph, cfg, ("identity",), "an authority node")
    if not isinstance(label, str) or not label.strip():
        raise ValueError(f"{node}: label must be the source's non-empty name")
    src = _absolute(source, "source")
    key = str(identifier) if identifier is not None else str(_iri._scalar(local_id))
    if not key.strip():
        raise ValueError(f"{node}: identifier must be the non-empty source key")
    type_iris = sorted({_expand(builder, t) for t in types})
    taxon = None
    if species is not None:
        taxon = _absolute(_expand(builder, species), "species")
        if not _NCBI_TAXON.match(taxon):
            raise ValueError(f"species must be an NCBITaxon species IRI, got {species!r}")
    region_iri = None
    if region is not None:
        region_iri = _absolute(region, "region")
        if _identity_iri(region_iri, cfg, "region").parts["kind"] != "region":
            raise ValueError(f"region must be an identity node of kind 'region', got {region!r}")
    alts = sorted({str(a) for a in alt_labels if str(a).strip()} - {label})
    attrs = []
    for predicate, value in attributes:
        p = _expand(builder, predicate)
        _refuse_link(builder, p, f"{node} attribute")
        if p in {_expand(builder, k) for k in (*MEMBERSHIP_PREDICATES, *CROSSWALK_PREDICATES)}:
            raise ValueError(f"{node}: {p} is a link; use add_membership or add_crosswalk")
        try:
            _iri.check_mintable(p, cfg=cfg)
        except _iri.MintError:
            raise ValueError(f"{node}: attribute predicate {p!r} must be a corpus IRI (the source "
                             "column, iri.column); vocabulary links have their own arguments") from None
        text = str(_iri._scalar(value)) if value is not None else ""
        if text == "":
            raise ValueError(f"{node}: attribute {p} has no value; skip blank cells")
        attrs.append((p, text))
    staged = GraphBuilder(builder.vocab, cfg=cfg)
    staged.type(node, "prov:Entity", g)
    for t in type_iris:
        staged.type(node, t, g)
    staged.label(node, label, g, lang=None)
    staged.add(node, "dcterms:identifier", L(key), g)
    staged.add(node, "dcterms:source", src, g)
    if taxon is not None:
        staged.add(node, IN_TAXON, taxon, g)
    if region_iri is not None:
        staged.add(node, "dcterms:spatial", region_iri, g)
    for alt in alts:
        staged.label(node, alt, g, lang=None, predicate="skos:altLabel")
    for p, text in sorted(attrs):
        staged.add(node, p, L(text), g)
    _commit(builder, staged, "authority node")
    return node


def identity_restatements(data: "ox.Store | Iterable[ox.Quad]", *, identity_graph: str,
                          link_graphs: Sequence[str] | None = None,
                          cfg: "_config.Config | None" = None) -> list[tuple[str, str, str]]:
    """Statements about identity nodes that restate the identity layer elsewhere (review E1, E10).

    A node is an identity node when ``identity_graph`` gives it an
    ``rdfs:label``. Returns sorted ``(node, predicate, graph)`` for every quad
    whose subject is such a node and that either

    * sits outside ``identity_graph`` and describes the node itself: type,
      labels, key, source, taxon, region, or any other predicate the
      identity graph states about that node (its source-column attributes); or
    * repeats, in another graph, the exact triple a home graph states. The
      home graphs are ``identity_graph`` and then ``link_graphs`` (default:
      the shared ``membership`` and ``crosswalk`` graphs of the same corpus
      version, under ``cfg``); the copy in the first home graph that holds
      it is not reported, and when no home graph holds it every copy is. A
      membership or crosswalk link stated again in a dataset graph is the
      usual case: over the union of graphs it counts twice; or
    * gives the node, inside ``identity_graph`` itself, a second
      ``rdfs:label``, ``dcterms:source`` or ``dcterms:identifier``: the node
      was minted twice (two builds' identity graphs merged), and it is
      reported as ``(node, predicate, identity_graph)``.

    Referring to the node as an object, or recording that a dataset column
    mentions it (``prov:wasDerivedFrom``), is not a restatement. An empty
    list means each statement about a node is made once. This detects
    double counting; it does not prevent it (combine's job, review E1).
    """
    quads = list(data)
    ns = _config.STATIC_NS
    rdfs_label = ns["rdfs"] + "label"
    describing = {ns["rdf"] + "type", rdfs_label, ns["skos"] + "prefLabel", ns["skos"] + "altLabel",
                  ns["dcterms"] + "identifier", ns["dcterms"] + "source", ns["dcterms"] + "spatial",
                  IN_TAXON}
    g = ox.NamedNode(_absolute(identity_graph, "identity_graph"))
    if link_graphs is None:
        parsed = _iri.parse(g.value, cfg=cfg)
        canonical = (parsed is not None and parsed.kind == "corpus_graph" and parsed.parts.get("name") == "identity"
                     and _iri.corpus_graph("identity", parsed.parts["version"], cfg=cfg) == g.value)
        link_graphs = ([_iri.corpus_graph(name, parsed.parts["version"], cfg=cfg)
                        for name in ("membership", "crosswalk")] if canonical else [])
    homes = [g] + [ox.NamedNode(_absolute(x, "link graph")) for x in link_graphs]
    nodes = {q.subject for q in quads if q.graph_name == g and q.predicate.value == rdfs_label}
    stated = {(q.subject, q.predicate) for q in quads if q.graph_name == g and q.subject in nodes}
    where: dict[tuple, set] = {}
    for q in quads:
        if q.subject in nodes:
            where.setdefault((q.subject, q.predicate, q.object), set()).add(q.graph_name)

    def name(graph: object) -> str:
        return graph.value if isinstance(graph, ox.NamedNode) else "(default)"

    out = {(q.subject.value, q.predicate.value, name(q.graph_name)) for q in quads
           if q.subject in nodes and q.graph_name != g
           and (q.predicate.value in describing or (q.subject, q.predicate) in stated)}
    for (s, p, o), graphs_ in where.items():
        if len(graphs_) > 1:
            home = next((h for h in homes if h in graphs_), None)
            out.update((s.value, p.value, name(x)) for x in graphs_ if x != home)
    minted: dict[tuple, set] = {}
    for q in quads:
        if q.graph_name == g and q.subject in nodes and q.predicate in _MINT_PREDICATES:
            minted.setdefault((q.subject, q.predicate), set()).add(q.object)
    out.update((s.value, p.value, g.value) for (s, p), values in minted.items() if len(values) > 1)
    return sorted(out)


# --------------------------------------------------------------------------
# Layer 2: membership
# --------------------------------------------------------------------------

def add_membership(builder: GraphBuilder, row: MembershipRow, *, graph: str,
                   predicate: str | None = None, assert_triple: bool | None = None,
                   justification: str | None = None, agent: str | Sequence[str] | None = None,
                   activity: str | None = None, confidence: str | None = None,
                   evidence: str | Sequence[str] | None = None, date: str | None = None) -> str:
    """Write a membership as a reifier in the shared membership graph (layer 2); returns its IRI.

    The reifier is ``iri.membership(row.source, row.source_version, row.key)``
    and reifies ``row.member <predicate> row.group``. ``predicate`` (default
    ``row.predicate``) must be a :data:`MEMBERSHIP_PREDICATES` key whose
    domain and range fit the two nodes' kinds and authorities;
    ``skos:broader`` and ``gcdfo:hasConservationUnit`` are refused.

    **Published** (no ``agent``): source-stated, so no D6 marks. The reifier
    carries ``dcterms:source`` and ``prov:wasDerivedFrom`` ``row.source_iri``,
    ``pav:version`` ``row.source_version``, ``sssom:mapping_justification``
    (``justification``, else ``row.justification``, else
    :data:`SOURCE_UNSTATED_JUSTIFICATION`: the source does not say how) and
    ``schema:validFrom`` / ``schema:validThrough`` only when the row has
    them. The triple is asserted unless ``assert_triple=False``, and asserting
    it is refused while any reifier in the builder states it awaiting review
    (an agent's proposal, or a legacy ``rdf:Statement`` candidate): a pending
    critical assertion becomes live only through a review decision.

    **Agent-proposed** (``agent`` + ``activity`` + ``confidence`` +
    ``evidence``): membership is critical, so the statement is recorded only
    as a reifier with D6 marks (``provenance.mark_statement``), awaiting
    review, and never asserted (``assert_triple=True`` raises). It is refused
    when its SPO is live, when its reifier is already marked, and when a
    published row already holds that reifier (give the proposal its own
    ``row.source``). The row's ``source_iri`` is evidence the agent read, not
    a claim that the source states the membership.

    Every check reads all quads in ``builder`` (see ``_commit``), so marks
    loaded from other builds are seen.
    """
    cfg = builder.cfg
    g = _shared_graph(graph, cfg, ("membership",), "a membership")
    chosen = predicate if predicate is not None else row.predicate
    if chosen is None:
        raise ValueError("a membership needs a predicate (MEMBERSHIP_PREDICATES); skos:broader is never the default")
    p = _expand(builder, chosen)
    _refuse_link(builder, p, "membership")
    rules = {_expand(builder, k): v for k, v in MEMBERSHIP_PREDICATES.items()}
    if p not in rules:
        raise ValueError(f"membership predicate {p} is not one of {sorted(MEMBERSHIP_PREDICATES)}; "
                         "a link with no fitting predicate is a gap, not a skos:broader")
    rule = rules[p]
    member = _identity_iri(row.member, cfg, "member")
    group = _identity_iri(row.group, cfg, "group")
    if row.member == row.group:
        raise ValueError("a unit is not a member of itself")
    for parsed, kinds, auths, what in ((member, rule.member_kinds, rule.member_authorities, "member"),
                                       (group, rule.group_kinds, rule.group_authorities, "group")):
        if parsed.parts["kind"] not in kinds or (auths is not None and parsed.parts["authority"] not in auths):
            raise ValueError(f"{p} needs a {what} of kind {sorted(kinds)}"
                             f"{'' if auths is None else ' and authority ' + str(sorted(auths))}; got "
                             f"{parsed.iri} ({rule.note})")
    reifier = _minted(_iri.membership(row.source, row.source_version, row.key, cfg=cfg), cfg, "membership")
    src = _absolute(row.source_iri, "source_iri")
    if assert_triple is not None and not isinstance(assert_triple, bool):
        raise ValueError("assert_triple must be None, True or False")
    staged = GraphBuilder(builder.vocab, cfg=cfg)
    if agent is None:
        if any(v is not None for v in (activity, confidence, date)):
            raise ValueError("activity, confidence and date mark an agent-proposed membership; pass agent too")
        j = _justification(builder, justification if justification is not None else row.justification,
                           agent=False)
        extra = list(row.evidence) + _text_or_iri(evidence, "evidence", required=False)
        dates = [(pred, _date(v, pred)) for pred, v in (("schema:validFrom", row.valid_from),
                                                         ("schema:validThrough", row.valid_to)) if v is not None]
        _source_statement(staged, reifier, row.member, p, row.group, graph=g, source=src, justification=j,
                          version=row.source_version, evidence=extra, assert_triple=assert_triple is not False)
        for pred, lit in dates:
            staged.add(reifier, pred, lit, g)
    else:
        if None in (activity, confidence) or not _text_or_iri(evidence, "evidence", required=True):
            raise ValueError("an agent-proposed membership needs agent, activity, confidence and evidence")
        if row.valid_from is not None or row.valid_to is not None:
            raise ValueError("validity is written only when a source states it; an agent proposal has none")
        j = _justification(builder, justification, agent=True)
        if assert_triple is True:
            raise ValueError("an agent-proposed membership is critical and awaits review; it is never asserted")
        items = _text_or_iri(evidence, "evidence", required=True) + [src]
        provenance.mark_statement(staged, reifier, row.member, p, row.group, graph=g, agent=agent,
                                  activity=activity, evidence=items, confidence=confidence,
                                  criticality=provenance.criticality_of("membership"),
                                  assert_triple=False, date=date)
        staged.add(reifier, "sssom:mapping_justification", j, g)
    _commit(builder, staged, "membership")
    return reifier


# --------------------------------------------------------------------------
# Layer 3: crosswalks
# --------------------------------------------------------------------------

def add_crosswalk(builder: GraphBuilder, subject: str, predicate: str, obj: str, *,
                  mapping_set: str, graph: str, justification: str,
                  evidence: str | Sequence[str], confidence_score: float | None = None,
                  published_source: str | None = None, agent: str | Sequence[str] | None = None,
                  activity: str | None = None, confidence: str | None = None,
                  date: str | None = None, source_version: str | None = None) -> str:
    """Write one crosswalk assertion (layer 3) as a reified statement; returns the reifier IRI.

    ``subject`` and ``obj`` are identity nodes of two different authorities;
    ``predicate`` is one of :data:`CROSSWALK_PREDICATES`; ``graph`` is the
    shared crosswalk graph; ``justification`` a SEMAPV IRI;
    ``confidence_score`` is ``sssom:confidence`` in [0, 1]. The reifier is
    ``iri.xwalk(mapping_set, iri.stable_key(subject, predicate, obj))`` for
    an agent proposal (the same proposal keeps its IRI and its review
    decision), plus ``published_source`` and ``source_version`` in the key
    for a published row.

    Exactly one of:

    * ``published_source`` (a published crosswalk): source-stated, no D6
      marks; the reifier cites the source (``dcterms:source``,
      ``prov:wasDerivedFrom``), its ``source_version`` (``pav:version``) and
      the evidence (IRIs as ``prov:wasDerivedFrom``, text as
      ``dcterms:description``), and the triple is asserted.
      ``skos:exactMatch`` is allowed only here. Refused while a reifier in
      the builder states the same link awaiting review.
    * ``agent`` + ``activity`` + ``confidence`` (agent-made):
      ``provenance.mark_statement`` with criticality ``critical``, so the
      statement awaits review and is **never asserted**: no live triple in
      any graph, only the reifier. The justification must be
      :data:`AGENT_JUSTIFICATION`. Refused when the link is live.

    Both checks compare forms one RDFS/OWL step apart (see ``_commit``):
    ``closeMatch``, ``exactMatch`` and ``relatedMatch`` are symmetric,
    ``broadMatch`` is the inverse of ``narrowMatch``, and ``exactMatch`` is a
    sub-property of ``closeMatch``, so ``o closeMatch s`` counts as ``s
    closeMatch o`` and a live ``s exactMatch o`` makes ``s closeMatch o``
    live.
    """
    cfg = builder.cfg
    g = _shared_graph(graph, cfg, ("crosswalk",), "a crosswalk")
    p = _expand(builder, predicate)
    _refuse_link(builder, p, "crosswalk")
    allowed = {_expand(builder, k): k for k in CROSSWALK_PREDICATES}
    if p not in allowed:
        raise ValueError(f"crosswalk predicate must be one of {CROSSWALK_PREDICATES}, got {predicate!r}")
    s_parsed = _identity_iri(subject, cfg, "subject")
    o_parsed = _identity_iri(obj, cfg, "object")
    if (s_parsed.parts["kind"], s_parsed.parts["authority"]) == (o_parsed.parts["kind"], o_parsed.parts["authority"]):
        raise ValueError("a crosswalk relates two identity systems (kind or authority differ); two nodes of "
                         "one kind and authority are distinct units, never a mapping")
    if (published_source is None) == (agent is None):
        raise ValueError("give exactly one of published_source (a published crosswalk) or agent "
                         "(an agent-made one, with activity and confidence)")
    if confidence_score is not None:
        score = float(confidence_score)
        if not 0.0 <= score <= 1.0 or score != score:
            raise ValueError(f"confidence_score must be in [0, 1], got {confidence_score!r}")
    items = _text_or_iri(evidence, "evidence", required=True)
    s_iri, o_iri = s_parsed.iri, o_parsed.iri
    staged = GraphBuilder(builder.vocab, cfg=cfg)
    if published_source is not None:
        if any(v is not None for v in (activity, confidence, date)):
            raise ValueError("activity, confidence and date mark an agent-made crosswalk; a published one cites its source")
        src = _absolute(published_source, "published_source")
        j = _justification(builder, justification, agent=False)
        key = _iri.stable_key(s_iri, p, o_iri, src, source_version if source_version is not None else "")
        reifier = _minted(_iri.xwalk(mapping_set, key, cfg=cfg), cfg, "crosswalk")
        _source_statement(staged, reifier, s_iri, p, o_iri, graph=g, source=src, justification=j,
                          version=source_version, evidence=items, assert_triple=True)
    else:
        if allowed[p] in PUBLISHED_ONLY_PREDICATES:
            raise ValueError(f"{allowed[p]} is transitive and reserved for equivalences a source publishes; "
                             "propose skos:closeMatch with the numbers as evidence")
        if activity is None or confidence is None:
            raise ValueError("an agent-made crosswalk needs agent, activity and confidence")
        if source_version is not None:
            raise ValueError("source_version belongs to a published crosswalk")
        j = _justification(builder, justification, agent=True)
        reifier = _minted(_iri.xwalk(mapping_set, _iri.stable_key(s_iri, p, o_iri), cfg=cfg), cfg, "crosswalk")
        provenance.mark_statement(staged, reifier, s_iri, p, o_iri, graph=g, agent=agent, activity=activity,
                                  evidence=items, confidence=confidence,
                                  criticality=provenance.criticality_of("identity-equivalence"),
                                  assert_triple=False, date=date)
        staged.add(reifier, "sssom:mapping_justification", j, g)
    if confidence_score is not None:
        staged.add(reifier, "sssom:confidence", L(float(confidence_score)), g)
    _commit(builder, staged, "crosswalk")
    return reifier


# --------------------------------------------------------------------------
# Layer 4: selection sets
# --------------------------------------------------------------------------

_EXCLUDES_NOTE = ("Provisional corpus profile term (salmongraph). No PROV, DCAT, SKOS, SSSOM or "
                  "schema.org property states that a unit is deliberately not a member of a "
                  "collection; prov:hadMember has no negation. salmongraph/INTERFACES.md 6.4.")


def selection_set(builder: GraphBuilder, name: str, version: str, *, graph: str, label: str,
                  includes: Mapping[str, str], excludes: Mapping[str, str],
                  agent: str | Sequence[str] | None = None, activity: str | None = None,
                  confidence: str | None = None, evidence: str | Sequence[str] | None = None,
                  date: str | None = None, published_source: str | None = None,
                  justification: str | None = None) -> str:
    """Write a selection set (layer 4); returns its IRI, ``iri.selection(name, version)``.

    ``includes`` / ``excludes`` map an identity node IRI to its rationale
    (``skos:scopeNote`` on the entry's reifier,
    ``<set>/include/<key>`` or ``<set>/exclude/<key>``). The set is a
    ``prov:Collection`` with ``rdfs:label`` and ``pav:version``; an
    inclusion is ``<set> prov:hadMember <unit>``, an exclusion
    ``<set> corp:excludes <unit>`` (declared in ``graph`` where used).
    ``graph`` is the shared identity or membership graph.

    Exactly one of ``published_source`` (a set a publication defines:
    entries asserted and cited, no D6 marks, refused while a reifier states
    one of them awaiting review) or ``agent`` + ``activity`` + ``confidence``
    + ``evidence`` (an agent proposal: the set node is marked non-critical,
    and every entry is critical because it changes which units a number
    covers, so entries stay statement-only, awaiting review, each with
    ``sssom:mapping_justification`` :data:`AGENT_JUSTIFICATION`; refused when
    an entry is live or the set IRI is already a published set).
    """
    cfg = builder.cfg
    g = _shared_graph(graph, cfg, ("identity", "membership"), "a selection set")
    the_set = _minted(_iri.selection(name, version, cfg=cfg), cfg, "selection set")
    if not isinstance(label, str) or not label.strip():
        raise ValueError("a selection set needs a label")
    entries = []
    for what, mapping, predicate in (("include", includes, "prov:hadMember"),
                                     ("exclude", excludes, _iri.profile_term("excludes", cfg=cfg))):
        for unit, rationale in sorted(mapping.items()):
            _identity_iri(unit, cfg, f"{what}d unit")
            if not isinstance(rationale, str) or not rationale.strip():
                raise ValueError(f"{unit}: every {what} needs a rationale")
            p = _expand(builder, predicate)
            reifier = _minted(f"{the_set}/{what}/{_iri.stable_key(the_set, p, unit)}", cfg, "selection entry")
            entries.append((what, unit, p, reifier, rationale))
    if not entries:
        raise ValueError("a selection set needs at least one inclusion or exclusion")
    both = set(includes) & set(excludes)
    if both:
        raise ValueError(f"units both included and excluded: {sorted(both)}")
    if (published_source is None) == (agent is None):
        raise ValueError("give exactly one of published_source or agent (with activity, confidence, evidence)")
    staged = GraphBuilder(builder.vocab, cfg=cfg)
    excludes_term = _not_under_smn(_iri.profile_term("excludes", cfg=cfg), "profile term")
    if excludes:
        staged.type(excludes_term, "owl:ObjectProperty", g)
        staged.label(excludes_term, "excludes", g)
        staged.add(excludes_term, "skos:definition", ox.Literal(
            "Relates a selection set to a unit deliberately left out of it, for a stated reason.",
            language="en"), g)
        staged.add(excludes_term, "rdfs:domain", "prov:Collection", g)
        staged.add(excludes_term, "rdfs:isDefinedBy", _iri.check_mintable(cfg.profile_base, cfg=cfg), g)
        staged.add(excludes_term, "skos:editorialNote", ox.Literal(_EXCLUDES_NOTE, language="en"), g)
    staged.type(the_set, "prov:Collection", g)
    staged.label(the_set, label, g)
    staged.add(the_set, "pav:version", L(str(version)), g)
    if published_source is not None:
        if any(v is not None for v in (activity, confidence, date)):
            raise ValueError("activity, confidence and date mark an agent proposal; a published set cites its source")
        src = _absolute(published_source, "published_source")
        j = _justification(builder, justification, agent=False)
        staged.add(the_set, "dcterms:source", src, g)
        for what, unit, p, reifier, rationale in entries:
            _source_statement(staged, reifier, the_set, p, unit, graph=g, source=src, justification=j,
                              version=str(version), evidence=_text_or_iri(evidence, "evidence", required=False),
                              assert_triple=True)
            staged.add(reifier, "skos:scopeNote", ox.Literal(rationale, language="en"), g)
    else:
        if activity is None or confidence is None:
            raise ValueError("an agent-proposed selection set needs agent, activity, confidence and evidence")
        j = _justification(builder, justification, agent=True)
        items = _text_or_iri(evidence, "evidence", required=True)
        provenance.mark_derived(staged, the_set, agent=agent, activity=activity, evidence=items,
                                confidence=confidence, criticality=provenance.criticality_of("label"),
                                graph=g, date=date)
        for what, unit, p, reifier, rationale in entries:
            provenance.mark_statement(staged, reifier, the_set, p, unit, graph=g, agent=agent,
                                      activity=activity, evidence=items + [f"{what}: {rationale}"],
                                      confidence=confidence,
                                      criticality=provenance.criticality_of("membership"),
                                      assert_triple=False, date=date)
            staged.add(reifier, "sssom:mapping_justification", j, g)
            staged.add(reifier, "skos:scopeNote", ox.Literal(rationale, language="en"), g)
    _commit(builder, staged, "selection set")
    return the_set


# --------------------------------------------------------------------------
# The DFO SMU-CU-DU crosswalk
# --------------------------------------------------------------------------

def _schema(schema_path: Path) -> dict:
    import yaml
    data = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("slots"), dict):
        raise ValueError(f"{schema_path.name}: not a LinkML schema with slots")
    record = (data.get("classes") or {}).get("CrosswalkRecord") or {}
    slots = record.get("slots")
    if not isinstance(slots, list) or set(slots) != set(DFO_SMU_CU_DU_COLUMNS) or len(slots) != len(set(slots)):
        raise ValueError(f"{schema_path.name}: CrosswalkRecord slots {slots!r} differ from the columns "
                         f"this reader knows {DFO_SMU_CU_DU_COLUMNS}")
    return data


def _split(cell: str) -> list[str]:
    return [part.strip() for part in cell.split(_LIST_SEP)] if cell else []


def read_dfo_smu_cu_du(path: Path, *, source_version: str, source_iri: str | None = None,
                       schema_path: Path | None = None) -> DfoSmuCuDu:
    """Parse and check the DFO SMU-CU-DU crosswalk CSV; returns nodes, memberships and DU pairs.

    Checks, each a hard failure: the header is exactly
    :data:`DFO_SMU_CU_DU_COLUMNS` and matches the clone's
    ``DataDictionary.schema.yaml`` (``schema_path``, default beside the CSV);
    every enum-ranged cell is a permissible value; ``CU_Full_Index`` (the
    schema's identifier) is present and unique; no key has surrounding
    whitespace; an SMU or DU stated on several rows has the same name and
    attributes on each; and a multi-DU cell (``;``-separated) has as many
    names and numbers as indexes, each number matching its index.

    Produces, IRIs under the current configuration:

    * one node per DFO area (``region``), SMU, CU and DU, labels verbatim;
      CUs typed ``gcdfo:ConservationUnit`` and SMUs
      ``gcdfo:StockManagementUnit`` as DFO publishes them (``CU_Type``, which
      includes bins and deprecated units, is kept verbatim); DUs untyped
      (neither smn nor gcdfo has a designatable-unit class); other non-blank
      cells as source-column attributes;
    * a ``gcdfo:conservationUnitOf`` membership for each CU whose row names
      an SMU (a blank SMU cell states nothing; no validity period: the
      file is a dated snapshot);
    * a published ``skos:relatedMatch`` from the CU to each DU its row lists.

    ``source_version`` is the crosswalk's git commit (40 hex) or dated
    version; ``source_iri`` defaults to the CSV at that commit on GitHub and
    is required for a dated version.
    """
    path = Path(path)
    raw = path.read_bytes()
    version = str(source_version).strip()
    if not version:
        raise ValueError("source_version is required: the crosswalk's commit or dated version")
    if source_iri is None:
        if not _COMMIT_RE.match(version):
            raise ValueError("source_iri is required unless source_version is a 40-hex git commit")
        source_iri = f"{DFO_SMU_CU_DU_REPO}/blob/{version}/{DFO_SMU_CU_DU_FILE}"
    src = _absolute(source_iri, "source_iri")
    schema = _schema(Path(schema_path) if schema_path is not None else path.parent / "DataDictionary.schema.yaml")
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = tuple(reader.fieldnames or ())
    if header != DFO_SMU_CU_DU_COLUMNS:
        raise ValueError(f"{path.name}: header {header!r} differs from {DFO_SMU_CU_DU_COLUMNS!r}")
    rows = list(reader)
    enums = {name: set((spec or {}).get("permissible_values") or {}) for name, spec in
             (schema.get("enums") or {}).items()}
    ranged = {slot: spec["range"] for slot, spec in schema["slots"].items()
              if isinstance(spec, dict) and spec.get("range") in enums}
    for n, row in enumerate(rows, start=2):
        if None in row or any(v is None for v in row.values()):
            raise ValueError(f"{path.name} line {n}: wrong number of cells")
        for slot, enum in ranged.items():
            if row[slot] and row[slot] not in enums[enum]:
                raise ValueError(f"{path.name} line {n}: {slot}={row[slot]!r} is not in {enum}")
        for key in ("CU_Full_Index", "SMU_Full_Index", "DU_Full_Index"):
            # A stray space would mint a different IRI and silently miss joins.
            if row[key] != row[key].strip():
                raise ValueError(f"{path.name} line {n}: {key}={row[key]!r} has surrounding whitespace")
        if not row["CU_Full_Index"]:
            raise ValueError(f"{path.name} line {n}: CU_Full_Index (the identifier) is blank")
        if row["Species_Name"] not in DFO_SPECIES_TAXA:
            raise ValueError(f"{path.name} line {n}: Species_Name={row['Species_Name']!r} has no taxon")
    cus = [row["CU_Full_Index"] for row in rows]
    dupes = sorted({c for c in cus if cus.count(c) > 1})
    if dupes:
        raise ValueError(f"{path.name}: CU_Full_Index is the identifier but repeats: {dupes}")

    descriptions = {slot: str((spec or {}).get("description") or "").strip()
                    for slot, spec in schema["slots"].items()}
    col = {name: _iri.column(_DFO_SLUG, version, _DFO_TABLE, name) for name in DFO_SMU_CU_DU_COLUMNS}

    def node(kind: str, key: str) -> str:
        return _not_under_smn(_iri.ident(kind, "dfo", key), "identity node")

    def attrs(row: Mapping[str, str], names: Sequence[str]) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((col[n], row[n]) for n in names if row[n] != ""))

    specs: dict[str, IdentityNode] = {}

    def put(spec: IdentityNode, line: str) -> None:
        old = specs.get(spec.iri)
        if old is not None and old != spec:
            raise ValueError(f"{path.name}: {spec.kind} {spec.local_id} is stated differently on {line}: "
                             f"{old} vs {spec}")
        specs[spec.iri] = spec

    memberships, links = [], []
    smu_areas: dict[str, set[str]] = {}
    for n, row in enumerate(rows, start=2):
        line = f"line {n}"
        taxon = DFO_SPECIES_TAXA[row["Species_Name"]]
        region = None
        if row["DFO_Area"]:
            region = node("region", row["DFO_Area"])
            put(IdentityNode(region, "region", "dfo", row["DFO_Area"], row["DFO_Area"], src,
                             types=(_config.STATIC_NS["dcterms"] + "Location",)), line)
        if not row["CU_Name"].strip():
            raise ValueError(f"{path.name} {line}: CU {row['CU_Full_Index']} has no CU_Name")
        cu = node("cu", row["CU_Full_Index"])
        put(IdentityNode(cu, "cu", "dfo", row["CU_Full_Index"], row["CU_Name"], src,
                         types=(_config.GCDFO_NS + "ConservationUnit",), species=taxon, region=region,
                         alt_labels=tuple(a for a in (row["CU_Common_Name"],) if a and a != row["CU_Name"]),
                         attributes=attrs(row, ("CU_Life_History_Type", "CU_Type", "Species_Name"))), line)
        if row["SMU_Full_Index"]:
            if not row["SMU_Name"].strip():
                raise ValueError(f"{path.name} {line}: SMU {row['SMU_Full_Index']} has no SMU_Name")
            smu = node("smu", row["SMU_Full_Index"])
            smu_areas.setdefault(smu, set()).add(row["DFO_Area"])
            put(IdentityNode(smu, "smu", "dfo", row["SMU_Full_Index"], row["SMU_Name"], src,
                             types=(_config.GCDFO_NS + "StockManagementUnit",), species=taxon,
                             attributes=attrs(row, ("SMU_Life_History_Type", "Species_Name"))), line)
            memberships.append(MembershipRow(
                cu, smu, _DFO_MEMBERSHIP, version, row["CU_Full_Index"], src,
                predicate="gcdfo:conservationUnitOf",
                evidence=(col["SMU_Full_Index"], f"{DFO_SMU_CU_DU_FILE} row CU_Full_Index="
                          f"{row['CU_Full_Index']}: SMU_Full_Index={row['SMU_Full_Index']}")))
        elif row["SMU_Name"]:
            raise ValueError(f"{path.name} {line}: SMU_Name without SMU_Full_Index")
        indexes, names, numbers = _split(row["DU_Full_Index"]), _split(row["DU_Name"]), _split(row["DU_Number"])
        acronyms = _split(row["DU_Acronym"]) or [""] * len(indexes)
        if not indexes:
            if any(row[k] for k in ("DU_Name", "DU_Number", "DU_Acronym")):
                raise ValueError(f"{path.name} {line}: DU fields without DU_Full_Index")
            continue
        if not (len(indexes) == len(names) == len(numbers) == len(acronyms)) or "" in indexes or "" in names:
            raise ValueError(f"{path.name} {line}: the DU cells list {len(indexes)} indexes, {len(names)} "
                             f"names, {len(numbers)} numbers and {len(acronyms)} acronyms")
        for index, du_name, number, acronym in zip(indexes, names, numbers, acronyms):
            # Positional alignment of a multi-DU cell is checked, not assumed:
            # each number must equal its index's suffix (the index zero-pads:
            # DU_Number 9 is CK-DU-09).
            suffix = re.fullmatch(r"[A-Z]+-DU-([0-9]+)", index)
            if suffix is None or not number.isdigit() or int(suffix.group(1)) != int(number):
                raise ValueError(f"{path.name} {line}: DU_Number {number!r} does not match DU_Full_Index {index!r}")
            du = node("du", index)
            du_row = {"DU_Number": number, "DU_Acronym": acronym, "Species_Name": row["Species_Name"]}
            put(IdentityNode(du, "du", "dfo", index, du_name, src, species=taxon,
                             attributes=attrs(du_row, ("DU_Number", "DU_Acronym", "Species_Name"))), line)
            links.append(CrosswalkRow(
                cu, "skos:relatedMatch", du, _DFO_DU_SET, src, version, SOURCE_UNSTATED_JUSTIFICATION,
                (col["DU_Full_Index"], f"{DFO_SMU_CU_DU_FILE} row CU_Full_Index={row['CU_Full_Index']}: "
                 f"DU_Full_Index={row['DU_Full_Index']}")))
    # "DFO area containing the CU/SMU": an SMU gets its area only when its rows agree.
    for smu, areas in smu_areas.items():
        if len(areas) == 1 and "" not in areas:
            specs[smu] = dataclasses.replace(specs[smu], region=node("region", next(iter(areas))))
    nodes = tuple(sorted(specs.values(), key=lambda s: s.iri))
    counts = {kind: sum(1 for s in nodes if s.kind == kind) for kind in ("region", "smu", "cu", "du")}
    counts.update({"rows": len(rows), "memberships": len(memberships), "du_links": len(links)})
    columns = tuple((col[name], name, descriptions.get(name, "")) for name in DFO_SMU_CU_DU_COLUMNS)
    return DfoSmuCuDu(version, src, hashlib.sha256(raw).hexdigest(), len(rows), columns, nodes,
                      tuple(sorted(memberships, key=lambda m: m.member)),
                      tuple(sorted(links, key=lambda r: (r.subject, r.object))), counts)


def load_dfo_smu_cu_du(path: Path, *, source_version: str, source_iri: str | None = None,
                       schema_path: Path | None = None) -> list[MembershipRow]:
    """The CU -> SMU membership rows of the DFO SMU-CU-DU crosswalk (see :func:`read_dfo_smu_cu_du`).

    Validates the file against the clone's ``DataDictionary.schema.yaml``.
    ``source_version`` is the crosswalk's git commit or dated version. The
    file pairs CUs with DUs many-to-many, so DU pairs are not memberships;
    :func:`read_dfo_smu_cu_du` returns them as crosswalk rows.
    """
    return list(read_dfo_smu_cu_du(path, source_version=source_version, source_iri=source_iri,
                                   schema_path=schema_path).memberships)


#: Per builder: DFO crosswalk source_version -> sha256 of the parse ingested into it.
_INGESTED: "weakref.WeakKeyDictionary[GraphBuilder, dict[str, str]]" = weakref.WeakKeyDictionary()


def ingest_dfo_smu_cu_du(builder: GraphBuilder, data: DfoSmuCuDu, *, corpus_version: str) -> dict:
    """Write a parsed DFO crosswalk into the shared identity, membership and crosswalk graphs.

    Nodes and the source-column declarations go to
    ``corpus_graph("identity", corpus_version)``, CU -> SMU memberships to
    ``membership`` and CU-DU pairs to ``crosswalk``; everything is
    source-stated (no D6 marks, nothing awaits review). Idempotent: ingesting
    the same parse twice changes nothing. Returns counts and the source pin
    (``source_iri``, ``source_version``, ``sha256``) for the caller's
    provenance graph.

    One version is one content: a second ingest into the same builder of a
    parse with the same ``source_version`` and a different ``sha256`` is
    refused. That check remembers this function's own ingests on this
    builder only; across builds the gate still refuses a changed roll-up (a
    membership reifier that would reify a second statement) or a changed
    name or key (a node minted twice), but not a changed attribute or an
    added row, so the caller's provenance graph keeps the ``sha256``.
    """
    cfg = builder.cfg
    ig = _iri.corpus_graph("identity", corpus_version, cfg=cfg)
    mg = _iri.corpus_graph("membership", corpus_version, cfg=cfg)
    xg = _iri.corpus_graph("crosswalk", corpus_version, cfg=cfg)
    ingested = _INGESTED.get(builder, {})
    if ingested.get(data.source_version, data.sha256) != data.sha256:
        raise ValueError(f"DFO SMU-CU-DU {data.source_version} was already ingested here with sha256 "
                         f"{ingested[data.source_version]}; this parse has {data.sha256}: one source_version "
                         "names one file content")
    vocab_iris = {t for s in data.nodes for t in s.types} | {_expand(builder, "gcdfo:conservationUnitOf")}
    _vocab_check(builder, vocab_iris)       # fail before building anything
    staged = GraphBuilder(builder.vocab, cfg=cfg)
    for column, name, description in data.columns:
        _minted(column, cfg, "source column")
        staged.type(column, "rdf:Property", ig)
        staged.type(column, "csvw:Column", ig)
        staged.add(column, "csvw:name", L(name), ig)
        staged.add(column, "dcterms:source", data.source_iri, ig)
        if description:
            staged.add(column, "dcterms:description", L(description), ig)
    for spec in data.nodes:
        made = authority_node(staged, spec.kind, spec.authority, spec.local_id, graph=ig, label=spec.label,
                              source=spec.source, types=spec.types, species=spec.species, region=spec.region,
                              identifier=spec.identifier, alt_labels=spec.alt_labels,
                              attributes=spec.attributes)
        if made != spec.iri:
            raise ValueError(f"configuration changed between reading and ingesting: {made} != {spec.iri}")
    for row in data.memberships:
        add_membership(staged, row, graph=mg)
    for link in data.du_links:
        add_crosswalk(staged, link.subject, link.predicate, link.object, mapping_set=link.mapping_set,
                      graph=xg, justification=link.justification, evidence=link.evidence,
                      published_source=link.published_source, source_version=link.source_version)
    _commit(builder, staged, "DFO SMU-CU-DU ingest")
    _INGESTED.setdefault(builder, {})[data.source_version] = data.sha256
    return {"source_iri": data.source_iri, "source_version": data.source_version, "sha256": data.sha256,
            "graphs": {"identity": ig, "membership": mg, "crosswalk": xg}, "counts": dict(data.counts),
            "quads": len(staged)}
