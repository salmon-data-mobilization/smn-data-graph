import copy
import hashlib
import json
import subprocess
import sys

import pytest
from pyoxigraph import RdfFormat, Store

from cohort.computed_result import CODE, FILES, build

RESULT = b'{"invented": "result", "difference": -0.25}\n'
ROLES = ('''
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX code: <https://w3id.org/salmon-demo-corpus/code/>
SELECT ?question ?text ?role ?pin ?approver ?day WHERE {
  ?item dct:type code:statement-kind\\/computed-result, code:claim-status\\/exploratory ;
        dct:subject ?question ; dct:description ?text .
  { ?item prov:wasDerivedFrom ?pin } UNION { ?item prov:wasGeneratedBy/prov:used ?pin }
  ?pin dct:type ?role .
  ?approval prov:used ?item ; dct:type code:approval\\/statement-text ; dct:date ?day ;
            prov:wasAssociatedWith/foaf:name ?approver .
}''')


def record(**changes):
    """An invented result of an invented question. No value comes from a release, a bundle or a study."""
    made_up = dict(
        question='toy-lantern-question', claim_status='exploratory', approved_by='Ada Example', approved_on='2001-02-03',
        statement='Exploratory: in these invented years, the paper lantern added no skill.',
        result_sha256=hashlib.sha256(RESULT).hexdigest(), bundle_contract_sha256='b' * 64, release_manifest_sha256='c' * 64,
        code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 40, members='3' * 40))
    return made_up | changes


@pytest.fixture
def result_file(tmp_path):
    path = tmp_path / 'result.json'
    path.write_bytes(RESULT)
    return path


def test_statement_links_the_question_every_pin_and_the_approver(result_file):
    statement, graph = build(record(), result_file)
    store = Store()
    store.load(graph.nquads(), format=RdfFormat.N_QUADS)
    rows = list(store.query(ROLES, use_default_graph_as_union=True))
    pins = {row['role'].value.rsplit('/', 1)[1]: row['pin'].value for row in rows}
    made_up = record()
    assert pins == {
        **{role: f"urn:sha256:{made_up[f'{role}_sha256']}" for role in FILES},
        **{role: f"https://w3id.org/salmon-demo-corpus/id/commit/git/{made_up['code_commits'][role]}" for role in CODE}}
    assert {(row['question'].value, row['text'].value, row['approver'].value, row['day'].value) for row in rows} == {
        ('https://w3id.org/salmon-demo-corpus/id/question/cohort/toy-lantern-question', made_up['statement'],
         'Ada Example', '2001-02-03')}
    assert {quad.graph_name.value for quad in graph} == {
        'https://w3id.org/salmon-demo-corpus/graph/computed-result/toy-lantern-question/provenance'}
    assert graph.nquads() == build(record(), result_file)[1].nquads()
    assert statement != build(record(statement='Exploratory: another invented wording.'), result_file)[0]
    assert b'verified' not in graph.nquads().lower() and b'reviewStatus' not in graph.nquads()


def without(*path):
    changed = copy.deepcopy(record())
    target = changed
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return changed


PINS = [(f'{role}_sha256',) for role in FILES] + [('code_commits', role) for role in CODE]


@pytest.mark.parametrize('path', PINS + [('code_commits',), ('question',), ('statement',), ('approved_by',), ('approved_on',)])
def test_refuses_a_record_without_a_pin_or_a_field(result_file, path):
    with pytest.raises(ValueError, match='expected exactly'):
        build(without(*path), result_file)


@pytest.mark.parametrize('changes,message', [
    (dict(claim_status='verified'), 'only exploratory'), (dict(claim_status='confirmatory'), 'only exploratory'),
    (dict(claim_status=''), 'only exploratory'), (dict(bundle_contract_sha256=''), 'bundle_contract_sha256'),
    (dict(release_manifest_sha256='C' * 64), 'release_manifest_sha256'), (dict(result_sha256='a' * 63), 'result_sha256'),
    (dict(result_sha256='a' * 64), 'result file differs'),
    (dict(code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 7, members='3' * 40)), 'code_commits.model_runner'),
    (dict(code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 40, members=None)), 'code_commits.members'),
    (dict(approved_by=' '), 'approved_by'), (dict(statement=''), 'statement'), (dict(approved_on='2001-02-30'), 'not a calendar date'),
    (dict(approved_on='yesterday'), 'approved_on'), (dict(question='Toy Question'), 'question'), (dict(holds='none'), 'expected exactly'),
])
def test_refuses_a_wrong_status_a_malformed_pin_or_another_result_file(result_file, changes, message):
    with pytest.raises(ValueError, match=message):
        build(record(**changes), result_file)


def test_command_writes_a_new_file_and_never_replaces_one(tmp_path, result_file):
    source, output = tmp_path / 'record.json', tmp_path / 'statement.nq'
    source.write_text(json.dumps(record()), encoding='utf-8')
    command = [sys.executable, '-m', 'cohort.computed_result', str(source), str(result_file), str(output)]
    first = subprocess.run(command, capture_output=True, text=True)
    assert first.returncode == 0 and json.loads(first.stdout)['output'] == str(output)
    written = output.read_bytes()
    assert written == build(record(), result_file)[1].nquads() and 'lantern' not in first.stdout
    assert subprocess.run(command, capture_output=True).returncode != 0 and output.read_bytes() == written
    source.write_text(json.dumps(record(claim_status='verified')), encoding='utf-8')
    refused = subprocess.run([*command[:-1], str(tmp_path / 'other.nq')], capture_output=True, text=True)
    assert refused.returncode == 1 and 'refused: claim_status' in refused.stderr and not (tmp_path / 'other.nq').exists()
