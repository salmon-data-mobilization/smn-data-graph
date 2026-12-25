"""Run each CLI contract mutant in a fresh copy, against invented views only."""
from pathlib import Path
from shutil import copytree, ignore_patterns
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent
REPORT = 'test_release_report'
HIERARCHY = 'test_class_hierarchy'
SOURCES = 'test_both_ontologies_give_edges'
SCOPE = 'test_register_and_release_boundaries'
CONTROL = 'test_bad_control_writes_nothing'
INPUT = 'test_inconsistent_inputs_fail_closed'
PARITY = 'test_engine_parity.py::test_engine_parity[abundance-error]'
ORPHAN = 'test_shapes.py::test_shape_cases[abundance-error]'
ABUNDANCE = ('?this dct:subject ?item . ?item sosa:observedProperty ?v . '
             '{ ?v iadopt:hasProperty/rdf:type?/rdfs:subClassOf* smn:Abundance } UNION '
             '{ ?v rdf:type/rdfs:subClassOf* smn:Abundance . FILTER NOT EXISTS { ?v iadopt:hasProperty ?stated } }')
MUTANTS = [
    ('zero targets conform', "'not checked' if not targets", "'conforms' if not targets", REPORT),
    ('only failing nodes targeted', "'targeted': names(targets)", "'targeted': names(failures)", REPORT),
    ('failures counted as conforming', 'names(targets - failures)', 'names(targets)', REPORT),
    ('failing record omitted', "'failing': names(failures)", "'failing': []", REPORT),
    ('source shape lost', 'dict(sourceShape=source,', "dict(sourceShape='unknown',", REPORT),
    ('failure groups not counted', 'count=count)', 'count=1)', REPORT),
    ('path order lost', 'resultPath=steps', 'resultPath=steps[::-1]', SCOPE),
    ('mixed reader', 'Graph(store=OxigraphStore(store=store), identifier=DATASET_DEFAULT_GRAPH_ID)',
     "Graph().parse(ROOT / 'shapes' / f'{key}.ttl')", REPORT),
    ('failed control ignored', "raise ValueError('string control failed: unexpected hold-label targets or violations')",
     'return', CONTROL),
    ('output created before controls', '    string_controls()', '    output.mkdir()\n    string_controls()', CONTROL),
    ('validation skipped', 'return targets, failures, groups', 'return targets, set(), Counter()', REPORT),
    ('query skipped', 'for row in result:', 'for row in []:', REPORT),
    ('duplicate answers collapsed', "'rows': sorted(rows)", "'rows': sorted(set(map(tuple, rows)))", SCOPE),
    ('unbound cell replaced', "else 'UNBOUND'", "else ''", SCOPE),
    ('answer taken from first column', "row[question['answer_subject']]", 'row[0]', SCOPE),
    ('other question covers answer', "result = {'questions': reports", "for q in reports.values():\n"
     "            q['answered_unchecked'] = sorted(set(q['answered']) - targeted)\n        result = {'questions': reports", SCOPE),
    ('unshaped record omitted', 'sorted(candidates - targets)', '[]', SCOPE),
    ('failed target counted as unchecked', 'targeted.update(n.n3() for n in nodes)',
     "targeted.update(reports[key]['conforming'])", SCOPE),
    ('age literals counted as assignments', 'FILTER(isIRI(?o) &&', 'FILTER(true &&', SCOPE),
    ('observed properties omitted', "'sosa:observedProperty')}", "'rdf:type')}", SCOPE),
    ('profile counted as release', ' if g not in RESERVED', '', SCOPE),
    ('profile not loaded', 'store.load(profile, RdfFormat.TURTLE, to_graph=PROFILE)', 'pass', SCOPE),
    ('profile digest ignored', "sha256(profile).hexdigest() != pin['sha256']", 'False', SCOPE),
    ('blank nodes randomly renamed', 'rename_blank_nodes=False', 'rename_blank_nodes=True', SCOPE),
    ('orphan shape ignored', 'if not questions or set(questions) !=', 'if not questions and set(questions) !=', INPUT),
    ('register overwrites release graph', 'if any(store.contains_named_graph(g) for g in RESERVED):', 'if False:', INPUT),
    ('hierarchy overwrites release graph', 'contains_named_graph(g) for g in RESERVED)', 'contains_named_graph(g) for g in [PROFILE])', INPUT),
    ('class hierarchy not loaded', 'store.extend(class_hierarchy())', 'pass', HIERARCHY),
    ('smn hierarchy not loaded', "'snapshots/class-hierarchy.json').read_bytes()):", "'snapshots/class-hierarchy.json').read_bytes())[1:]:", SOURCES),
    ('gcdfo hierarchy not loaded', "'snapshots/class-hierarchy.json').read_bytes()):", "'snapshots/class-hierarchy.json').read_bytes())[:1]:", SOURCES),
    ('restriction loaded as a class', 'BlankNode not in (type(q.subject), type(q.object))', 'True', SOURCES),
    ('hierarchy digest ignored', "sha256(data).hexdigest() != pin['sha256']", 'False', HIERARCHY),
    ('whole ontology loaded', 'if q.predicate.value == str(RDFS.subClassOf)', 'if True', HIERARCHY),
    ('unbound answer accepted', 'if subject is None:', 'if False:', INPUT),
    ('input rewritten', 'load_view(writer, file)', "load_view(writer, file)\n            view.write_bytes(b'')", REPORT),
    ('earlier report overwritten', "raise FileExistsError('use a new output directory')",
     "(output / 'report.json').unlink()\n        output.rmdir()", REPORT),
    ('idle node shape hidden', 'in by_shape.items()}', 'in by_shape.items() if nodes}', 'test_node_shape_focus_counts'),
    ('uncorrelated error target', 'FILTER(NOT EXISTS { ?this dct:subject ?item } ||\n         EXISTS { ' + ABUNDANCE + ' })',
     '{ FILTER NOT EXISTS { ?this dct:subject ?item } }\n  UNION { ' + ABUNDANCE + ' }', ORPHAN, 'shapes/abundance-error.ttl'),
    # RDFLib passes ?this into the first branch of this shorter form and Oxigraph does not.
    ('engine-dependent error target', 'FILTER(NOT EXISTS { ?this dct:subject ?item } ||\n         EXISTS { ' + ABUNDANCE + ' })',
     '{ FILTER NOT EXISTS { ?this dct:subject ?item } }\n  UNION { ?this dct:subject/sosa:observedProperty/iadopt:hasProperty/rdf:type?/rdfs:subClassOf* smn:Abundance }',
     PARITY, 'shapes/abundance-error.ttl'),
    ('door reports conforming nodes as targets', "'targeted': names(targets)", "'targeted': names(targets - failures)", PARITY),
    ('door loses one failing node', "'failing': names(failures)", "'failing': names(failures)[1:]", PARITY),
    ('door undercounts violations', 'count=count)', 'count=count-1)', PARITY),
    ('door reorders SELECT columns', 'list(map(str, result.vars))', 'list(map(str, reversed(result.vars)))', PARITY),
    ('door repeats a SELECT row', "'rows': sorted(rows)", "'rows': sorted(rows + rows[:1])", PARITY),
]


def check(folder, *tests):
    return subprocess.run([sys.executable, '-m', 'pytest', '-q', *tests], cwd=folder,
                          capture_output=True, text=True)


def run():
    baseline = check(ROOT.parent, 'competency/test_door.py', 'competency/test_engine_parity.py')
    if baseline.returncode:
        raise RuntimeError(baseline.stdout + baseline.stderr)
    for name, before, after, witness, *file in MUTANTS:
        with TemporaryDirectory() as directory:
            package = copytree(ROOT, Path(directory) / 'competency', ignore=ignore_patterns('__pycache__'))
            path = package / (file[0] if file else 'door.py')
            text = path.read_text()
            if text.count(before) != 1:
                raise ValueError(f'{name}: mutation site changed')
            path.write_text(text.replace(before, after))
            test = 'competency/' + (witness if '::' in witness else 'test_door.py::' + witness)
            result = check(directory, test)
            if result.returncode != 1 or f'FAILED {test}' not in result.stdout:
                raise RuntimeError(f'{name}: no witness\n{result.stdout}{result.stderr}')
            print(f'killed: {name} ({witness})', flush=True)


if __name__ == '__main__':
    run()