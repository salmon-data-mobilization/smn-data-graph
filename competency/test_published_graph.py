"""Check that the committed graph and the abundance questions name a measured property in the same way."""
import pytest
from pyoxigraph import NamedNode, RdfFormat, Store

from test_register import PREFIXES, ROOT, read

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


@pytest.mark.parametrize('key', ['abundance-error', 'smolt-abundance'])
def test_question_selects_published_abundance_variables(store, key):
    # The graph has no observation records for the questions to read. Give each published variable an invented
    # record that has everything else the two questions ask for, so only the variable's form decides the answer.
    records = ''.join(f'''
        <{v}> iadopt:hasConstraint <http://vocab.nerc.ac.uk/collection/S11/current/S1173/> .
        <{v}/record> sosa:observedProperty <{v}> ; sosa:hasFeatureOfInterest ex:system ; sosa:usedProcedure ex:method ; sosa:hasSimpleResult 1 .
        <{v}/error> a obo:STATO_0000562 ; dct:subject <{v}/record> ; prov:wasGeneratedBy ex:method ;
            qudt:numericValue 1 ; qudt:scaleType ex:scale ; qudt:hasUnit unit:NUM .''' for v in variables(store, ''))
    store.load(PREFIXES + records, format=RdfFormat.TURTLE, to_graph=NamedNode('urn:toy:records'))
    stated = variables(store, 'iadopt:hasProperty smn:Abundance')
    rows = select(store, read(ROOT / 'questions' / f'{key}.toml')['query'])
    assert stated and sorted(row['item'].value for row in rows) == sorted(f'{v}/record' for v in stated)


def test_whole_variable_is_not_its_property(store):
    # Ruled 2026-12-23: smn:Abundance is the property; gcdfo:SpawnerAbundance is the whole variable.
    spawners = variables(store, 'skos:broadMatch|skos:closeMatch gcdfo:SpawnerAbundance')
    assert spawners and spawners <= variables(store, 'iadopt:hasProperty smn:Abundance')
    assert not variables(store, 'iadopt:hasProperty gcdfo:SpawnerAbundance')


def test_mixed_counts_are_not_linked_to_the_spawner_terms(store):
    # A MAX_ESTIMATE value can count removed fish or the total return, and spawner_abundance sums such values.
    corpus = 'https://w3id.org/salmon-demo-corpus/'
    column = corpus + 'id/variable/psf-nuseds-cleaned/nuseds_cuid_streamid/'
    spawners = {column + c for c in ('NATURAL_ADULT_SPAWNERS', 'NATURAL_JACK_SPAWNERS', 'NATURAL_SPAWNERS_TOTAL', 'Spawners')}
    for term in ('gcdfo:SpawnerAbundance', 'smn:SpawnerStageContext'):
        # Read the links by every property, so that a table or a cube measure cannot name the term either.
        assert {row['s'].value for row in select(store, f'SELECT ?s WHERE {{ ?s ?p {term} }}')} == spawners, term
    concepts = select(store, 'SELECT ?c WHERE { ?m a qb:MeasureProperty ; qb:concept ?c }')
    assert [row['c'].value for row in concepts] == ['https://w3id.org/smn/Abundance']
    gap = f'<{corpus}id/gap/psf-nuseds-cleaned/constraint-mixed-count-scope-spawners-removals-or-total-return-to-river>'
    assert variables(store, f'''iadopt:hasProperty smn:Abundance ; skos:broadMatch smn:ObservedRateOrAbundance ;
        <{corpus}def/hasGap> {gap} . {gap} skos:scopeNote ?note''') == {
        column + 'MAX_ESTIMATE', corpus + 'id/variable/psf-nuseds-cleaned/cu_year_spawners/spawner_abundance'}
