"""Local, offline CQ contract. No import resolution, OWL, or SKOS expansion."""
from collections import Counter
from collections.abc import Mapping
from hashlib import sha256
import json
from pathlib import Path
import tomllib

from jsonschema import Draft202012Validator
import pytest
from rdflib import DCTERMS, Graph, Namespace, RDF, SKOS, URIRef
from rdflib.paths import Path as RDFPath
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parserutils import CompValue


ROOT = Path(__file__).parent
FILES = sorted((ROOT / 'questions').glob('*.toml'))
NS = json.loads((ROOT / 'prefixes.json').read_text(encoding='utf-8'))
PREFIXES = ''.join(f'PREFIX {k}: <{v}>\n' for k, v in NS.items())
SCHEMA = json.loads((ROOT / 'question.schema.json').read_text(encoding='utf-8'))
REGISTER = 'https://github.com/salmon-data-mobilization/smn-data-graph/blob/main/competency/questions/'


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
        assert (term, RDF.type, SKOS.Concept) in profile
        for field in [SKOS.prefLabel, SKOS.definition, DCTERMS.source,
                      Namespace('http://www.w3.org/2003/06/sw-vocab-status/ns#').term_status]:
            assert (term, field, None) in profile
    if q['status'] != 'active':
        return
    fixture = Graph().parse(data=PREFIXES + q['fixture'], format='turtle')
    near = expected_term(q['near_miss'])
    assert (near, None, None) in fixture, 'missing near-miss witness'
    graph = profile + fixture
    answer = graph.query(query)
    assert answer.type == 'SELECT' and str(answer.vars[0]) == 'item'
    rows = Counter(map(tuple, answer))
    assert all(row[0] != near for row in rows), 'near-miss admitted'
    expected = Counter(tuple(map(expected_term, row)) for row in q['expected'])
    assert all((row[0], None, None) in fixture for row in expected)
    assert rows == expected