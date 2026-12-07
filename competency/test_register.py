"""Local, offline CQ contract. No import resolution, OWL, or SKOS expansion."""
from collections import Counter
from collections.abc import Mapping
from hashlib import sha256
import json
from pathlib import Path
import tomllib

from jsonschema import Draft202012Validator
import pytest
from rdflib import DCTERMS, Graph, Literal, Namespace, OWL, RDF, RDFS, SKOS, URIRef
from rdflib.paths import Path as RDFPath
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parserutils import CompValue


ROOT = Path(__file__).parent
FILES = sorted((ROOT / 'questions').glob('*.toml'))
NS = json.loads((ROOT / 'prefixes.json').read_text(encoding='utf-8'))
PREFIXES = ''.join(f'PREFIX {k}: <{v}>\n' for k, v in NS.items())
SCHEMA = json.loads((ROOT / 'question.schema.json').read_text(encoding='utf-8'))
REGISTER = 'https://github.com/salmon-data-mobilization/smn-data-graph/blob/main/competency/questions/'
TEXT_SOURCE = URIRef(NS['obo'] + 'IAO_0000119')


def read(path):
    return tomllib.loads(path.read_text(encoding='utf-8'))


def walk(node):
    """Walk expanded query algebra, including RDF terms inside property paths."""
    yield node
    if isinstance(node, Mapping):
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, (tuple, list, set)):
        for value in node:
            yield from walk(value)
    elif isinstance(node, RDFPath):
        for value in vars(node).values():
            yield from walk(value)


def profile_bytes(pin):
    data = (ROOT / 'snapshots' / pin['commit'] / Path(pin['file']).name).read_bytes()
    assert sha256(data).hexdigest() == pin['sha256'], 'profile pin mismatch'
    return data


def expected_term(token):
    if token == 'UNBOUND':
        return None
    # Parse expected terms as Turtle, preserving numeric datatype, language and IRI.
    return next(Graph().parse(data=PREFIXES + 'ex:row rdf:value ' + token + ' .',
                              format='turtle').objects(None, RDF.value))


def test_register_not_empty():
    Draft202012Validator.check_schema(SCHEMA)
    assert {read(path)['kind'] for path in FILES if read(path)['status'] == 'active'} == set(SCHEMA['properties']['kind']['enum'])


def test_profile_terms_have_a_question():
    for pin in {tuple(sorted(read(path)['profile'].items())) for path in FILES}:
        profile = Graph().parse(data=profile_bytes(dict(pin)), format='turtle')
        members = set(profile.subjects(RDF.type, SKOS.Concept))
        active_files = {URIRef(REGISTER + path.name) for path in FILES
                        if read(path)['status'] == 'active' and read(path)['profile'] == dict(pin)}
        for member in members:
            assert active_files & set(profile.objects(member, DCTERMS.isReferencedBy)), member


