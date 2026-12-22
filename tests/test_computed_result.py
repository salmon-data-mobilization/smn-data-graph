import copy
import errno
import hashlib
import json
import os
import subprocess
import sys

import pytest
from pyoxigraph import RdfFormat, Store

from cohort.computed_result import CODE, FILES, build, publish

BASE = 'https://w3id.org/salmon-demo-corpus/'
RESULT = b'{"invented": "result", "difference": -0.25}\n'
QUERY = ('''
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX code: <https://w3id.org/salmon-demo-corpus/code/>
SELECT ?item ?question ?text ?result ?role ?pin ?approver ?day WHERE {
  ?item dct:type code:statement-kind\\/computed-result, code:claim-status\\/exploratory ;
        dct:subject ?question ; dct:description ?text ; prov:wasDerivedFrom ?result ; prov:wasGeneratedBy ?run .
  ?run prov:used ?pin ; prov:qualifiedUsage [ prov:entity ?pin ; prov:hadRole ?role ] .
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


def read_back(*graphs):
    """Load every graph into one store. For each statement, return what the query finds for it."""
    store = Store()
    for graph in graphs:
        store.load(graph.nquads(), format=RdfFormat.N_QUADS)
    found = {}
    for row in store.query(QUERY, use_default_graph_as_union=True):
        entry = found.setdefault(row['item'].value, dict(pins=set(), facts=set()))
        entry['pins'].add((row['role'].value.removeprefix(BASE + 'code/pin-role/'), row['pin'].value))
        entry['facts'].add(tuple(row[name].value for name in ('question', 'text', 'result', 'approver', 'day')))
    return found


def expected(made_up):
    pins = {(role, f"urn:sha256:{made_up[f'{role}_sha256']}") for role in FILES[1:]}
    pins |= {(role, f"{BASE}id/commit/git/{made_up['code_commits'][role]}") for role in CODE}
    return dict(pins=pins, facts={(f"{BASE}id/question/cohort/{made_up['question']}", made_up['statement'],
                                   f"urn:sha256:{made_up['result_sha256']}", made_up['approved_by'], made_up['approved_on'])})


def test_statement_links_the_question_every_pin_and_the_approver(result_file):
    statement, graph = build(record(), result_file)
    assert read_back(graph) == {statement: expected(record())}
    assert {quad.graph_name.value for quad in graph} == {BASE + 'graph/computed-result/toy-lantern-question/provenance'}
    assert graph.nquads() == build(record(), result_file)[1].nquads()
    assert statement != build(record(statement='Exploratory: another invented wording.'), result_file)[0]
    assert b'verified' not in graph.nquads().lower() and b'reviewStatus' not in graph.nquads()


def one_store(result_file, *records):
    built = [build(made_up, result_file) for made_up in records]
    return read_back(*(graph for _, graph in built)), {statement: expected(made_up) for (statement, _), made_up
                                                       in zip(built, records, strict=True)}


def test_a_commit_keeps_its_role_in_each_statement_of_one_store(result_file):
    shared = '4' * 40
    found, wanted = one_store(result_file,
                              record(code_commits=dict(bundle_exporter=shared, model_runner='2' * 40, members='3' * 40)),
                              record(code_commits=dict(bundle_exporter='5' * 40, model_runner=shared, members='3' * 40)))
    assert found == wanted and len(wanted) == 2


def test_approvers_with_different_recorded_names_stay_apart_in_one_store(result_file):
    found, wanted = one_store(result_file, *(record(approved_by=name) for name in ('Ada Li', 'Ada-Li', 'ada li')))
    assert found == wanted and len(wanted) == 3


def without(*path):
    changed = copy.deepcopy(record())
    target = changed
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return changed


PINS = [(f'{role}_sha256',) for role in FILES] + [('code_commits', role) for role in CODE]


@pytest.mark.parametrize('path', PINS + [('code_commits',), ('claim_status',), ('question',), ('statement',), ('approved_by',), ('approved_on',)])
def test_refuses_a_record_without_a_pin_or_a_field(result_file, path):
    with pytest.raises(ValueError, match='expected exactly'):
        build(without(*path), result_file)


@pytest.mark.parametrize('changes,message', [
    (dict(claim_status='verified'), 'only exploratory'), (dict(claim_status='confirmatory'), 'only exploratory'),
    (dict(claim_status=''), 'only exploratory'), (dict(bundle_contract_sha256=''), 'bundle_contract_sha256'),
    (dict(release_manifest_sha256='C' * 64), 'release_manifest_sha256'), (dict(result_sha256='a' * 63), 'result_sha256: expected'),
    (dict(result_sha256='a' * 64), 'result file differs'),
    (dict(code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 7, members='3' * 40)), 'code_commits.model_runner'),
    (dict(code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 40, members=None)), 'code_commits.members'),
    (dict(code_commits=dict(bundle_exporter='A' * 40, model_runner='2' * 40, members='3' * 40)), 'code_commits.bundle_exporter'),
    (dict(code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 40, members='3' * 40, other='4' * 40)), 'code_commits: expected exactly'),
    (dict(approved_by=' Ada Example'), 'approved_by'), (dict(statement='An invented statement.\n'), 'statement'),
    (dict(approved_by=' '), 'approved_by'), (dict(statement=''), 'statement'), (dict(approved_on='2001-02-30'), 'not a calendar date'),
    (dict(approved_on='yesterday'), 'approved_on'), (dict(question='Toy Question'), 'question'), (dict(holds='none'), 'expected exactly'),
])
def test_refuses_a_wrong_status_a_malformed_pin_or_another_result_file(result_file, changes, message):
    with pytest.raises(ValueError, match=message):
        build(record(**changes), result_file)


def run_command(tmp_path, made_up, result_file):
    source = tmp_path / 'record.json'
    source.write_text(json.dumps(made_up), encoding='utf-8')
    return subprocess.run([sys.executable, '-m', 'cohort.computed_result', str(source), str(result_file), str(tmp_path / 'statement.nq')],
                          capture_output=True, text=True)


@pytest.mark.parametrize('name', [os.devnull, 'a-folder', 'missing.json'])
def test_command_refuses_a_result_that_is_not_a_regular_file(tmp_path, name):
    # The null device reads as an empty file, so its hash alone would pass.
    (tmp_path / 'a-folder').mkdir()
    refused = run_command(tmp_path, record(result_sha256=hashlib.sha256(b'').hexdigest()), tmp_path / name)
    assert refused.returncode == 1 and 'refused: the result file is missing or is not a regular file' in refused.stderr
    assert not (tmp_path / 'statement.nq').exists()


@pytest.mark.parametrize('made_up,message', [
    (without('release_manifest_sha256'), 'expected exactly the fields'), (record(result_sha256='a' * 64), 'result file differs'),
    (record(code_commits=dict(bundle_exporter='1' * 40, model_runner='2' * 7, members='3' * 40)), 'code_commits.model_runner')])
def test_command_refuses_a_bad_pin_and_writes_nothing(tmp_path, result_file, made_up, message):
    refused = run_command(tmp_path, made_up, result_file)
    assert refused.returncode == 1 and refused.stderr.startswith('refused: ') and message in refused.stderr
    assert not (tmp_path / 'statement.nq').exists()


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


def test_a_failed_write_leaves_no_file_and_does_not_block_a_retry(tmp_path, result_file):
    resource = pytest.importorskip('resource')
    source, output = tmp_path / 'record.json', tmp_path / 'statement.nq'
    source.write_text(json.dumps(record()), encoding='utf-8')
    command = [sys.executable, '-B', '-m', 'cohort.computed_result', str(source), str(result_file), str(output)]
    # The statement is longer than 128 bytes, so the write stops part of the way through.
    limited = subprocess.run(command, capture_output=True, text=True,
                             preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (128, 128)))
    assert limited.returncode != 0 and f'Errno {errno.EFBIG}' in limited.stderr
    assert sorted(path.name for path in tmp_path.iterdir()) == ['record.json', 'result.json']
    assert subprocess.run(command, capture_output=True).returncode == 0
    assert output.read_bytes() == build(record(), result_file)[1].nquads()


def test_a_cleanup_error_after_publication_does_not_fail_the_command(tmp_path, monkeypatch):
    # Once the link exists the file is published; an error while removing the temporary folder must not report failure.
    def refuse(*args, **kwargs):
        raise OSError(errno.EMFILE, 'Too many open files')
    monkeypatch.setattr(os, 'rmdir', refuse)
    publish(b'complete', tmp_path / 'statement.nq')
    assert (tmp_path / 'statement.nq').read_bytes() == b'complete'
