"""Check that the committed graph and the abundance questions name a measured property in the same way."""
import re

import pytest
from pyoxigraph import RdfFormat, Store

from test_register import PREFIXES, ROOT, read

GRAPH = ROOT.parent / 'graph/psf-nuseds-cleaned.trig'


@pytest.fixture(scope='module')
def published():
    store = Store()
    store.bulk_load(path=GRAPH, format=RdfFormat.TRIG)

    def variables(pattern):
        query = f'{PREFIXES}SELECT DISTINCT ?v WHERE {{ ?v a iadopt:Variable ; {pattern} }}'
        return {row['v'].value for row in store.query(query, use_default_graph_as_union=True)}
    return variables


@pytest.mark.parametrize('key', ['abundance-error', 'smolt-abundance'])
def test_question_selects_published_abundance_variables(published, key):
    paths = re.findall(r'iadopt:hasProperty\?\S* smn:Abundance', read(ROOT / 'questions' / f'{key}.toml')['query'])
    assert len(paths) == 1
    stated = published('iadopt:hasProperty smn:Abundance')
    assert stated and published(paths[0]) == stated


def test_whole_variable_is_not_its_property(published):
    # Ruled 2026-12-23: smn:Abundance is the property; gcdfo:SpawnerAbundance is the whole variable.
    spawners = published('skos:broadMatch|skos:closeMatch gcdfo:SpawnerAbundance')
    assert spawners and spawners <= published('iadopt:hasProperty smn:Abundance')
    assert not published('iadopt:hasProperty gcdfo:SpawnerAbundance')
