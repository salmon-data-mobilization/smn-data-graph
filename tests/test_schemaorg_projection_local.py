"""Synthetic local dataset metadata projection; no source builds or publication."""
from __future__ import annotations

import json
import random
import socket

import pyoxigraph as ox
import pytest

from salmongraph import config, iri, provenance, review
from salmongraph.graph import GraphBuilder, L, N
from salmongraph.io import det
from salmongraph.publish import schemaorg

DATASET = "https://fixture.test/dataset/native-edition%2F1"
GRAPH = "urn:fixture:metadata"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("schema.org projection must stay offline")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                 "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    yield
    assert attempts == []


def add(store, subject, predicate, value, graph=GRAPH):
    store.add(ox.Quad(N(subject), N(predicate), value, N(graph)))


def dataset():
    store = ox.Store()
    add(store, DATASET, "rdf:type", N("dcat:Dataset"))
    add(store, DATASET, "dcterms:title", L("Source dataset"))
    return store


def test_minimal_dataset_has_only_stated_metadata_and_exact_identity():
    store = dataset()
    before = set(store)
    with config.override(base="https://alternate.test/new-layout/"):
        assert schemaorg.dataset_jsonld(store, DATASET) == {
            "@context": "https://schema.org/", "@type": "Dataset",
            "@id": DATASET, "name": "Source dataset"}
    assert set(store) == before


def test_compiler_predicates_and_unknown_rights_do_not_invent_approval_or_dates():
    store = dataset()
    facts = [("dcterms:description", L("Source description")),
             ("pav:version", L("native edition / 1")),
             ("dcat:landingPage", N("https://fixture.test/source?edition=1#metadata")),
             ("dcterms:publisher", L("Named publisher, type unknown")),
             ("dcterms:identifier", L("10.0000/synthetic-doi")),
             ("dcterms:created", L("2026-10-24", "xsd:date")),
             ("dcterms:accessRights", L("redistribution unconfirmed")),
             ("dcterms:rights", L("PRIVATE SOURCE ATTRIBUTION"))]
    for predicate, value in facts:
        add(store, DATASET, predicate, value)
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert document == {
        "@context": "https://schema.org/", "@type": "Dataset", "@id": DATASET,
        "name": "Source dataset", "description": "Source description",
        "version": "native edition / 1", "identifier": "10.0000/synthetic-doi",
        "url": {"@id": "https://fixture.test/source?edition=1#metadata"},
        "publisher": {"name": "Named publisher, type unknown"}}
    assert "PRIVATE SOURCE ATTRIBUTION" not in json.dumps(document)
    assert not ({"license", "dateCreated", "temporalCoverage", "scientificAcceptance",
                 "publicationAuthorized", "isAccessibleForFree"} & document.keys())


def test_legacy_agent_identity_type_and_all_names_are_preserved():
    store = dataset()
    person, organization, unidentified = map(N, ("https://orcid.org/0000-0000-0000-000X",
                                                "urn:publisher:fixture", "urn:creator:unlabelled"))
    for subject, predicate, value in [
        (DATASET, "dcterms:creator", person), (DATASET, "dcterms:creator", unidentified),
        (DATASET, "dcterms:publisher", organization),
        (person.value, "rdf:type", N("foaf:Person")),
        (person.value, "foaf:name", L("Fixture Author", lang="en")),
        (person.value, "foaf:name", L("Autrice fictive", lang="fr")),
        (organization.value, "rdf:type", N("foaf:Organization")),
        (organization.value, "foaf:name", L("Fixture Organization"))]:
        add(store, subject, predicate, value)
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert document["creator"] == [
        {"@id": person.value, "@type": "Person", "name": [
            {"@language": "en", "@value": "Fixture Author"},
            {"@language": "fr", "@value": "Autrice fictive"}]},
        {"@id": unidentified.value}]
    assert document["publisher"] == {"@id": organization.value, "@type": "Organization",
                                      "name": "Fixture Organization"}


