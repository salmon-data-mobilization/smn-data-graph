"""Run the competency register on one local N-Quads release view."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

from oxrdflib import OxigraphStore
from pyoxigraph import BlankNode, DefaultGraph, NamedNode, Quad, RdfFormat, Store, parse
from pyshacl import ShapesGraph, validate
from rdflib import Dataset, Graph, RDF, RDFS, SH, URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID


ROOT = Path(__file__).resolve().parent
PROFILE = NamedNode('urn:smn:door:pinned-profile')
HIERARCHY = NamedNode('urn:smn:door:class-hierarchy')
RESERVED = {PROFILE, HIERARCHY}
PREFIXES = json.loads((ROOT / 'prefixes.json').read_bytes())
SPARQL = ''.join(f'PREFIX {k}: <{v}>\n' for k, v in PREFIXES.items())
CANDIDATES = {p: f'?s {p} ?o' for p in (
    'dcat:qualifiedRelation', 'dct:accessRights', 'prov:wasGeneratedBy', 'sosa:observedProperty')}
CANDIDATES['rdf:value (age notation/basis)'] = '''?s rdf:value ?o . FILTER(isIRI(?o) &&
    (?o IN (smn:EuropeanAgeNotation, smn:GilbertRichAgeNotation) ||
    STRSTARTS(STR(?o), "https://w3id.org/salmon-demo-corpus/code/age-basis/")))'''


def load_view(store, file):
    # Preserve N-Quads blank-node labels across runs; never rewrite input bytes.
    store.bulk_extend(parse(file, RdfFormat.N_QUADS, rename_blank_nodes=False))


def class_hierarchy():
    """Read the asserted subclass edges between named classes from the pinned smn and gcdfo files.

    The rest of each file stays out of the store, so no ontology term becomes a record or an answer.
    """
    edges = set()
    for pin in json.loads((ROOT / 'snapshots/class-hierarchy.json').read_bytes()):
        data = (ROOT / 'snapshots' / pin['commit'] / Path(pin['file']).name).read_bytes()
        if sha256(data).hexdigest() != pin['sha256']:
            raise ValueError(f"{pin['source']}: class hierarchy pin mismatch")
        edges.update(Quad(q.subject, q.predicate, q.object, HIERARCHY) for q in parse(data, RdfFormat.TURTLE)
                     if q.predicate.value == str(RDFS.subClassOf)
                     and BlankNode not in (type(q.subject), type(q.object)))
    return edges


def load_register(store, profile):
    if any(store.contains_named_graph(g) for g in RESERVED):
        raise ValueError('release graph collides with a reserved register graph')
    store.load(profile, RdfFormat.TURTLE, to_graph=PROFILE)
    store.extend(class_hierarchy())


def dataset(store):
    return Dataset(store=OxigraphStore(store=store), default_union=True)


def shape_graph(key):
    store = Store()
    store.load(path=ROOT / 'shapes' / f'{key}.ttl', format=RdfFormat.TURTLE)
    return Graph(store=OxigraphStore(store=store), identifier=DATASET_DEFAULT_GRAPH_ID)


def focus_sets(data, shapes):
    """Use pySHACL's target resolver, not the query answers or the violations."""
    targets = {}
    for shape in ShapesGraph(shapes).shapes:
        if (shape.node, RDF.type, SH.NodeShape) in shapes:
            shape.set_advanced(True)
            targets[shape.node] = shape.focus_nodes(data)
    return targets


def validate_shape(data, key):
    shapes = shape_graph(key)
    by_shape = focus_sets(data, shapes)
    targets = set().union(*by_shape.values())
    ok, report, _ = validate(data, shacl_graph=shapes, advanced=True, inference='none',
                             do_owl_imports=False, inplace=True)
    if not isinstance(report, Graph):
        raise ValueError(f'{key}: no SHACL report: {report}')
    failures, groups = set(), Counter()
    for result in report.objects(None, SH.result):
        focus, source, path = (report.value(result, p, any=False) for p in
                               (SH.focusNode, SH.sourceShape, SH.resultPath))
        steps = [path] if isinstance(path, URIRef) else list(report.items(path))
        if focus not in targets or not isinstance(source, URIRef) or not steps or not all(
                isinstance(p, URIRef) for p in steps):
            raise ValueError(f'{key}: unexpected SHACL result structure')
        failures.add(focus)
        groups[str(source), tuple(map(str, steps))] += 1
    if ok != (not failures):
        raise ValueError(f'{key}: SHACL verdict disagrees with results')
    counts = {str(shape): len(nodes) for shape, nodes in by_shape.items()}
    return targets, failures, groups, counts


