"""Invented releases and records only. Assert what the page can receive, not how the drawing looks."""

import http.client
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from salmongraph import config
from test_computed_result import RESULT, record
from test_rdf_view import EXP, INDEX, NATIVE, OBS, OTHER, release

from cohort.computed_result import build as state
from cohort.rdf_view import project
from cohort.visualizer import index
from cohort.visualizer.__main__ import cached
from cohort.visualizer.server import Graph, serve

SECRET = '0.000000010'  # the one measurement of the invented release, as the view writes it


@pytest.fixture(scope='module')
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp('views')
    release(folder / 'input')
    project(folder / 'input', folder / 'view.nq')
    (folder / 'result.json').write_bytes(RESULT)
    (folder / 'statement.nq').write_bytes(state(record(), folder / 'result.json')[1].nquads())
    return [folder / 'view.nq', folder / 'statement.nq']


@pytest.fixture(scope='module')
def fetch(files, tmp_path_factory):
    server = serve(cached(files, tmp_path_factory.mktemp('cache') / 'new'), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path, host='127.0.0.1', **headers):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        sent = {'Host': host, 'Sec-Fetch-Site': 'same-origin'} | {name.replace('_', '-'): value for name, value in headers.items()}
        connection.request('GET', path, headers={name: value for name, value in sent.items() if value is not None})
        reply = connection.getresponse()
        return reply.status, reply.read().decode('utf-8'), reply.headers

    yield get
    server.shutdown()
    server.server_close()


@pytest.fixture
def ask(fetch):
    def get(path):
        status, body, _ = fetch('/api/' + path)
        assert status == 200, path
        return json.loads(body)
    return get


def find(ask, text):
    only, = ask('search?q=' + text)
    return only['id']


def by_kind(found):
    kinds = {}
    for node in found['chain']['nodes']:
        kinds.setdefault(node['kind'], set()).add(node['label'])
    return kinds


def test_overview_counts_the_kinds(ask):
    start = ask('start')
    assert start['rows'] == 6 and start['files'] == ['view.nq', 'statement.nq']
    assert {kind: start['kinds'][kind] for kind in ('observation', 'native-row', 'id/computed-result', 'id/system', 'hold')} == {
        'observation': 5, 'native-row': 1, 'id/computed-result': 1, 'id/system': 1, 'hold': 4}
    assert start['kinds'].keys() <= start['describe'].keys()
    assert ['observation', 'sosa:hasFeatureOfInterest', 'id/system', 4] in start['edges']


def test_search_finds_hubs_and_a_pasted_identifier(ask):
    assert ask('search?q=TEST/sys')[0] | {'id': 0} == {'id': 0, 'kind': 'id/system', 'label': 'test/system', 'rows': 5}
    assert {hit['kind'] for hit in ask('search?q=toy+book')} == {'id/source'}
    assert {hit['label'] for hit in ask('search?q=outmigrants') if hit['kind'] == 'id/variable'} == {
        'outmigrants · smolt · fish', 'outmigrants · juvenile · fish', 'outmigrants · smolt · bundles'}
    hit, = ask('search?q=' + OBS.replace('%', '%25'))
    assert hit['kind'] == 'observation'
    assert ask('search?q=lantern')[0]['kind'] == 'id/computed-result'
    assert ask('search?q=') == ask('search?q=no-such-name') == []


def test_filters_divide_the_rows(ask):
    system, juvenile = find(ask, 'test/system'), find(ask, 'stage/juvenile')
    assert [row['kind'] for row in ask('rows?filters=')['items']] == ['observation'] * 5 + ['native-row']
    group = ask(f'rows?filters={system}')  # the view states no population for the native-only row
    assert group['total'] == 5 and {row['kind'] for row in group['items']} == {'observation'}
    assert {hold['label']: hold['rows'] for hold in group['facets']['hold']} == {'care': 2, 'local-only': 2, 'no-rehost': 2, 'none': 1}
    narrow = ask(f'rows?filters={system},{juvenile}')
    assert [row['id'] for row in narrow['items']] == [find(ask, OTHER.replace('%', '%25'))]
    assert ask('rows?filters=&offset=5')['items'] == ask('rows?filters=')['items'][5:]


