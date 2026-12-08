"""Run the public command on a small invented release, never on source data."""
import json
from hashlib import sha256
from pathlib import Path
from shutil import copytree, ignore_patterns
import subprocess
import sys
import tomllib

import pytest


ROOT = Path(__file__).resolve().parent
VIEW = '''<urn:toy:held> <http://purl.org/dc/terms/accessRights> "care" <urn:toy:g> .
<urn:toy:held> <http://purl.org/dc/terms/subject> <urn:toy:source> <urn:toy:g> .
<urn:toy:plot> <http://www.w3.org/ns/prov#wasDerivedFrom> <urn:toy:source> <urn:toy:g> .
<urn:toy:bad> <http://purl.org/dc/terms/accessRights> "Care" <urn:toy:g> .
<urn:toy:alsoBad> <http://purl.org/dc/terms/accessRights> " CARE " <urn:toy:g> .
<urn:toy:age> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> <https://w3id.org/smn/EuropeanAgeNotation> <urn:toy:g> .
'''


def cli(view, output, cwd=ROOT.parent):
    return subprocess.run([sys.executable, '-m', 'competency.door', view, output],
                          cwd=cwd, capture_output=True, text=True)


def sandbox_register(folder):
    return copytree(ROOT, folder / 'competency', ignore=ignore_patterns('__pycache__', 'test_*.py'))


def test_release_report(tmp_path):
    view = tmp_path / 'toy.nq'
    view.write_text(VIEW)
    output = tmp_path / 'report'
    result = cli(view, output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'report.json').read_bytes())
    assert set(report['questions']) == {p.stem for p in (ROOT / 'questions').glob('*.toml')}
    hold = report['questions']['inherited-hold']
    assert hold['columns'] == ['item', 'upstream']
    assert hold['rows'] == [['<urn:toy:plot>', '<urn:toy:source>']]
    assert hold['answered_unchecked'] == []
    assert hold['targeted'] == ['<urn:toy:alsoBad>', '<urn:toy:bad>', '<urn:toy:held>', '<urn:toy:plot>']
    assert hold['conforming'] == ['<urn:toy:held>', '<urn:toy:plot>']
    assert hold['failing'] == ['<urn:toy:alsoBad>', '<urn:toy:bad>']
    assert hold['status'] == 'fails'
    assert hold['failures'] == [{'sourceShape': 'urn:smn:shape:inherited-hold:HoldLabel',
                                 'resultPath': ['http://purl.org/dc/terms/accessRights'], 'count': 2}]
    assert report['questions']['climate-index']['status'] == 'not checked'
    assert report['coverage']['unshaped'] == ['<urn:toy:age>']
    assert view.read_text() == VIEW
    retained = (output / 'report.json').read_bytes()
    assert cli(view, output).returncode != 0
    assert (output / 'report.json').read_bytes() == retained


def test_node_shape_focus_counts(tmp_path):
    view = tmp_path / 'toy.nq'
    view.write_text(VIEW)
    output = tmp_path / 'report'
    result = cli(view, output)
    assert result.returncode == 0, result.stderr
    hold = json.loads((output / 'report.json').read_bytes())['questions']['inherited-hold']
    # The held assessment is also a rights subject; no activity was checked.
    assert hold['focus_counts'] == {f'urn:smn:shape:inherited-hold:{shape}': n for shape, n in
                                    [('Assessment', 1), ('Rights', 3), ('Record', 1), ('Activity', 0)]}


@pytest.mark.parametrize('needle,replacement', [('"care"^^', '"Care"^^'), ('"CARE"', '"other"')])
def test_bad_control_writes_nothing(tmp_path, needle, replacement):
    package = sandbox_register(tmp_path)
    control = package / 'controls/hold-label.nq'
    control.write_text(control.read_text().replace(needle, replacement))
    view = tmp_path / 'view.nq'
    view.write_text(VIEW)
    result = cli(view, tmp_path / 'out', tmp_path)
    assert result.returncode != 0 and 'string control failed' in result.stderr
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('fault,error', [('orphan shape', 'shape files'), ('graph collision', 'reserved'),
                                        ('unbound answer', 'unbound answer subject')])
def test_inconsistent_inputs_fail_closed(tmp_path, fault, error):
    package = sandbox_register(tmp_path)
    view = tmp_path / 'view.nq'
    view.write_text(VIEW)
    if fault == 'orphan shape':
        (package / 'shapes/toy.ttl').write_text('')
    elif fault == 'graph collision':
        view.write_text(VIEW.replace('urn:toy:g', 'urn:smn:door:pinned-profile'))
    else:
        p = package / 'questions/inherited-hold.toml'
        p.write_text(p.read_text().replace('SELECT DISTINCT ?item', 'SELECT DISTINCT ?absent ?item')
                     .replace('answer_subject = "item"', 'answer_subject = "absent"'))
    result = cli(view, tmp_path / 'out', tmp_path)
    assert result.returncode != 0 and error in result.stderr
    assert not (tmp_path / 'out').exists()


