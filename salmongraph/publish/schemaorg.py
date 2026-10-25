"""Local schema.org dataset metadata from the existing reviewed RDF view.

The compiler's DCAT/DCTERMS/PAV metadata and the legacy DCAT producer supply
the fields below. Values are copied, never derived from IRI paths, observation
rows, source files or the wall clock. Multiple values are retained in canonical
order; language tags, typed literal lexical forms and supplied IRIs survive.
Conflicting release versions and unrecognised/unnamed datasets are refused.

Only literal/IRI coverage is supported. Complex blank-node coverage and
``variableMeasured`` projection are not implemented: this helper does not infer
geometry, date ranges, measure roles, units or scientific relationships.
File distributions require a stated ``dcat:downloadURL``; an access page alone
does not establish a downloadable file.

This is an offline metadata projection, not source-byte verification, a rights
check, scientific acceptance or publication approval. No input store is changed,
ledger applied, pending statement asserted, remote context fetched or upload made.
``write_dataset_jsonld`` validates first, then uses ``io.det.write_json`` for
canonical JSON and atomic replacement of the caller's explicit destination.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyoxigraph as ox

from .. import review
from ..graph import N
from ..io import det

__all__ = ["dataset_jsonld", "write_dataset_jsonld"]


def _objects(store: ox.Store, subject: ox.NamedNode, *predicates: str) -> list[Any]:
    """Union identical stated values across graphs without choosing a graph."""
    return sorted({q.object for p in predicates
                   for q in store.quads_for_pattern(subject, N(p), None, None)},
                  key=det.term_key)


def _literal(term: Any, field: str) -> Any:
    if not isinstance(term, ox.Literal):
        raise ValueError(f"{field} requires a literal")
    if getattr(term, "direction", None) is not None:
        raise ValueError(f"directional literals are unsupported for {field}")
    if term.language:
        return {"@value": term.value, "@language": term.language}
    if term.datatype == N("xsd:string"):
        return term.value
    return {"@value": term.value, "@type": term.datatype.value}


def _text(term: Any, field: str) -> Any:
    value = _literal(term, field)
    if not term.language and term.datatype != N("xsd:string"):
        raise ValueError(f"{field} requires text, not an arbitrary typed literal")
    return value


def _reference(term: Any, field: str) -> dict[str, str]:
    if not isinstance(term, ox.NamedNode):
        raise ValueError(f"{field} requires an IRI; blank/complex nodes are unsupported")
    return {"@id": term.value}


def _value(term: Any, field: str) -> Any:
    return _literal(term, field) if isinstance(term, ox.Literal) else _reference(term, field)


def _put(document: dict[str, Any], field: str, values: list[Any]) -> None:
    # Sort by the projected JSON as well as RDF: callers never inherit store,
    # graph, language or set iteration order, and identical values occur once.
    unique = {det.json_bytes(value): value for value in values}
    ordered = [unique[key] for key in sorted(unique)]
    if ordered:
        document[field] = ordered[0] if len(ordered) == 1 else ordered


def _agent(store: ox.Store, term: Any, field: str) -> dict[str, Any]:
    # The current compiler also permits a publisher name literal. It supplies
    # no Person/Organization type in that case, so this helper invents none.
    if isinstance(term, ox.Literal):
        return {"name": _text(term, field)}
    document: dict[str, Any] = _reference(term, field)
    types = set(_objects(store, term, "rdf:type"))
    _put(document, "@type", [target for source, target in (
        ("foaf:Person", "Person"), ("foaf:Organization", "Organization"),
        ("schema:Person", "Person"), ("schema:Organization", "Organization"))
        if N(source) in types])
    _put(document, "name", [_text(t, field + ".name")
                            for t in _objects(store, term, "foaf:name", "schema:name")])
    return document


def _distribution(store: ox.Store, term: Any) -> dict[str, Any]:
    document: dict[str, Any] = {**_reference(term, "distribution"), "@type": "DataDownload"}
    if N("dcat:Distribution") not in _objects(store, term, "rdf:type"):
        raise ValueError("distribution must be a stated dcat:Distribution in the reviewed view")
    for field, predicates in (("name", ("dcterms:title", "rdfs:label")),
                              ("description", ("dcterms:description",))):
        _put(document, field, [_text(t, "distribution." + field)
                               for t in _objects(store, term, *predicates)])
    for field, predicate in (("contentUrl", "dcat:downloadURL"), ("url", "dcat:accessURL"),
                             ("license", "dcterms:license")):
        _put(document, field, [_reference(t, "distribution." + field)
                               for t in _objects(store, term, predicate)])
    if "contentUrl" not in document:
        raise ValueError("distribution requires a stated downloadURL; access-only distributions are unsupported")
    for field, predicate in (("encodingFormat", "dcat:mediaType"),
                             ("identifier", "dcterms:identifier")):
        _put(document, field, [_value(t, "distribution." + field)
                               for t in _objects(store, term, predicate)])
    return document


def dataset_jsonld(store: ox.Store, dataset_iri: str) -> dict[str, Any]:
    """Project one explicitly identified DCAT dataset from ``review.view_store``.

    ``ValueError`` reports unknown datasets, conflicting release versions and
    unsupported mapped RDF terms. Other datasets in the store are not selected
    by labels, identifiers, current configuration or similarity. A usable stated
    title is required; optional absent fields remain absent. A dataset's IRI is
    its JSON-LD ``@id``, never a fabricated DOI, landing page or source version.
    """
    if not isinstance(store, ox.Store):
        raise ValueError("store must be a pyoxigraph Store")
    if not isinstance(dataset_iri, str) or not dataset_iri:
        raise ValueError("dataset_iri must be an absolute IRI string")
    dataset = ox.NamedNode(dataset_iri)
    viewed = review.view_store(store, "reviewed")
    if N("dcat:Dataset") not in _objects(viewed, dataset, "rdf:type"):
        raise ValueError("unknown dataset: no stated dcat:Dataset in the reviewed view")
    names = _objects(viewed, dataset, "dcterms:title")
    if not names or any(not isinstance(t, ox.Literal) or not t.value.strip() for t in names):
        raise ValueError("dataset requires a nonempty stated dcterms:title")
    versions = _objects(viewed, dataset, "pav:version")
    if len(versions) > 1:
        raise ValueError("ambiguous dataset release: multiple stated pav:version values")

    document: dict[str, Any] = {"@context": "https://schema.org/", "@type": "Dataset",
                                "@id": dataset_iri}
    for field, predicate in (("name", "dcterms:title"), ("description", "dcterms:description"),
                             ("version", "pav:version")):
        _put(document, field, [_text(t, field) for t in _objects(viewed, dataset, predicate)])
    for field, predicate in (("url", "dcat:landingPage"), ("license", "dcterms:license")):
        _put(document, field, [_reference(t, field) for t in _objects(viewed, dataset, predicate)])
    for field, predicate in (("identifier", "dcterms:identifier"),
                             ("temporalCoverage", "dcterms:temporal"),
                             ("spatialCoverage", "dcterms:spatial")):
        _put(document, field, [_value(t, field) for t in _objects(viewed, dataset, predicate)])
    for field in ("creator", "publisher"):
        _put(document, field, [_agent(viewed, t, field)
                               for t in _objects(viewed, dataset, "dcterms:" + field)])
    distributions = [_distribution(viewed, t)
                     for t in _objects(viewed, dataset, "dcat:distribution")]
    if distributions:
        document["distribution"] = sorted(distributions, key=det.json_bytes)
    return document


def write_dataset_jsonld(store: ox.Store, dataset_iri: str, path: Path) -> Path:
    """Validate the full projection, then atomically write canonical local JSON."""
    document = dataset_jsonld(store, dataset_iri)
    return det.write_json(path, document)