def test_an_observation_shows_its_source_and_every_caution(ask):
    kinds = by_kind(ask(f"node?id={find(ask, OBS.replace('%', '%25'))}"))
    assert kinds['id/source-location'] == {'record 3 · counts', 'record 4 · counts'}
    assert kinds['id/source'] == {'toy book · issue A'} and kinds['code/source-authority'] == {'test'}
    assert kinds['hold'] == {'care', 'local-only'} and kinds['id/rights'] == {'toy terms'}
    assert kinds['code/pending'] == {'toy comparison', 'toy coordinate'}
    assert kinds['code/contested-by'] == {'Q-toy', 'check-toy'} and kinds['code/assumption'] == {'A-toy', 'B-toy'}
    assert 'observation' in kinds and len(kinds['observation']) == 1  # no other row that shares a hub


@pytest.mark.parametrize('row', [EXP, NATIVE, INDEX])
def test_every_row_reaches_a_source_and_a_hold(ask, row):
    kinds = by_kind(ask(f"node?id={find(ask, row.replace('%', '%25'))}"))
    assert kinds['id/source'] and kinds['hold']


def test_a_computed_result_shows_its_pins_and_approval(ask):
    only, = ask('kind?kind=id/computed-result')['items']
    kinds = by_kind(ask(f"node?id={only['id']}"))
    assert kinds['id/usage'] == {'bundle_contract', 'release_manifest', 'bundle_exporter', 'model_runner', 'members'}
    assert len(kinds['file']) == 3 and len(kinds['id/commit']) == 3
    assert kinds['agent/person'] == {'Ada Example'} and kinds['code/claim-status'] == {'exploratory'}


def test_links_walk_both_ways(ask):
    found = ask(f"node?id={find(ask, 'toy+index+series')}")
    group, = [g for g in found['groups'] if g['way'] == 'in' and g['p'] == 'dct:source']
    assert group['count'] == 1 == len(group['items'])
    assert ask(f"links?id={found['id']}&way=in&p=dct:source&kind=observation")['items'] == group['items']


def everything(ask, values=''):
    """Every answer that the page can ask for."""
    yield ask('start')
    for text in (SECRET, SECRET.rstrip('0'), 'lantern+added', '1e-08'):
        yield ask('search?q=' + text)
    yield ask('rows?filters=')
    for kind in ask('start')['describe']:
        members = ask('kind?kind=' + kind)
        yield members
        for item in members['items']:
            yield ask(f"node?id={item['id']}{values}")


def test_values_are_hidden_until_the_request_asks_for_them(ask):
    hidden = json.dumps(list(everything(ask)))
    shown = json.dumps(list(everything(ask, '&values=1')))
    for text in (SECRET.rstrip('0'), record()['statement']):
        assert text not in hidden and text in shown
    observation = ask(f"node?id={find(ask, OBS.replace('%', '%25'))}")
    assert {'p': 'sosa:hasSimpleResult', 'hidden': True} in observation['literals']


BASE = 'https://w3id.org/salmon-demo-corpus/'
FULL = {prefix: namespace for namespace, prefix in index.PREFIXES.items()}
ROW, FAKE = BASE + 'obs/cohort/toy/observations/r', '77123'  # an invented measurement
NUMBER = f'"{FAKE}"^^<{index.XSD}integer>'
TEXTS = ('rdfs:label', 'foaf:name', 'skos:prefLabel', 'dct:title', 'dct:identifier', 'dct:description', 'rdf:value', 'dcat:version')


def write(tmp_path, *triples):
    """A graph of invented triples. A name with a known prefix is written in full; text in quotes is a literal."""
    def term(name):
        prefix, _, rest = name.partition(':')
        return name if name[0] == '"' else f'<{FULL[prefix + ":"] + rest if prefix + ":" in FULL else name}>'

    path = tmp_path / 'made.nq'
    path.write_text(''.join(' '.join(map(term, triple)) + ' .\n' for triple in triples), encoding='utf-8')
    return Graph(cached([path], tmp_path / 'cache'))


def number(graph, iri):
    return next(hit['id'] for hit in graph.search(iri) if graph.node(hit['id'])['iri'] == iri)