def test_register_and_release_boundaries(tmp_path):
    # Add an invented question in a disposable register. Its first binding is
    # targeted, but the declared answer subject is checked only by another question.
    package = sandbox_register(tmp_path)
    hold = package / 'questions/inherited-hold.toml'
    pin = hold.read_text().split('[profile]\n')[1].split('\n[')[0]
    question = '''id = "toy"
answer_subject = "answer"
query = """SELECT ?first ?answer ?absent WHERE {
    VALUES ?duplicate { 1 2 } ?first <urn:toy:points> ?answer .
    <urn:toy:profile> <urn:toy:enables> ?first . OPTIONAL { ?answer <urn:toy:extra> ?absent }
}"""
'''
    (package / 'questions/toy.toml').write_text(question + '[profile]\n' + pin)
    (package / 'shapes/toy.ttl').write_text('''@prefix sh: <http://www.w3.org/ns/shacl#> .
        <urn:toy:Receiver> a sh:NodeShape ; sh:targetSubjectsOf <urn:toy:points> .''')
    pinned = tomllib.loads(pin)
    profile = package / 'snapshots' / pinned['commit'] / Path(pinned['file']).name
    old_digest = sha256(profile.read_bytes()).hexdigest()
    with profile.open('a') as f:
        f.write('\n<urn:toy:profile> <urn:toy:enables> <urn:toy:a>, <urn:toy:z> ; '
                '<http://www.w3.org/ns/sosa/observedProperty> <urn:toy:property> .\n')
    new_digest = sha256(profile.read_bytes()).hexdigest()
    for p in (package / 'questions').glob('*.toml'):
        p.write_text(p.read_text().replace(old_digest, new_digest))
    view = tmp_path / 'view.nq'
    view.write_text(VIEW + '''<urn:toy:z> <urn:toy:points> <urn:toy:bad> <urn:toy:g> .
<urn:toy:a> <urn:toy:points> <urn:toy:bad> <urn:toy:g> .
_:orphan <http://www.w3.org/ns/sosa/observedProperty> <urn:toy:other> <urn:toy:g> .
<urn:toy:age> <http://www.w3.org/ns/sosa/observedProperty> <urn:toy:other> <urn:toy:g> .
<urn:toy:literal> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> "https://w3id.org/salmon-demo-corpus/code/age-basis/toy" <urn:toy:g> .
<urn:toy:field> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> <https://w3id.org/salmon-demo-corpus/code/age-basis/toy> <urn:toy:g> .
<urn:toy:r> <http://www.w3.org/ns/dcat#qualifiedRelation> <urn:toy:link> <urn:toy:g> .
''')
    for out in ('a', 'b'):
        result = cli(view, tmp_path / out, tmp_path)
        assert result.returncode == 0, result.stderr
    assert (tmp_path / 'a/report.json').read_bytes() == (tmp_path / 'b/report.json').read_bytes()
    report = json.loads((tmp_path / 'a/report.json').read_bytes())
    toy = report['questions']['toy']
    assert toy['status'] == 'conforms'
    assert toy['answered_unchecked'] == ['<urn:toy:bad>']
    assert toy['rows'] == [[f'<urn:toy:{s}>', '<urn:toy:bad>', 'UNBOUND'] for s in 'aazz']
    coverage = report['coverage']
    assert coverage['unshaped'] == ['<urn:toy:age>', '<urn:toy:field>', '_:orphan']
    assert coverage['subjects'] == 7 and coverage['targeted'] == 4
    assert coverage['by_predicate']['sosa:observedProperty'] == {
        'subjects': 2, 'targeted': 0, 'unshaped': ['<urn:toy:age>', '_:orphan']}
    relation = report['questions']['related-releases']
    assert relation['failing'] == ['<urn:toy:link>', '<urn:toy:r>']
    assert {'sourceShape': 'urn:smn:shape:related-releases:Notation',
            'resultPath': ['http://www.w3.org/ns/dcat#hadRole', 'http://www.w3.org/2004/02/skos/core#notation'],
            'count': 1} in relation['failures']

    profile.write_bytes(profile.read_bytes() + b'\n')
    result = cli(view, tmp_path / 'broken', tmp_path)
    assert result.returncode != 0 and 'profile pin' in result.stderr
    assert not (tmp_path / 'broken').exists()