def test_multivalues_languages_and_typed_identifiers_are_not_silently_selected():
    store = dataset()
    add(store, DATASET, "dcterms:title", L('Autre titre «é»\n"quote"', lang="fr"))
    add(store, DATASET, "dcterms:title", L("Competing source title"))
    add(store, DATASET, "dcterms:title", L("Source dataset"), "urn:fixture:duplicate-graph")
    add(store, DATASET, "dcterms:identifier", L("001", "urn:fixture:native-code"))
    add(store, DATASET, "dcterms:identifier", N("urn:authority:exact-source-id"))
    add(store, DATASET, "dcterms:license", N("urn:license:source-a"))
    add(store, DATASET, "dcterms:license", N("urn:license:source-b"))
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert document["name"] == ["Competing source title", "Source dataset",
                                {"@language": "fr", "@value": 'Autre titre «é»\n"quote"'}]
    assert document["identifier"] == [{"@id": "urn:authority:exact-source-id"},
                                      {"@type": "urn:fixture:native-code", "@value": "001"}]
    assert document["license"] == [{"@id": "urn:license:source-a"}, {"@id": "urn:license:source-b"}]


def test_only_simple_explicit_coverage_is_copied_without_geometry_or_dates():
    store = dataset()
    add(store, DATASET, "dcterms:temporal", L("Source-defined interval; precision unknown"))
    add(store, DATASET, "dcterms:spatial", N("urn:source:exact-region"))
    add(store, "urn:source:exact-region", "wgs:lat", L(50))
    add(store, "urn:source:exact-region", "wgs:long", L(-130))
    add(store, DATASET, "dcterms:created", L("2026-10-24", "xsd:date"))
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert document["temporalCoverage"] == "Source-defined interval; precision unknown"
    assert document["spatialCoverage"] == {"@id": "urn:source:exact-region"}
    assert "geo" not in json.dumps(document) and "2026-10-24" not in json.dumps(document)


def test_explicit_file_distributions_keep_original_urls_and_stated_metadata():
    store = dataset()
    file = "urn:source:file-b"
    add(store, DATASET, "dcat:distribution", N(file))
    for predicate, value in [
        ("rdf:type", N("dcat:Distribution")), ("rdfs:label", L("source.csv")),
        ("dcat:downloadURL", N("https://fixture.test/files/data.csv?version=1")),
        ("dcat:accessURL", N("https://fixture.test/files/landing")),
        ("dcat:mediaType", N("https://www.iana.org/assignments/media-types/text/csv")),
        ("dcterms:identifier", L("sha256:" + "a" * 64)),
        ("dcterms:license", N("urn:license:exact-source"))]:
        add(store, file, predicate, value)
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert document["distribution"] == [{
        "@id": file, "@type": "DataDownload", "name": "source.csv",
        "contentUrl": {"@id": "https://fixture.test/files/data.csv?version=1"},
        "url": {"@id": "https://fixture.test/files/landing"},
        "encodingFormat": {"@id": "https://www.iana.org/assignments/media-types/text/csv"},
        "identifier": "sha256:" + "a" * 64, "license": {"@id": "urn:license:exact-source"}}]


def test_unsettled_measure_projection_and_other_dataset_facts_are_not_inferred():
    store = dataset()
    add(store, DATASET, "dcterms:hasPart", N("urn:fixture:table"))
    add(store, "urn:fixture:measure", "rdf:type", N("qb:MeasureProperty"))
    add(store, "urn:fixture:measure", "qb:concept", N("urn:vocab:source-measure"))
    add(store, "urn:fixture:measure", "qudt:unit", N("urn:unit:source-unit"))
    add(store, "urn:other-dataset", "rdf:type", N("dcat:Dataset"))
    add(store, "urn:other-dataset", "dcterms:identifier", L("PRIVATE OTHER DOI"))
    add(store, "urn:other-dataset", "dcterms:license", N("urn:license:other"))
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert set(document) == {"@context", "@id", "@type", "name"}
    assert "PRIVATE OTHER DOI" not in json.dumps(document)