def said(graph, values=False):
    """Every text that the server can send about a small graph."""
    nodes = [graph.node(n, values=values) for n in range(graph.sql('SELECT count(*) FROM term')[0][0])]
    return json.dumps([graph.start(), graph.rows([]), graph.search(FAKE), nodes, [graph.members(kind) for kind in graph.start()['kinds']]])


def test_the_base_is_the_configured_one(monkeypatch):
    assert index.base() == config.current().base
    monkeypatch.setenv('SALMONGRAPH_BASE', 'https://example.org/base')
    with pytest.raises(ValueError, match='must end with /'):
        index.base()


@pytest.mark.parametrize('name, triples', [
    ('no kind', []),
    ('row with two types', [('rdf:type', 'sosa:Observation'), ('rdf:type', 'prov:Entity'), ('rdf:type', 'urn:x:A')]),
    ('row by its result only', [('sosa:hasSimpleResult', NUMBER)]),
    ('row with a result that is no literal', [('sosa:hasSimpleResult', f'urn:x:{FAKE}')]),
    ('row with number years', [('rdf:type', 'sosa:Observation'), ('smn:broodYear', NUMBER), ('dct:temporal', NUMBER)]),
    ('computed result by its type only', [('dct:type', BASE + 'code/statement-kind/computed-result')]),
])
@pytest.mark.parametrize('iri', ['urn:x:one', ROW, 'https://other.example/id/age-field/1', 'https://other.example/code/stage/1',
                                 BASE + 'obs/cohort/toy/id/age-field/1', BASE + 'id/age-field/cohort/1', BASE + 'id/source/cohort/1'])
def test_no_unlisted_literal_reaches_the_page(tmp_path, name, triples, iri):
    secrets = [(iri, predicate, NUMBER) for predicate in TEXTS]
    if name != 'no kind' or not iri.startswith(BASE + 'id/source/'):  # a source may show the text of its identifier
        secrets += [(iri, predicate, f'"{FAKE} fish"') for predicate in TEXTS]
    graph = write(tmp_path, *secrets, *((iri, *rest) for rest in triples), ('urn:x:other', 'dct:relation', iri))
    assert FAKE not in said(graph)
    assert said(graph, values=True).count(FAKE) >= len(TEXTS)
    kind = graph.node(number(graph, iri))['kind']
    if name.startswith('row'):
        assert kind == 'observation' and graph.start()['rows'] == 1
    if name.startswith('computed'):
        assert kind == 'id/computed-result'


def test_an_age_is_shown_only_for_an_age_field_of_a_row(tmp_path):
    field, alike = BASE + 'id/age-field/cohort/a', BASE + 'id/age-field/cohort/b'
    graph = write(tmp_path, (ROW, 'rdf:type', 'sosa:Observation'), (field, 'dct:isPartOf', ROW), (field, 'rdf:value', '"1.2"'),
                  (alike, 'dct:isPartOf', BASE + 'id/source/cohort/s'), (alike, 'rdf:value', f'"{FAKE}"'))
    assert FAKE not in said(graph) and [item['label'] for item in graph.members('age')['items']] == ['1.2']


ASSESSED = [(ROW, 'rdf:type', 'sosa:Observation'), (ROW, 'sosa:hasFeatureOfInterest', BASE + 'id/system/cohort/toy'),
            (ROW, 'sosa:observedProperty', BASE + 'id/variable/cohort/v')]
for name, hold in (('assessment/cohort/zz', 'local-only'), ('assessment/cohort/00', 'care')):
    ASSESSED += [(BASE + 'id/' + name, 'dct:subject', ROW), (BASE + 'id/' + name, 'dct:accessRights', f'"{hold}"'),
                 (BASE + 'id/' + name, 'dct:relation', BASE + 'code/pending/' + hold)]


