import hashlib
import json
import pytest
import pyoxigraph as ox
from salmongraph.datacite import read_record, add_record
from salmongraph.graph import GraphBuilder

DOI = '10.1234/test-a'
STAMP = '2026-01-02T03:04:05+00:00'


def body(**attrs):
    attrs = {'doi': DOI, 'version': '2.0', 'metadataVersion': 3, **attrs}
    return json.dumps({'data': {'id': DOI, 'type': 'dois', 'attributes': attrs}}).encode()


def read(payload):
    return read_record(DOI, payload, retrieved=STAMP)


@pytest.mark.parametrize(('payload', 'state'), [(None, 'metadata-unavailable'),
    (body(), 'field-unavailable'), (body(relatedIdentifiers=None), 'field-unavailable'),
    (body(relatedIdentifiers=[]), 'declared-empty')])
def test_negative_states_do_not_assert_relations(payload, state):
    rec = read(payload)
    assert rec.status == state and rec.relations == ()
    builder = GraphBuilder()
    add_record(builder, rec)
    assert not any(q.predicate.value.endswith('qualifiedRelation') for q in builder.quads)


def test_declared_direction_typed_identifier_and_snapshot():
    rel = dict(relationType='IsNewVersionOf', relatedIdentifierType='DOI',
               relatedIdentifier='https://doi.org/10.1234/TEST-B', resourceTypeGeneral='Dataset')
    url = dict(relationType='HasMetadata', relatedIdentifierType='URL',
               relatedIdentifier='https://example.org/meta', relatedMetadataScheme='Example')
    payload = body(relatedIdentifiers=[rel, rel, url],
                   alternateIdentifiers=[{'alternateIdentifier': 'never-asserted'}],
                   relatedItems=[{'relatedItemIdentifier': 'also-not-a-declaration'}])
    rec = read(payload)
    assert (rec.status, rec.version, rec.metadata_version, rec.digest) == (
        'declared', '2.0', 3, hashlib.sha256(payload).hexdigest())
    assert rec.relations[0].target_doi == '10.1234/test-b'
    assert rec.relations[2].target_doi is None
    b = GraphBuilder(); graph = add_record(b, rec); n = len(b); add_record(b, rec)
    assert n == len(b) and all(q.graph_name.value == graph for q in b.quads)
    store = ox.Store(); store.extend(b.quads)
    rows = list(store.query('''SELECT ?s ?target ?role ?type ?scheme ?literal WHERE { GRAPH ?g {
      ?s <http://www.w3.org/ns/dcat#qualifiedRelation> ?stmt .
      ?stmt <http://www.w3.org/ns/dcat#hadRole>/<http://www.w3.org/2004/02/skos/core#notation> ?role ;
            <http://purl.org/dc/terms/relation> ?target ; <urn:datacite-field:relatedIdentifier> ?id .
      ?target <http://purl.org/dc/terms/type> ?type ; <http://www.w3.org/ns/adms#identifier> ?id .
      ?id <http://purl.org/dc/terms/type> ?scheme ; <http://www.w3.org/2004/02/skos/core#notation> ?literal
    }}'''))
    assert len(rows) == 2  # one witness for each original array offset, not a cartesian product
    assert {tuple(term.value for term in row) for row in rows} == {(
        'https://doi.org/' + DOI, 'https://doi.org/10.1234/test-b', 'IsNewVersionOf',
        'Dataset', 'DOI', rel['relatedIdentifier'])}
    assert sum(q.predicate.value.endswith('qualifiedRelation') for q in b.quads) == 3
    assert 'never-asserted' not in repr(b.quads) and 'also-not-a-declaration' not in repr(b.quads)


def test_malformed_doi_target_remains_an_unresolved_identifier():
    rec = read(body(relatedIdentifiers=[dict(relationType='References',
                   relatedIdentifierType='DOI', relatedIdentifier='10.1234/ bad')]))
    assert rec.relations[0].target_doi is None
    b = GraphBuilder(); add_record(b, rec)
    assert any(q.object == ox.Literal('10.1234/ bad') for q in b.quads)


@pytest.mark.parametrize('payload', [body(doi='10.1234/wrong'), body(relatedIdentifiers={}),
    body(relatedIdentifiers=[{'relationType': 'References'}]), b'not json'])
def test_bad_input_cannot_be_an_empty_declaration(payload):
    with pytest.raises((ValueError, KeyError)):
        read(payload)