def test_reviewed_view_excludes_pending_metadata_and_never_applies_decisions(monkeypatch):
    builder = GraphBuilder()
    builder.type(DATASET, "dcat:Dataset", GRAPH)
    builder.add(DATASET, "dcterms:title", L("Source dataset"), GRAPH)
    for predicate, value, confidence, criticality, key in [
        ("dcterms:description", L("PRIVATE PENDING DESCRIPTION"), "low", "non-critical", "description"),
        ("dcterms:license", N("urn:license:agent-proposal"), "high", "non-critical", "license")]:
        provenance.mark_statement(builder, iri.xwalk("schemaorg-fixture", key), DATASET, predicate, value,
                                  graph=GRAPH, agent=iri.model_agent("fixture-model"),
                                  activity=iri.activity("agent-run", "fixture-run"),
                                  evidence="PRIVATE PROPOSAL EVIDENCE", confidence=confidence,
                                  criticality=criticality)
        builder.add(DATASET, predicate, value, GRAPH)  # full input may contain an unsupported live triple
    store = builder.to_store()
    before = set(store)

    def forbidden(*args, **kwargs):
        raise AssertionError("projection must never apply decisions or materialise pending assertions")

    monkeypatch.setattr(review, "apply_ledger", forbidden)
    monkeypatch.setattr(review, "materialise_views", forbidden)
    document = schemaorg.dataset_jsonld(store, DATASET)
    assert set(document) == {"@context", "@id", "@type", "name"}
    assert "PRIVATE" not in json.dumps(document) and "agent-proposal" not in json.dumps(document)
    assert set(store) == before


@pytest.mark.parametrize("kind", ["empty", "title-only", "wrong-type", "unnamed"])
def test_unknown_or_unnamed_dataset_refuses_without_modifying_store(kind):
    store = ox.Store()
    if kind in ("title-only", "wrong-type"):
        add(store, DATASET, "dcterms:title", L("A plausible title is not dataset identity"))
    if kind == "wrong-type":
        add(store, DATASET, "rdf:type", N("prov:Entity"))
    if kind == "unnamed":
        add(store, DATASET, "rdf:type", N("dcat:Dataset"))
    before = set(store)
    with pytest.raises(ValueError, match="dataset"):
        schemaorg.dataset_jsonld(store, DATASET)
    assert set(store) == before


@pytest.mark.parametrize("value", [None, 1, "", "relative/path", "https://bad iri.test/a", N(DATASET)])
def test_bad_dataset_caller_is_refused(value):
    with pytest.raises(ValueError):
        schemaorg.dataset_jsonld(dataset(), value)


def test_nonstore_caller_is_refused():
    with pytest.raises(ValueError, match="Store"):
        schemaorg.dataset_jsonld([], DATASET)


@pytest.mark.parametrize("predicate,term", [
    ("dcterms:description", N("urn:not:text")),
    ("dcterms:title", L(" ")), ("dcterms:title", L(123)),
    ("pav:version", N("urn:not:version-text")),
    ("dcat:landingPage", L("https://fixture.test/not-an-rdf-iri")),
    ("dcterms:license", L("Unverified licence text")),
    ("dcterms:creator", ox.BlankNode("creator")),
    ("dcterms:identifier", ox.BlankNode("identifier")),
    ("dcterms:temporal", ox.BlankNode("complex-period")),
    ("dcterms:spatial", ox.BlankNode("complex-geometry")),
    ("dcat:distribution", ox.BlankNode("distribution"))])
def test_unsupported_mapped_terms_are_explicitly_refused(predicate, term):
    store = dataset()
    add(store, DATASET, predicate, term)
    before = set(store)
    with pytest.raises(ValueError):
        schemaorg.dataset_jsonld(store, DATASET)
    assert set(store) == before