@pytest.mark.parametrize('many', [
    [(f'urn:x:{i:04}', 'dct:relation', ROW) for i in range(400)],
    [(BASE + f'id/assessment/other/{i:04}', 'dct:relation', ROW) for i in range(400)],
    [(ROW, 'prov:hadPrimarySource', BASE + f'id/source-location/cohort/{i:04}') for i in range(148)],
    [(ROW, 'prov:hadPrimarySource', BASE + f'id/source-location/cohort/{i:04}') for i in range(400)],
    [(BASE + 'id/assessment/cohort/00', 'dct:relation', BASE + f'code/source-flag/{i:04}') for i in range(400)],
])
def test_a_long_chain_keeps_every_caution_and_says_what_it_left_out(tmp_path, many):
    graph = write(tmp_path, *many, *ASSESSED)
    row = number(graph, ROW)
    chain = graph.node(row)['chain']
    drawn = {node['id'] for node in chain['nodes'] if not node.get('aside')}
    kinds = by_kind(dict(chain=chain))
    assert kinds['hold'] == {'local-only', 'care'} == kinds['code/pending']
    assert kinds['id/system'] == {'toy'} and 'id/variable' in kinds
    qualifies = {n for n, rows in graph.bits.items() if rows >> graph.places.index(row) & 1}
    assert qualifies <= drawn and not chain['unread']
    assert chain['cut'] == (many[0][1] == 'prov:hadPrimarySource')


@pytest.mark.parametrize('datatype', ['token', 'integer'])
def test_a_hold_that_is_not_plain_text_is_still_a_caution(tmp_path, datatype):
    note, right = BASE + 'id/assessment/cohort/1', BASE + 'id/rights/cohort/1'
    graph = write(tmp_path, (ROW, 'rdf:type', 'sosa:Observation'), (note, 'dct:subject', ROW), (note, 'dct:relation', right),
                  (note, 'dct:accessRights', f'"{FAKE}"^^<{index.XSD}{datatype}>'), (right, 'dct:description', f'"{FAKE}"^^<{index.XSD}{datatype}>'))
    chain = graph.node(number(graph, ROW))['chain']
    assert by_kind(dict(chain=chain))['hold'] == {index.OTHER_HOLD}
    assert [hold['rows'] for hold in graph.members('hold')['items']] == [1]
    assert [node['literals'] for node in chain['nodes'] if node['kind'] == 'id/rights'] == [[dict(p='dct:description', hidden=True)]]
    assert FAKE not in said(graph) and FAKE in said(graph, values=True)


def test_every_link_says_whether_it_has_rows(tmp_path):
    """The page opens a filter without rows as a node, because no row list exists for it."""
    statement, status = BASE + 'id/computed-result/cohort/1', BASE + 'code/claim-status/exploratory'
    graph = write(tmp_path, *ASSESSED, (statement, 'dct:type', BASE + 'code/statement-kind/computed-result'), (statement, 'dct:relation', status))
    found = graph.node(number(graph, statement))
    met = [*found['chain']['nodes'], *(item for group in found['groups'] for item in group['items'])]
    assert {node['label'] for node in met} >= {'exploratory', 'computed-result'}
    assert all(node.get('rows') == 0 for node in met if node['id'] != found['id'] and index.is_filter(node['kind']))
    row = graph.node(number(graph, ROW))
    assert {node['rows'] for node in row['chain']['nodes'] if node['kind'] in ('hold', 'id/system')} == {1}


def test_the_chain_and_the_filters_stop_at_the_same_row(tmp_path):
    other, source = ROW + '2', BASE + 'id/source/cohort/s'
    graph = write(tmp_path, *ASSESSED, (ROW, 'prov:wasDerivedFrom', other), (other, 'rdf:type', 'sosa:Observation'),
                  (BASE + 'id/assessment/cohort/2', 'dct:subject', other), (BASE + 'id/assessment/cohort/2', 'dct:accessRights', '"no-rehost"'),
                  (ROW, 'dct:source', source), (BASE + 'id/assessment/cohort/3', 'dct:subject', source),
                  (BASE + 'id/assessment/cohort/3', 'dct:accessRights', '"of the source"'))
    for iri, holds in ((ROW, {'local-only', 'care', 'of the source'}), (other, {'no-rehost'})):
        n = number(graph, iri)
        assert by_kind(graph.node(n))['hold'] == holds
        assert {hold['label'] for hold in graph.members('hold')['items'] if n in {row['id'] for row in graph.rows([hold['id']])['items']}} == holds
    assert other in {graph.node(node['id'])['iri'] for node in graph.node(number(graph, ROW))['chain']['nodes']}  # it is named


