"""Run the public command on a small invented release, never on source data."""
import json
from hashlib import sha256
from pathlib import Path
from shutil import copytree, ignore_patterns
import subprocess
import sys
import tomllib

import pytest
from pyoxigraph import BlankNode

import door


ROOT = Path(__file__).resolve().parent
VIEW = '''<urn:toy:held> <http://purl.org/dc/terms/accessRights> "care" <urn:toy:g> .
<urn:toy:held> <http://purl.org/dc/terms/subject> <urn:toy:source> <urn:toy:g> .
<urn:toy:plot> <http://www.w3.org/ns/prov#wasDerivedFrom> <urn:toy:source> <urn:toy:g> .
<urn:toy:bad> <http://purl.org/dc/terms/accessRights> "Care" <urn:toy:g> .
<urn:toy:alsoBad> <http://purl.org/dc/terms/accessRights> " CARE " <urn:toy:g> .
<urn:toy:age> <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> <https://w3id.org/smn/EuropeanAgeNotation> <urn:toy:g> .
'''
# The ontology supplies every subclass edge; the view states none. A habitat unit is not a reporting group,
# and a population is not one fish.
SUBCLASS_VIEW = '''<urn:toy:unit> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://w3id.org/gcdfo/salmon#ConservationUnit> <urn:toy:g> .
<urn:toy:habitat> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://w3id.org/smn/HabitatUnit> <urn:toy:g> .
<urn:toy:fish> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <http://rs.tdwg.org/dwc/terms/Organism> <urn:toy:g> .
<urn:toy:population> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://w3id.org/smn/Population> <urn:toy:g> .
<urn:toy:model> <http://purl.org/dc/terms/source> <urn:toy:baseline> <urn:toy:g> .
''' + ''.join(f'''<urn:toy:{v}> <https://w3id.org/iadopt/ont/hasProperty> <https://w3id.org/smn/profile/integration-harness/StockAssignmentProbability> <urn:toy:g> .
<urn:toy:{v}> <https://w3id.org/iadopt/ont/hasContextObject> <urn:toy:{group}> <urn:toy:g> .
<urn:toy:{item}> <http://www.w3.org/ns/sosa/observedProperty> <urn:toy:{v}> <urn:toy:g> .
<urn:toy:{item}> <http://www.w3.org/ns/sosa/hasFeatureOfInterest> <urn:toy:{feature}> <urn:toy:g> .
<urn:toy:{item}> <http://www.w3.org/ns/sosa/usedProcedure> <urn:toy:model> <urn:toy:g> .
<urn:toy:{item}> <http://www.w3.org/ns/sosa/hasSimpleResult> "0.4"^^<http://www.w3.org/2001/XMLSchema#decimal> <urn:toy:g> .
''' for item, v, group, feature in [('assignment', 'v', 'unit', 'fish'), ('near', 'w', 'habitat', 'fish'),
                                   ('pooled', 'v', 'unit', 'population')]) + ''.join(f'''<urn:toy:{v}> <https://w3id.org/iadopt/ont/hasProperty> <https://w3id.org/smn/Abundance> <urn:toy:g> .
<urn:toy:{v}> <https://w3id.org/iadopt/ont/hasObjectOfInterest> <https://w3id.org/{entity}> <urn:toy:g> .
''' for v, entity in [('groupCount', 'smn/SalmonPopulationGroup'), ('fishCount', 'smn/SalmonIndividual'),
                    ('populationCount', 'smn/Population'), ('unitCount', 'gcdfo/salmon#ConservationUnit')])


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


def test_both_ontologies_give_edges():
    # gcdfo.ttl repeats some smn edges, so an answer alone cannot show that the smn file was read.
    edges = {(e.subject.value, e.object.value) for e in door.class_hierarchy()}
    assert ('https://w3id.org/smn/Abundance', 'https://w3id.org/smn/Characteristic') in edges  # only in smn.ttl
    assert ('https://w3id.org/gcdfo/salmon#ConservationUnit',
            'https://w3id.org/smn/ReportingOrManagementStratum') in edges  # only in gcdfo.ttl
    # A restriction is a blank node: it says what an instance must have and names no wider class.
    assert not any(BlankNode in (type(e.subject), type(e.object)) for e in door.class_hierarchy())


