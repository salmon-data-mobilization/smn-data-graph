"""Invented releases and records only. Assert what the page can receive, not how the drawing looks."""

import http.client
import json
import re
import threading
from pathlib import Path

import pytest
from test_computed_result import RESULT, record
from test_rdf_view import EXP, INDEX, NATIVE, OBS, OTHER, release

from cohort.computed_result import build as state
from cohort.rdf_view import project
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

    def get(path, host='127.0.0.1'):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        connection.request('GET', path, headers={'Host': host})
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


def test_an_unknown_literal_is_hidden(tmp_path):
    path = tmp_path / 'other.nq'
    path.write_text('<urn:x:a> <urn:x:p> "77123" .\n<urn:x:a> <http://purl.org/dc/terms/description> "about 77123 fish" .\n'
                    '<urn:x:a> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> "77123" .\n', encoding='utf-8')
    graph = Graph(cached([path], tmp_path / 'cache'))
    only, = graph.search('urn:x:a')
    assert '77123' not in json.dumps([graph.start(), graph.node(only['id'])]) and not graph.search('77123')
    assert json.dumps(graph.node(only['id'], values=True)).count('77123') >= 3


def test_only_this_computer_gets_an_answer(fetch):
    status, page, headers = fetch('/')
    assert status == 200 and "default-src 'none'" in headers['Content-Security-Policy'] and headers['Cache-Control'] == 'no-store'
    assert fetch('/api/start', host='evil.example')[0] == 403 and fetch('/api/start', host='localhost:9')[0] == 200
    for path in ('/api/none', '/api/node?id=999999', '/api/node?id=x', '/api/rows?filters=999999', '/../index.py', '/index.py'):
        assert fetch(path)[0] == 404
    folder = Path(__file__).resolve().parents[1] / 'cohort' / 'visualizer'
    for name in ('page.html', 'page.css', 'page.js', 'drawing.js'):  # no address of another host is in the page
        assert not re.search('(https?:)?//[a-z0-9]', re.sub('(?m)//? .*$', '', (folder / name).read_text(encoding='utf-8')))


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