def test_profile_boundaries():
    questions = [read(path) for path in FILES]
    for pin in {tuple(sorted(q['profile'].items())) for q in questions}:
        pin = dict(pin)
        profile = Graph().parse(data=profile_bytes(pin), format='turtle')
        module = URIRef(NS['smn'] + 'modules/' + Path(pin['file']).stem)
        allowed = set()
        for q in questions:
            if q['profile'] != pin or q['status'] != 'active':
                continue
            for need in q.get('profile_reasoning', []):
                triple = tuple(URIRef(need[k]) for k in ('subject', 'predicate', 'object'))
                assert str(triple[0]) in q['terms'] and triple in profile, need
                allowed.add(triple)
        for s, p, o in profile:
            if s == module:
                if (p, o) == (RDF.type, OWL.Ontology):
                    continue
                assert p in {DCTERMS.title, RDFS.label, RDFS.comment} and isinstance(o, Literal), (s, p, o)
                continue
            assert isinstance(s, URIRef) and str(s).startswith(NS['h']), ('foreign profile subject', s)
            if p == RDF.type:
                assert o in {SKOS.Concept, SKOS.ConceptScheme, SKOS.Collection} or (s, p, o) in allowed, ('non-SKOS profile term', s, o)
            if p in {SKOS.inScheme, SKOS.topConceptOf, SKOS.hasTopConcept, SKOS.broader, SKOS.narrower, SKOS.related, SKOS.member}:
                assert isinstance(o, URIRef) and str(o).startswith(NS['h']), ('SKOS structure reaching outside the profile', s, p, o)
            if (s, p, o) not in allowed:
                for term in (p, o):
                    if not isinstance(term, URIRef):
                        continue
                    if term == SKOS.exactMatch or str(term).startswith((str(OWL), str(RDFS))):
                        annotation = term == p and p in {RDFS.label, RDFS.comment, RDFS.isDefinedBy, RDFS.seeAlso}
                        assert annotation, ('undeclared profile reasoning or strong mapping', s, p, o)

        for s in set(profile.subjects()) - {module}:
            assert (s, RDF.type, None) in profile, ('untyped profile subject', s)
            languages = set()
            for label in profile.objects(s, SKOS.prefLabel):
                assert isinstance(label, Literal), ('non-literal preferred label', s, label)
                language = (label.language or '').lower()
                assert language not in languages, ('more than one preferred label in a language', s, language)
                languages.add(language)


@pytest.mark.parametrize('path', FILES, ids=lambda p: p.stem)
def test_question(path):
    q = read(path)
    Draft202012Validator(SCHEMA).validate(q)
    assert q['id'] == path.stem
    profile = Graph().parse(data=profile_bytes(q['profile']), format='turtle')
    query = prepareQuery(PREFIXES + q['query'])
    nodes = list(walk(query.algebra))
    assert query.algebra.name == 'SelectQuery'
    assert not {'DatasetClause', 'ServiceGraphPattern', 'Graph'} & {n.name for n in nodes if isinstance(n, CompValue)}
    assert sorted({str(n) for n in nodes if isinstance(n, URIRef)}) == sorted(q['terms'])
    question_ref = URIRef(REGISTER + path.name)
    profile_terms = {URIRef(term) for term in q['terms'] if term.startswith(NS['h'])}
    assert profile_terms == set(profile.subjects(DCTERMS.isReferencedBy, question_ref))
    for term in profile_terms:
        if (term, RDF.type, SKOS.Collection) in profile and (term, RDF.type, SKOS.Concept) not in profile:
            assert (term, SKOS.member, None) in profile
            continue
        assert (term, RDF.type, SKOS.Concept) in profile
        assert (term, DCTERMS.source, None) in profile or (term, TEXT_SOURCE, None) in profile
        for field in [SKOS.prefLabel, SKOS.definition,
                      Namespace('http://www.w3.org/2003/06/sw-vocab-status/ns#').term_status]:
            assert (term, field, None) in profile
    if q['status'] != 'active':
        return
    fixture = Graph().parse(data=PREFIXES + q['fixture'], format='turtle')
    decoys = {expected_term(token) for token in q['near_miss']}
    for decoy in decoys:
        assert (decoy, None, None) in fixture, f'missing near-miss witness: {decoy}'
    check_answers(q, profile, fixture, query, decoys)


def check_answers(q, profile, fixture, query, decoys):
    """Check the result multiset independently of the query term inventory."""
    graph = profile + fixture
    answer = graph.query(query)
    assert answer.type == 'SELECT' and str(answer.vars[0]) == 'item'
    rows = Counter(map(tuple, answer))
    for row in rows:
        assert not decoys.intersection(row), f'near-miss admitted: {row}'
    expected = Counter(tuple(map(expected_term, row)) for row in q['expected'])
    assert all((row[0], None, None) in fixture for row in expected)
    assert rows == expected
    if q['id'] == 'catch-effort':
        state_column = list(map(str, answer.vars)).index('state')
        states = {row[state_column] for row in rows}
        assert states == set(profile.objects(URIRef(NS['h'] + 'CatchDispositions'), SKOS.member))