def test_an_exact_identifier_is_found_first(tmp_path):
    cell = BASE + 'id/source-location/cohort/1'  # the text search does not hold source cells
    graph = write(tmp_path, (cell, 'dct:isPartOf', BASE + 'id/source/cohort/s'), (cell + '0/x', 'urn:x:p', cell),
                  (BASE + 'id/rights/cohort/r', 'dct:description', f'"see {cell}"'))
    assert [graph.node(hit['id'])['iri'] for hit in graph.search(cell)][:1] == [cell] and len(graph.search(cell)) == 2


def test_a_graph_without_rows_has_an_empty_row_list(tmp_path):
    graph = write(tmp_path, ('urn:x:a', 'urn:x:p', 'urn:x:b'))
    assert graph.rows([]) == dict(total=0, offset=0, items=[], facets={}, filters=[])
    assert 'observation' in graph.start()['describe']  # the page names this kind on the empty list


def test_only_this_computer_gets_an_answer(fetch):
    status, page, headers = fetch('/')
    assert status == 200 and "default-src 'none'" in headers['Content-Security-Policy'] and headers['Cache-Control'] == 'no-store'
    assert fetch('/api/start', host='localhost:9')[0] == 200
    for host in ('evil.example', 'evil@127.0.0.1', '127.0.0.1/x', '127.0.0.1.evil.example', '[', '[::1]', '127.0.0.1:8765@evil', ''):
        assert fetch('/api/start', host=host)[0] == fetch('/', host=host)[0] == 403, host
    for path in ('/api/none', '/api/node?id=999999', '/api/node?id=x', '/api/rows?filters=999999', '/../index.py', '/index.py'):
        assert fetch(path)[0] == 404
    folder = Path(__file__).resolve().parents[1] / 'cohort' / 'visualizer'
    for name in ('page.html', 'page.css', 'page.js', 'drawing.js'):  # no address of another host is in the page
        assert not re.search('(https?:)?//[a-z0-9]', re.sub('(?m)//? .*$', '', (folder / name).read_text(encoding='utf-8')))


def test_only_the_page_itself_gets_the_data(fetch):
    for site in ('cross-site', 'same-site', 'none', None):  # None: a program that is not a browser
        assert fetch('/api/start', Sec_Fetch_Site=site)[0] == 403
        assert fetch('/', Sec_Fetch_Site=site)[0] == 200  # a link can open the start page, which holds no data
        assert fetch('/page.js', Sec_Fetch_Site=site)[0] == (200 if site in ('none', None) else 403)
    assert fetch('/api/start', Origin='http://evil.example')[0] == fetch('/api/start', Origin='null')[0] == 403
    assert fetch('/api/start', Origin='http://127.0.0.1')[0] == 200


def test_the_documented_benchmark_command_starts(tmp_path):
    (tmp_path / 'playwright').mkdir()  # an empty stand-in: the command must start without the caller's own path settings
    (tmp_path / 'playwright/sync_api.py').write_text('sync_playwright = None\n', encoding='utf-8')
    done = subprocess.run([sys.executable, 'scripts/visualizer_benchmark.py', '--help'], capture_output=True, encoding='utf-8',
                          cwd=Path(__file__).resolve().parents[1], env=os.environ | {'PYTHONPATH': str(tmp_path)})
    assert done.returncode == 0, done.stderr


def test_the_cache_is_private_and_used_again(files, tmp_path):
    first = cached(files, tmp_path / 'cache')
    made = first.stat().st_mtime_ns
    assert first.stat().st_mode & 0o077 == 0 and cached(files, tmp_path / 'cache').stat().st_mtime_ns == made
    old = first.with_name(first.stem.split('-')[0] + '-00000000.sqlite')
    old.touch()
    first.unlink()
    cached(files, tmp_path / 'cache')
    assert [path.name for path in (tmp_path / 'cache').iterdir()] == [first.name]


def test_a_broken_file_is_refused_without_quoting_it(tmp_path):
    path = tmp_path / 'broken.nq'
    path.write_text('<urn:x:a> <urn:x:p> "77123"^^broken .\n', encoding='utf-8')
    with pytest.raises(ValueError, match='broken.nq: not valid N-Quads') as error:
        cached([path], tmp_path / 'cache')
    assert '77123' not in str(error.value) and not list((tmp_path / 'cache').glob('*'))