def test_class_hierarchy(tmp_path):
    # Give one real class a hold in a disposable snapshot. It must not become a record.
    package = sandbox_register(tmp_path)
    pins = package / 'snapshots/class-hierarchy.json'
    pin = next(p for p in json.loads(pins.read_bytes()) if p['source'] == 'gcdfo')
    ontology = package / 'snapshots' / pin['commit'] / Path(pin['file']).name
    with ontology.open('a') as f:
        f.write('\n<https://w3id.org/gcdfo/salmon#ConservationUnit> <http://purl.org/dc/terms/accessRights> "care" .\n')
    pins.write_text(pins.read_text().replace(pin['sha256'], sha256(ontology.read_bytes()).hexdigest()))
    view = tmp_path / 'view.nq'
    view.write_text(SUBCLASS_VIEW)
    result = cli(view, tmp_path / 'out', tmp_path)
    assert result.returncode == 0, result.stderr
    questions = json.loads((tmp_path / 'out/report.json').read_bytes())['questions']
    stock = questions.pop('stock-assignment')
    assert stock['rows'] == [[f'<urn:toy:{s}>' for s in ('assignment', 'fish', 'unit', 'baseline', 'model')] +
                             ['"0.4"^^<http://www.w3.org/2001/XMLSchema#decimal>']]
    assert stock['conforming'] == ['<urn:toy:assignment>'] and stock['failing'] == ['<urn:toy:near>', '<urn:toy:pooled>']
    assert stock['failures'] == [
        {'sourceShape': 'urn:smn:shape:stock-assignment:Fish', 'count': 1,
         'resultPath': ['http://www.w3.org/ns/sosa/hasFeatureOfInterest']},
        {'sourceShape': 'urn:smn:shape:stock-assignment:Group', 'count': 1,
         'resultPath': ['http://www.w3.org/ns/sosa/observedProperty', 'https://w3id.org/iadopt/ont/hasContextObject']}]
    groups = questions.pop('group-abundance')
    assert groups['rows'] == [['<urn:toy:groupCount>', '<https://w3id.org/smn/SalmonPopulationGroup>']]
    # Neither ontology puts smn:Population or gcdfo:ConservationUnit under smn:SalmonGroup, so
    # populationCount and unitCount are neither found nor checked.
    assert groups['conforming'] == ['<urn:toy:groupCount>'] and groups['failing'] == ['<urn:toy:fishCount>']
    assert {key: (q['rows'], q['targeted']) for key, q in questions.items() if q['rows'] or q['targeted']} == {}

    ontology.write_bytes(ontology.read_bytes() + b'\n')
    result = cli(view, tmp_path / 'broken', tmp_path)
    assert result.returncode != 0 and 'class hierarchy pin mismatch' in result.stderr
    assert not (tmp_path / 'broken').exists()


@pytest.mark.parametrize('fault,error', [('orphan shape', 'shape files'), ('profile collision', 'reserved'),
                                        ('hierarchy collision', 'reserved'),
                                        ('unbound answer', 'unbound answer subject')])
def test_inconsistent_inputs_fail_closed(tmp_path, fault, error):
    package = sandbox_register(tmp_path)
    view = tmp_path / 'view.nq'
    view.write_text(VIEW)
    if fault == 'orphan shape':
        (package / 'shapes/toy.ttl').write_text('')
    elif fault.endswith('collision'):
        graph = 'pinned-profile' if fault.startswith('profile') else 'class-hierarchy'
        view.write_text(VIEW.replace('urn:toy:g', 'urn:smn:door:' + graph))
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