def string_controls():
    store = Store()
    with (ROOT / 'controls/hold-label.nq').open('rb') as file:
        load_view(store, file)
    targets, failures, groups, _ = validate_shape(dataset(store), 'inherited-hold')
    bad = {'case', 'padded', 'tagged', 'iri'}
    expected = {URIRef('urn:toy:' + s) for s in bad}
    expected_group = ('urn:smn:shape:inherited-hold:HoldLabel', (PREFIXES['dct'] + 'accessRights',))
    if (targets != {URIRef('urn:toy:' + s) for s in bad | {'plain', 'typed', 'other'}} or failures != expected or
            set(groups) != {expected_group}):
        raise ValueError('string control failed: unexpected hold-label targets or violations')


def register():
    questions = {p.stem: tomllib.loads(p.read_text(encoding='utf-8'))
                 for p in sorted((ROOT / 'questions').glob('*.toml'))}
    if not questions or set(questions) != {p.stem for p in (ROOT / 'shapes').glob('*.ttl')}:
        raise ValueError('questions and shape files do not match')
    pins = [q['profile'] for q in questions.values()]
    pin = pins[0]
    profile = (ROOT / 'snapshots' / pin['commit'] / Path(pin['file']).name).read_bytes()
    if not all(p == pin for p in pins) or sha256(profile).hexdigest() != pin['sha256']:
        raise ValueError('expected a common, hash-checked profile pin')
    return questions, profile


def question_report(data, key, question):
    targets, failures, groups, counts = validate_shape(data, key)
    result = data.query(SPARQL + question['query'])
    rows, answered = [], set()
    for row in result:
        subject = row[question['answer_subject']]
        if subject is None:
            raise ValueError(f'{key}: unbound answer subject')
        answered.add(subject)
        rows.append([t.n3() if t is not None else 'UNBOUND' for t in row])

    def names(nodes):
        return sorted(n.n3() for n in nodes)

    return targets, {
        'columns': list(map(str, result.vars)), 'rows': sorted(rows), 'focus_counts': counts,
        'status': 'not checked' if not targets else ('fails' if failures else 'conforms'),
        'targeted': names(targets), 'conforming': names(targets - failures), 'failing': names(failures),
        'answered': names(answered), 'answered_unchecked': names(answered - targets),
        'failures': [dict(sourceShape=source, resultPath=steps, count=count)
                     for (source, steps), count in sorted(groups.items())],
    }


def coverage(store, targets):
    # Only the release contributes candidates, even though the questions and shapes see the register graphs.
    graphs = [DefaultGraph(), *(g for g in store.named_graphs() if g not in RESERVED)]
    by_predicate, candidates = {}, set()
    for predicate, pattern in CANDIDATES.items():
        result = store.query(SPARQL + 'SELECT DISTINCT ?s WHERE { ' + pattern + ' }', default_graph=graphs)
        subjects = {str(row['s']) for row in result}
        candidates.update(subjects)
        by_predicate[predicate] = {'subjects': len(subjects), 'targeted': len(subjects & targets),
                                   'unshaped': sorted(subjects - targets)}
    return {'by_predicate': by_predicate, 'subjects': len(candidates), 'targeted': len(candidates & targets),
            'unshaped': sorted(candidates - targets)}


def run(view, output):
    string_controls()
    if output.exists():
        raise FileExistsError('use a new output directory')
    questions, profile = register()
    with TemporaryDirectory(prefix='competency-door-') as directory:
        db = Path(directory) / 'store'
        writer = Store(db)
        with view.open('rb') as file:
            load_view(writer, file)
        load_register(writer, profile)
        writer.flush()
        del writer
        store = Store.read_only(str(db))
        data = dataset(store)
        reports, targeted = {}, set()
        for key, question in questions.items():
            nodes, reports[key] = question_report(data, key, question)
            targeted.update(n.n3() for n in nodes)
        result = {'questions': reports, 'coverage': coverage(store, targeted)}
        del data, store
    output.mkdir(mode=0o700)
    with (output / 'report.json').open('x', encoding='utf-8', newline='\n') as file:
        json.dump(result, file, ensure_ascii=False, sort_keys=True, indent=2)
        file.write('\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('view', type=Path)
    parser.add_argument('output', type=Path, help='new local directory; report contains release terms')
    args = parser.parse_args()
    run(args.view, args.output)