def test_conflicting_release_versions_refuse_instead_of_choosing_one():
    store = dataset()
    add(store, DATASET, "pav:version", L("source edition 1"))
    add(store, DATASET, "pav:version", L("source edition 2"), "urn:fixture:other-graph")
    with pytest.raises(ValueError, match="ambiguous.*version"):
        schemaorg.dataset_jsonld(store, DATASET)


@pytest.mark.parametrize("kind", ["untyped", "no-endpoint", "literal-endpoint", "access-only"])
def test_incomplete_distribution_refuses_instead_of_fabricating_a_download(kind):
    store = dataset()
    add(store, DATASET, "dcat:distribution", N("urn:fixture:file"))
    if kind != "untyped":
        add(store, "urn:fixture:file", "rdf:type", N("dcat:Distribution"))
    if kind == "literal-endpoint":
        add(store, "urn:fixture:file", "dcat:downloadURL", L("https://fixture.test/file.csv"))
    if kind == "access-only":
        add(store, "urn:fixture:file", "dcat:accessURL", N("https://fixture.test/source-page"))
    with pytest.raises(ValueError, match="distribution"):
        schemaorg.dataset_jsonld(store, DATASET)


@pytest.mark.parametrize("seed", [0, 1, 7, 123])
def test_file_bytes_are_canonical_repeatable_and_insertion_order_independent(tmp_path, seed):
    original = dataset()
    add(original, DATASET, "dcterms:title", L('Titre «é»\n"quote"', lang="fr"))
    for file in ("urn:fixture:z-file", "urn:fixture:a-file"):
        add(original, DATASET, "dcat:distribution", N(file))
        add(original, file, "rdf:type", N("dcat:Distribution"))
        add(original, file, "dcat:downloadURL", N("https://fixture.test/" + file.rsplit(":", 1)[-1]))
    quads = list(original)
    random.Random(seed).shuffle(quads)
    shuffled = ox.Store()
    shuffled.extend(quads)
    before = set(shuffled)
    path = tmp_path / "nested" / "source.jsonld"
    assert schemaorg.write_dataset_jsonld(shuffled, DATASET, path) == path
    expected = {
        "@context": "https://schema.org/", "@id": DATASET, "@type": "Dataset",
        "name": ["Source dataset", {"@language": "fr", "@value": 'Titre «é»\n"quote"'}],
        "distribution": [{"@id": file, "@type": "DataDownload", "contentUrl": {
            "@id": "https://fixture.test/" + file.rsplit(":", 1)[-1]}}
            for file in ("urn:fixture:a-file", "urn:fixture:z-file")]}
    expected_bytes = (json.dumps(expected, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
    assert path.read_bytes() == expected_bytes
    schemaorg.write_dataset_jsonld(original, DATASET, path)
    assert path.read_bytes() == expected_bytes
    assert json.loads(path.read_bytes()) == expected
    assert set(shuffled) == before and set(original) == set(quads)


def test_validation_failure_preserves_destination_and_does_not_create_parents(tmp_path):
    existing = tmp_path / "existing.jsonld"
    existing.write_bytes(b"PRESERVED PREVIOUS EXPORT\n")
    for path in (existing, tmp_path / "absent-parent" / "new.jsonld"):
        with pytest.raises(ValueError, match="unknown dataset"):
            schemaorg.write_dataset_jsonld(ox.Store(), DATASET, path)
    assert existing.read_bytes() == b"PRESERVED PREVIOUS EXPORT\n"
    assert list(tmp_path.iterdir()) == [existing]


def test_atomic_rename_failure_preserves_existing_file_and_cleans_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "export.jsonld"
    path.write_bytes(b"PREVIOUS CONTENT\n")

    def fail_replace(*args, **kwargs):
        raise OSError("synthetic atomic rename failure")

    monkeypatch.setattr(det.os, "replace", fail_replace)
    with pytest.raises(OSError, match="synthetic atomic rename failure"):
        schemaorg.write_dataset_jsonld(dataset(), DATASET, path)
    assert path.read_bytes() == b"PREVIOUS CONTENT\n"
    assert list(tmp_path.iterdir()) == [path]
