"""Bounded local connected discovery, without admission or semantic inference.

The caller supplies an already admitted, access-appropriate named-graph store.
Only existing RDF slots are read: DCAT datasets/CSVW columns, QB observations,
``qb:concept``, ``sosa:usedProcedure`` and explicitly typed population identities.
An exact shared IRI is a discovery connection, never a pooling recommendation.
No query text, remote endpoint, review decision or write operation is accepted.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Sequence

import pyoxigraph as ox

from . import provenance, review
from .graph import N, RDF_REIFIES
from .serve import sparql_server

__all__ = ["discover", "FAMILIES", "MAX_SCAN_QUADS"]

FAMILIES = ("measurement", "procedure", "population")
MAX_SCAN_QUADS = 50_000
_TYPE = N("rdf:type")
_POPULATION_TYPES = {N(name) for name in ("smn:Population", "smn:Deme", "smn:Stock",
    "gcdfo:ConservationUnit", "gcdfo:StockManagementUnit")}


def _iris(values, label, *, allow_empty=False):
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"discovery: {label} must be a sequence of absolute IRIs")
    if len(values) > 128 or not values and not allow_empty:
        raise ValueError(f"discovery: {label} needs 1..128 absolute IRIs")
    result = set()
    for value in values:
        if not isinstance(value, str) or not value:
            raise ValueError(f"discovery: {label} must contain absolute IRI strings")
        try:
            result.add(ox.NamedNode(value))  # No CURIE expansion or query interpolation.
        except ValueError as exc:
            raise ValueError(f"discovery: {label} must contain absolute IRIs") from exc
    return result


def _term(value):
    kind = value["type"]
    if kind == "uri":
        return ox.NamedNode(value["value"])
    if kind == "bnode":
        return ox.BlankNode(value["value"])
    if kind == "triple":
        t = value["value"]
        return ox.Triple(*(_term(t[key]) for key in ("subject", "predicate", "object")))
    if kind == "literal":
        if "xml:lang" in value:
            return ox.Literal(value["value"], language=value["xml:lang"])
        return ox.Literal(value["value"], datatype=ox.NamedNode(value["datatype"])) if "datatype" in value else ox.Literal(value["value"])
    raise ValueError("discovery: unsupported local RDF result term")


class _Evidence:
    def __init__(self, quads):
        self.objects = defaultdict(set)
        self.graphs = defaultdict(set)
        self.records = defaultdict(set)
        self.subjects = defaultdict(set)
        self.outgoing = defaultdict(set)
        self.record_subjects = defaultdict(set)
        for q in quads:
            self.objects[q.subject, q.predicate].add(q.object)
            self.graphs[q.subject, q.predicate, q.object].add(q.graph_name.value)
            self.subjects[q.predicate, q.object].add(q.subject)
            self.outgoing[q.subject].add((q.predicate, q.object))
            if q.predicate.value == RDF_REIFIES and isinstance(q.object, ox.Triple):
                t = q.object
                self.records[t.subject, t.predicate, t.object].add(q.subject)
                self.record_subjects[t.subject].add((t.predicate, t.object))
        # Use the existing effective review rules, including their criticality
        # floor. This module neither reimplements nor changes those rules.
        self.pending = {N(row.target) for row in review.review_queue(quads)}

    def get(self, node, predicate):
        return self.objects[node, N(predicate)]

    def edge(self, subject, predicate, obj):
        records = sorted(self.records[subject, predicate, obj], key=str)
        status = provenance.terms().review_status
        targets = [*records, subject] if self.objects[subject, N(status)] else records
        recorded = sorted({provenance.token_of(v.value) or v.value
            for record in targets for v in self.objects[record, N(status)]
            if isinstance(v, ox.NamedNode)})
        live_graphs = sorted(self.graphs[subject, predicate, obj])
        pending = any(r in self.pending for r in targets)
        if pending:
            authority = "awaiting_review"
        elif "humanAccepted" in recorded:
            authority = "human_accepted"
        elif "agentAccepted" in recorded:
            authority = "agent_accepted"
        elif any(self.get(r, "dcterms:source") for r in records):
            authority = "source_stated"
        else:
            authority = "unmarked"  # No mark is not proof of a source or person.
        evidence = {str(v) for node in [subject, *records]
                    for p in ("dcterms:source", "prov:wasDerivedFrom", "dcterms:description")
                    for v in self.get(node, p)}
        # Text evidence is stored as prov:Entity / prov:value blank nodes.
        for node in [subject, *records]:
            for resource in self.get(node, "prov:wasDerivedFrom"):
                evidence.update(str(v) for v in self.get(resource, "prov:value"))
        return {"subject": subject.value, "predicate": predicate.value, "object": obj.value,
            "graphs": live_graphs or sorted({g for r in records
                for g in self.graphs[r, N(RDF_REIFIES), ox.Triple(subject, predicate, obj)]}),
            "asserted": bool(live_graphs), "authority": authority,
            "recorded_review_status": recorded, "records": [r.value for r in records],
            "evidence": sorted(evidence),
            "units": sorted(str(v) for v in self.get(subject, "qudt:unit")),
            "scope": {p: sorted(str(v) for v in self.get(subject, p)) for p in
                ("dcterms:spatial", "dcterms:temporal", "sssom:mapping_justification")
                if self.get(subject, p)}}

    def source(self, dataset):
        return {"iri": dataset.value,
            "versions": sorted(v.value for v in self.get(dataset, "pav:version")
                               if isinstance(v, ox.Literal)),
            "sources": sorted(str(v) for p in ("dcterms:source", "prov:wasDerivedFrom")
                              for v in self.get(dataset, p)),
            "graphs": sorted({g for (s, _, _), names in self.graphs.items()
                              if s == dataset for g in names})}

    def facts(self):
        """Dataset membership comes from actual structural edges, never IRI prefixes."""
        datasets = sorted({s for (s, p), objects in self.objects.items()
                           if p == _TYPE and N("dcat:Dataset") in objects}, key=str)
        for dataset in datasets:
            # A dataset's explicit hasPart closure includes QB subdatasets.
            members, todo = {dataset: []}, [dataset]
            while todo:
                parent = todo.pop()
                for child in sorted(self.get(parent, "dcterms:hasPart"), key=str):
                    if child not in members:
                        members[child] = [*members[parent], self.edge(parent, N("dcterms:hasPart"), child)]
                        todo.append(child)
            columns, observations = {}, {}
            for table in sorted(members, key=str):
                for schema in sorted(self.get(table, "csvw:tableSchema"), key=str):
                    for col in sorted(self.get(schema, "csvw:column"), key=str):
                        if isinstance(col, ox.NamedNode):
                            columns.setdefault(col, [*members[table],
                                self.edge(table, N("csvw:tableSchema"), schema),
                                self.edge(schema, N("csvw:column"), col)])
                for obs in sorted(self.subjects[N("qb:dataSet"), table], key=str):
                    if isinstance(obs, ox.NamedNode):
                        observations.setdefault(obs, [*members[table], self.edge(obs, N("qb:dataSet"), table)])
            anchors = {**columns, **observations}
            for family, predicate, subjects in (("measurement", N("qb:concept"), columns),
                    ("procedure", N("sosa:usedProcedure"), anchors)):
                for subject in subjects:
                    objects = set(self.objects[subject, predicate])
                    objects.update(o for p, o in self.record_subjects[subject]
                                   if p == predicate and self.records[subject, p, o] & self.pending)
                    for obj in objects:
                        if isinstance(obj, ox.NamedNode):
                            yield dataset, family, obj, {**self.edge(subject, predicate, obj),
                                "membership": anchors[subject]}
            # The compiler emits dimension-column predicates on observations.
            # Only explicit population/stock/stratum types qualify their targets;
            # other IRI-valued dimensions and labels do not become populations.
            for subject in observations:
                possible = self.outgoing[subject] | self.record_subjects[subject]
                for predicate, obj in possible:
                    population_slot = (predicate == N("sosa:hasFeatureOfInterest") or
                        bool(self.get(predicate, "rdf:type") & {N("qb:DimensionProperty"), N("qb:AttributeProperty")}))
                    live = bool(self.graphs[subject, predicate, obj])
                    pending = bool(self.records[subject, predicate, obj] & self.pending)
                    if population_slot and (live or pending) and isinstance(obj, ox.NamedNode) and self.get(obj, "rdf:type") & _POPULATION_TYPES:
                        yield dataset, "population", obj, {**self.edge(subject, predicate, obj),
                            "membership": observations[subject],
                            "identity_types": sorted(v.value for v in self.get(obj, "rdf:type") & _POPULATION_TYPES)}


def discover(store_dir: Path, *, project_datasets: Sequence[str], families: Sequence[str] = FAMILIES,
             graphs: Sequence[str] | None = None, include_pending: bool = False,
             limit: int = 50) -> dict:
    """Find OTHER datasets sharing an exact meaning, procedure or population IRI.

    Results expose the actual assertion graphs, reifiers, recorded/effective
    review class and available source/version/evidence. ``include_pending`` adds
    separately labelled suggestions; it never asserts their triples. The fixed
    scan and result bounds are explicit, with limit+1 ``has_more`` evidence. If
    the scan is incomplete no semantic paths are returned from partial evidence.
    The store is opened only by the existing local reviewed-view query engine.
    The caller must freshly enforce access and dataset/project binding; this
    offline function is not an authorization or admission service.
    """
    projects = _iris(project_datasets, "project_datasets")
    selected = None if graphs is None else _iris(graphs, "graphs", allow_empty=True)
    if isinstance(families, (str, bytes)) or not isinstance(families, Sequence) or not families or any(f not in FAMILIES for f in families):
        raise ValueError(f"discovery: families must be a nonempty subset of {FAMILIES}")
    if type(limit) is not int or not 1 <= limit <= 100 or type(include_pending) is not bool:
        raise ValueError("discovery: limit must be 1..100 and include_pending must be boolean")
    graph_filter = "" if selected is None else "VALUES ?g { " + " ".join(str(g) for g in sorted(selected, key=str)) + " }"
    result = sparql_server.query(store_dir, f"""
        SELECT ?g ?s ?p ?o WHERE {{ {graph_filter} GRAPH ?g {{ ?s ?p ?o }} }}
        ORDER BY ?g ?s ?p ?o LIMIT {MAX_SCAN_QUADS + 1}
    """, view="reviewed")
    rows = result["results"]["bindings"]
    truncated = len(rows) > MAX_SCAN_QUADS
    response = {"paths": [], "limit": limit, "has_more": truncated,
        "scan_limit": MAX_SCAN_QUADS, "scanned_quads": min(len(rows), MAX_SCAN_QUADS),
        "scan_truncated": truncated, "view": "reviewed",
        "families": sorted(set(families)), "include_pending": include_pending,
        "graphs": None if selected is None else sorted(g.value for g in selected),
        "scope": "Exact IRI discovery only; no scientific compatibility, admission or publication inferred."}
    if truncated:
        return response
    quads = [ox.Quad(*(_term(row[k]) for k in ("s", "p", "o", "g"))) for row in rows]
    evidence = _Evidence(quads)
    facts = sorted(evidence.facts(), key=lambda row: (str(row[0]), row[1], str(row[2]), row[3]["subject"], row[3]["predicate"]))
    candidates = defaultdict(list)
    for dataset, family, obj, edge in facts:
        if dataset not in projects and family in families:
            candidates[family, obj].append((dataset, edge))
    seen = set()
    for dataset, family, obj, edge in facts:
        if dataset not in projects or family not in families:
            continue
        for other, candidate in candidates[family, obj]:
            pending = not edge["asserted"] or not candidate["asserted"]
            if pending and not include_pending:
                continue
            key = (dataset, family, obj, edge["subject"], other, candidate["subject"], edge["predicate"], candidate["predicate"])
            if key in seen:
                continue
            seen.add(key)
            response["paths"].append({"project_dataset": dataset.value, "dataset": other.value,
                "family": family, "shared_iri": obj.value, "match": "exact_iri",
                "path_state": "awaiting_review" if pending else "asserted",
                "project": edge, "candidate": candidate,
                "project_source": evidence.source(dataset), "candidate_source": evidence.source(other)})
            if len(response["paths"]) > limit:
                response["has_more"] = True
                response["paths"] = response["paths"][:limit]
                return response
    return response
