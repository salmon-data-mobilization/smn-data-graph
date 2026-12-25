"""Check that the committed graph and the abundance questions name a measured property in the same way."""
import pytest
from pyoxigraph import NamedNode, RdfFormat, Store

import door
from test_register import NS, PREFIXES, ROOT, read

GRAPH = ROOT.parent / 'graph/psf-nuseds-cleaned.trig'


@pytest.fixture(scope='module')
def store():
    store = Store()
    store.bulk_load(path=GRAPH, format=RdfFormat.TRIG)
    return store


def select(store, query):
    return store.query(PREFIXES + query, use_default_graph_as_union=True)


def variables(store, pattern):
    return {row['v'].value for row in select(store, f'SELECT DISTINCT ?v WHERE {{ ?v a iadopt:Variable ; {pattern} }}')}


def test_group_question_answers_from_the_published_graph(store):
    # This question is about variables, which the graph holds, so it runs here as written.
    # Select by the property alone: an abundance variable that names no group must fail this test.
    key = 'group-abundance'
    stated = variables(store, 'iadopt:hasProperty smn:Abundance')
    _, report = door.question_report(door.dataset(store), key, read(ROOT / 'questions' / f'{key}.toml'))
    assert stated and report['rows'] == sorted([f'<{v}>', f'<{NS["smn"]}SalmonGroup>'] for v in stated)
    assert report['status'] == 'conforms' and report['targeted'] == sorted(f'<{v}>' for v in stated)


@pytest.mark.parametrize('key', ['abundance-error', 'smolt-abundance'])
def test_question_selects_published_abundance_variables(store, key):
    # The graph has no observation records for the questions to read. Give each published variable an invented
    # record that has everything else the two questions ask for, so only the variable's form decides the answer.
    records = ''.join(f'''
        <{v}> iadopt:hasConstraint <http://vocab.nerc.ac.uk/collection/S11/current/S1173/> .
        <{v}/record> sosa:observedProperty <{v}> ; sosa:hasFeatureOfInterest ex:system ; sosa:usedProcedure ex:method ; sosa:hasSimpleResult 1 .
        <{v}/error> a obo:STATO_0000562 ; dct:subject <{v}/record> ; prov:wasGeneratedBy ex:method ;
            qudt:numericValue 1 ; qudt:scaleType ex:scale ; qudt:hasUnit unit:NUM .''' for v in variables(store, ''))
    invented = NamedNode('urn:toy:records')
    statements = len(store)
    try:
        store.load(PREFIXES + records, format=RdfFormat.TURTLE, to_graph=invented)
        stated = variables(store, 'iadopt:hasProperty smn:Abundance')
        answered = sorted(row['item'].value for row in select(store, read(ROOT / 'questions' / f'{key}.toml')['query']))
    finally:
        store.remove_graph(invented)  # The other tests read the published graph alone.
    assert len(store) == statements
    assert stated and answered == sorted(f'{v}/record' for v in stated)


def test_whole_variable_is_not_its_property(store):
    # Ruled 2026-12-23: smn:Abundance is the property; gcdfo:SpawnerAbundance is the whole variable.
    spawners = variables(store, 'skos:broadMatch|skos:closeMatch gcdfo:SpawnerAbundance')
    assert spawners and spawners <= variables(store, 'iadopt:hasProperty smn:Abundance')
    assert not variables(store, 'iadopt:hasProperty gcdfo:SpawnerAbundance')
