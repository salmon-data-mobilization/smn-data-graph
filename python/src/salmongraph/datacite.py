"""Read a pinned DataCite REST record into source-qualified DCAT relationships.

Pure, local intake: no transport, target resolution, publication or inference.
"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
from urllib.parse import quote

from .graph import GraphBuilder, L

DATACITE = 'https://api.datacite.org/dois/'
ADMS = 'http://www.w3.org/ns/adms#'


def normal_doi(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError('expected a DOI')
    doi = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', value.strip(), flags=re.I).lower()
    if not re.fullmatch(r'10\.[0-9]{4,9}/\S+', doi) or any(ord(c) < 32 for c in doi):
        raise ValueError('invalid DOI')
    return doi


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('expected a nonempty DataCite string')
    return value


@dataclass(frozen=True)
class Relation:
    relation_type: str
    target_scheme: str
    target_value: str
    target_resource_type: str | None
    metadata_scheme: str | None
    scheme_uri: str | None
    scheme_type: str | None

    @property
    def target_doi(self):
        if self.target_scheme == 'DOI':
            try:
                return normal_doi(self.target_value)
            except ValueError:
                pass  # Preserve malformed target verbatim; never invent a resolution.
        return None


@dataclass(frozen=True)
class Record:
    doi: str
    retrieved: str
    digest: str | None
    version: str | None
    metadata_version: int | None
    modified: str | None
    status: str
    relations: tuple[Relation, ...]

    @property
    def endpoint(self):
        return DATACITE + quote(self.doi, safe='/')


def read_record(doi: str, payload: bytes | None, *, retrieved: str) -> Record:
    """Read one successful REST response or None for an unavailable registry record.

    Malformed/mismatched responses raise; they can never become a negative result.
    Only data.attributes.relatedIdentifiers is an assertion source. Its array
    order and repetitions are retained; alternateIdentifiers/relatedItems are not edges.
    """
    doi = normal_doi(doi)
    if datetime.fromisoformat(retrieved).utcoffset() is None:
        raise ValueError('retrieval timestamp needs a time zone')
    if payload is None:
        return Record(doi, retrieved, None, None, None, None, 'metadata-unavailable', ())
    doc = json.loads(payload)['data']
    attrs = doc['attributes']
    if doc['type'] != 'dois' or normal_doi(doc['id']) != doi or normal_doi(attrs['doi']) != doi:
        raise ValueError('response does not describe requested DOI')
    items = attrs.get('relatedIdentifiers')
    if items is not None and not isinstance(items, list):
        raise ValueError('relatedIdentifiers must be an array')
    relations = []
    for item in items or []:
        optional = [None if item.get(k) is None else _text(item[k]) for k in
                    ('resourceTypeGeneral', 'relatedMetadataScheme', 'schemeUri', 'schemeType')]
        rel = Relation(_text(item['relationType']), _text(item['relatedIdentifierType']),
                       _text(item['relatedIdentifier']), *optional)
        relations.append(rel)
    state = 'field-unavailable' if items is None else ('declared' if relations else 'declared-empty')
    return Record(doi, retrieved, sha256(payload).hexdigest(), attrs.get('version'),
                  attrs.get('metadataVersion'), attrs.get('updated'), state, tuple(relations))


def add_record(builder: GraphBuilder, record: Record) -> str:
    """Append deterministic snapshot-scoped evidence; return its named graph IRI.

    A DOI object is addressable without claiming it resolves. Keep original
    identifier spelling and scheme on the qualified relation. Never synthesize
    reverse edges, sameAs or independence claims. A caller owns admission.
    """
    source = 'https://doi.org/' + quote(record.doi, safe='/')
    key = sha256(json.dumps([record.endpoint, record.retrieved, record.digest]).encode()).hexdigest()
    graph = 'urn:datacite-snapshot:' + key
    def add(s, p, o):
        builder.add(s, p, o, graph)
    add(graph, 'rdf:type', 'prov:Entity')
    add(graph, 'dcterms:subject', source)
    add(graph, 'prov:hadPrimarySource', record.endpoint)
    add(graph, 'prov:generatedAtTime', L(datetime.fromisoformat(record.retrieved)))
    add(graph, 'dcterms:type', L(record.status))
    if record.digest:
        add(graph, 'dcterms:identifier', L('sha256:' + record.digest))
    if record.version is not None:
        add(source, 'dcat:version', L(record.version))
    if record.metadata_version is not None:
        add(graph, 'pav:version', L(record.metadata_version))
    if record.modified:
        add(graph, 'dcterms:modified', L(record.modified))
    for i, rel in enumerate(record.relations):
        stmt = builder.bnode(graph, 'relatedIdentifiers', i)
        role = builder.bnode('DataCite relationType', rel.relation_type)
        ident = builder.bnode(stmt, 'relatedIdentifier')
        target = ('https://doi.org/' + quote(rel.target_doi, safe='/') if rel.target_doi else
                  builder.bnode('DataCite related target', rel.target_scheme, rel.target_value))
        add(source, 'dcat:qualifiedRelation', stmt)
        add(stmt, 'rdf:type', 'dcat:Relationship')
        add(stmt, 'dcat:hadRole', role)
        add(role, 'skos:notation', L(rel.relation_type))
        add(stmt, 'dcterms:relation', target)
        add(stmt, 'urn:datacite-field:relatedIdentifier', ident)
        add(stmt, 'prov:wasDerivedFrom', graph)
        add(stmt, 'dcterms:source', L(f'/data/attributes/relatedIdentifiers/{i}'))
        add(target, ADMS + 'identifier', ident)
        add(ident, 'rdf:type', ADMS + 'Identifier')
        add(ident, 'skos:notation', L(rel.target_value))
        add(ident, 'dcterms:type', L(rel.target_scheme))
        if rel.target_resource_type:
            add(target, 'dcterms:type', L(rel.target_resource_type))
        for field, value in (('relatedMetadataScheme', rel.metadata_scheme), ('schemeURI', rel.scheme_uri),
                             ('schemeType', rel.scheme_type)):
            if value:
                add(ident, 'urn:datacite-field:' + field, L(value))
    return graph