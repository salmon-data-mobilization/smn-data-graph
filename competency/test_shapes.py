"""Validate the actual fixture graph with the published targets; never force focus nodes."""
from collections import defaultdict
import argparse

from jsonschema import Draft202012Validator
from pyshacl import ShapesGraph, validate
import pytest
from rdflib import BNode, DCAT, DCTERMS, Graph, Namespace, PROV, RDF, SH, URIRef
from rdflib.compare import to_canonical_graph

from test_register import FILES, NS, PREFIXES, ROOT, SCHEMA, expected_term, profile_bytes, read

SOSA, IA, QUDT = (Namespace(NS[k]) for k in ('sosa', 'iadopt', 'qudt'))
EXTRA = read(ROOT/'shapes/fixtures.toml')


def path_key(graph, path):
    if isinstance(path, URIRef):
        return str(path)
    # Named fixture constraints currently use simple predicates or RDF list sequences.
    assert (path, RDF.first, None) in graph, 'unexpected SHACL path'
    return '/'.join(map(str, graph.items(path)))


def results(data, shapes, components=None):
    conforms, report, _ = validate(data, shacl_graph=shapes, advanced=True, inference='none')
    assert isinstance(report, Graph), str(report)
    found = defaultdict(set)
    for node in report.objects(None, SH.result):
        focus, shape, path = (report.value(node, p, any=False) for p in (SH.focusNode, SH.sourceShape, SH.resultPath))
        assert focus is not None and isinstance(shape, URIRef) and path is not None
        found[focus].add((str(shape), path_key(report, path)))
        if components is not None:
            components[focus].add(report.value(node, SH.sourceConstraintComponent, any=False))
    assert conforms == (not found)
    return found


def record_nodes(data, question, item):
    # Some fields belong to a separately identified record. Assign its own validation
    # result to the question's item, not to every estimate or activity in the fixture.
    if question == 'abundance-error':
        return {item, *data.subjects(DCTERMS.subject, item)}
    if question in {'inference-ruling', 'age-basis'}:
        return {item, *data.objects(item, PROV.wasGeneratedBy)}
    if question == 'related-releases':
        return {item, *data.objects(item, URIRef(NS['dcat'] + 'qualifiedRelation'))}
    return {item}


def canonical_twin(data, question, item):
    """Change representation only. Do not supply a result, plan, taxon, unit or scale."""
    twin = data + Graph()
    prop = twin.value(item, SOSA.observedProperty, any=False)
    assert prop is not None and (prop, IA.hasProperty, None) not in twin
    variable = BNode()
    twin.remove((item, SOSA.observedProperty, prop))
    twin.add((item, SOSA.observedProperty, variable))
    twin.add((variable, IA.hasProperty, prop))
    for pred in (IA.hasContextObject, IA.hasObjectOfInterest, QUDT.unit, QUDT.hasUnit):
        for val in list(twin.objects(item, pred)):
            twin.remove((item, pred, val))
            twin.add((variable, QUDT.hasUnit if pred == QUDT.unit else pred, val))
    for val in twin.objects(prop, IA.hasConstraint):
        twin.add((variable, IA.hasConstraint, val))
    if question == 'abundance-error':
        for error in twin.subjects(DCTERMS.subject, item):
            for unit in list(twin.objects(error, QUDT.unit)):
                twin.remove((error, QUDT.unit, unit))
                twin.add((error, QUDT.hasUnit, unit))
    return twin


def fixture_data(q):
    data = Graph().parse(data=profile_bytes(q['profile']), format='turtle')
    extra = EXTRA.get(q['id'], {}).get('fixture', '')
    return data.parse(data=PREFIXES + q['fixture'] + extra, format='turtle')


def constraint_pair(key, name, path):
    g = Graph().parse(data=PREFIXES + 'ex:w rdf:value '+path+' .', format='turtle')
    return f'urn:smn:shape:{key}:'+name, path_key(g, next(g.objects(None, RDF.value)))


def check_shapes(q, shapes):
    key = q['id']
    cases = q.get('shape_cases') or read(ROOT/'shapes'/f'{key}.cases.toml')['shape_cases']
    Draft202012Validator(SCHEMA).validate(dict(q, shape_cases=cases))
    assert set(cases['near_miss']) == set(q['near_miss'])
    assert set(cases['positive']) == {r[0] for r in q['expected']}
    data = fixture_data(q)
    components = defaultdict(set)
    found = results(data, shapes, components)
    covered = set()
    lines = []
    for group in ['positive', 'near_miss']:
        for token, case in sorted(cases[group].items()):
            item, kind = expected_term(token), case['class']
            assert kind in ({'canonical', 'legacy'} if group == 'positive' else {'malformed', 'out-of-kind', 'deferred'})
            assert (kind == 'deferred') == ((key, token) == ('abundance-error', 'ex:noScale'))
            assert ('violations' in case) == (kind in {'malformed', 'legacy', 'deferred'})
            nodes = record_nodes(data, key, item)
            covered.update(nodes)
            actual = set().union(*(found.get(n, set()) for n in nodes))
            wanted = {constraint_pair(key, v['shape'], v['path']) for v in case.get('violations', [])}
            assert actual == wanted, (key, token, actual ^ wanted)
            if kind in {'legacy', 'deferred'}:
                twin = canonical_twin(data, key, item)
                twin_results = results(twin, shapes)
                assert not nodes.intersection(twin_results), (key, token, 'canonical twin')
                rows = [tuple(row) for row in twin.query(PREFIXES + q['query']) if row[0] == item]
                assert sorted(rows) == sorted(tuple(map(expected_term, r)) for r in q['expected'] if r[0] == token)
            lines.append(f'{key} {token} {kind}' + (': '+case['deferred_path'] if kind == 'deferred' else ''))
    extra = EXTRA.get(key, {})
    # A range failure on text must not hide an inadvertently widened datatype.
    for token in extra.get('numeric_type_failures', []):
        assert SH.OrConstraintComponent in components[expected_term(token)], (key, token, 'numeric datatype')
    for kind in ('conforming', 'malformed'):
        for token in extra.get(kind, []):
            focus = expected_term(token)
            covered.add(focus)
            assert (focus, None, None) in data, token
            wanted = {constraint_pair(key, *v) for v in extra['malformed'].get(token, [])}
            assert bool(wanted) == (kind == 'malformed')
            assert found.get(focus, set()) == wanted, (key, token, wanted, found.get(focus))
            lines.append(f'{key} {token} {kind}')
    assert set(found) <= covered, (key, 'unexpected focus nodes', set(found) - covered)
    return sorted(lines)


def check_added_walk(query):
    """An activity kind is a SKOS value, not a class hierarchy to reason over."""
    q = read(ROOT/'questions/inference-ruling.toml')
    g = Graph().parse(data=PREFIXES + q['fixture'] + '''
        ex:decoy prov:wasGeneratedBy ex:otherActivity .
        ex:otherActivity dct:type ex:OtherKind ; prov:qualifiedAssociation [ prov:hadPlan ex:ruling ] .
        ex:OtherKind rdfs:subClassOf h:CoordinatorInference .
    ''', format='turtle')
    assert expected_term('ex:decoy') not in {r[0] for r in g.query(PREFIXES + query)}


def test_no_activity_kind_walk():
    check_added_walk(read(ROOT/'questions/inference-ruling.toml')['query'])


@pytest.mark.parametrize('path', FILES, ids=lambda p: p.stem)
def test_shape_cases(path):
    check_shapes(read(path), Graph().parse(ROOT/'shapes'/f'{path.stem}.ttl'))


def target_nodes(data, shapes):
    """Use the validator's target resolver, including targets with no violations."""
    targets = {}
    for shape in ShapesGraph(shapes).shapes:
        if (shape.node, RDF.type, SH.NodeShape) in shapes:
            shape.set_advanced(True)
            targets[shape.node] = shape.focus_nodes(data)
    return targets


def unshaped_nodes(data, targets):
    candidates = {s for p in (SOSA.observedProperty, DCAT.qualifiedRelation, DCTERMS.accessRights, PROV.wasGeneratedBy)
                  for s in data.subjects(p)}
    ages = {URIRef(NS['smn'] + code) for code in ('EuropeanAgeNotation', 'GilbertRichAgeNotation')}
    candidates.update(s for s, value in data.subject_objects(RDF.value) if value in ages or
                      (isinstance(value, URIRef) and str(value).startswith('https://w3id.org/salmon-demo-corpus/code/age-basis/')))
    return candidates.difference(*targets.values())


def coverage(data, shapes):
    targets = target_nodes(data, shapes)
    return targets, unshaped_nodes(data, targets)


def question_shapes():
    return [(read(p), Graph().parse(ROOT/'shapes'/f'{p.stem}.ttl')) for p in FILES]


def answered_unchecked(data, q, targets):
    rows = data.query(PREFIXES + q['query'])
    column = list(map(str, rows.vars)).index(q['answer_subject'])
    subjects = {row[column] for row in rows}
    assert None not in subjects, (q['id'], 'unbound answer subject')
    return subjects.difference(*targets.values())


@pytest.mark.parametrize('path', FILES, ids=lambda p: p.stem)
def test_answer_subjects_are_targeted(path):
    data = fixture_data(read(path))
    for q, shapes in question_shapes():
        unchecked = answered_unchecked(data, q, target_nodes(data, shapes))
        assert not unchecked, (q['id'], 'answered, unchecked', sorted(n.n3() for n in unchecked))


def coverage_lines(data, questions):
    # Canonicalize only graphs with anonymous nodes so their reported IDs do
    # not depend on a Turtle parser's random labels.
    if any(isinstance(s, BNode) or isinstance(o, BNode) for s, _, o in data):
        data = to_canonical_graph(data)
    targets = {}
    for q, shapes in questions:
        own_targets = target_nodes(data, shapes)
        for node in sorted(n.n3() for n in answered_unchecked(data, q, own_targets)):
            yield f'{q["id"]} answered, unchecked {node}'
        targets.update(own_targets)
    for name, nodes in sorted(targets.items()):
        names = ' '.join(sorted(n.n3() for n in nodes))
        yield f'{name} focus={len(nodes)} ' + (names or 'not checked')
    for node in sorted(n.n3() for n in unshaped_nodes(data, targets)):
        yield f'unshaped {node}'


def test_coverage():
    data = fixture_data(read(ROOT/'questions/smolt-abundance.toml'))
    data.parse(data=PREFIXES + '''ex:orphan sosa:observedProperty ex:other .
        ex:age rdf:value smn:EuropeanAgeNotation . ex:ageCode rdf:value <https://w3id.org/salmon-demo-corpus/code/age-basis/toy> .
        ex:unrelated rdf:value "text" . ex:rel dcat:qualifiedRelation [] .
        ex:rights dct:accessRights "other" . ex:gen prov:wasGeneratedBy ex:act .''', format='turtle')
    questions = question_shapes()
    lines = list(coverage_lines(data, questions))
    assert 'urn:smn:shape:climate-index:Record focus=0 not checked' in lines
    targets = target_nodes(data, Graph().parse(ROOT/'shapes/smolt-abundance.ttl'))
    smolt = Namespace('urn:smn:shape:smolt-abundance:')
    assert expected_term('ex:declared') in targets[smolt.Record] - targets[smolt.ResultRecord]
    assert expected_term('ex:textCount') in targets[smolt.ResultRecord]
    assert all('unshaped ' + expected_term('ex:'+k).n3() in lines for k in ('orphan', 'age', 'ageCode'))
    assert 'unshaped ' + expected_term('ex:unrelated').n3() not in lines
    for key in ('rel', 'rights', 'gen'):
        assert any(expected_term('ex:'+key).n3() in line for line in lines if ' focus=' in line)
        assert 'unshaped ' + expected_term('ex:'+key).n3() not in lines
    assert lines == list(coverage_lines(Graph().parse(data=data.serialize(format='turtle'), format='turtle'), questions))


def test_other_questions_cannot_cover_an_answer():
    data = fixture_data(read(ROOT/'questions/inference-ruling.toml'))
    activity = expected_term('ex:apply')
    data.add((activity, PROV.used, expected_term('ex:source')))
    questions = [(q, Graph() if q['id'] == 'inference-ruling' else shapes) for q, shapes in question_shapes()]
    lines = list(coverage_lines(data, questions))
    assert any('inherited-hold:Activity focus=' in line and activity.n3() in line for line in lines)
    assert f'inference-ruling answered, unchecked {activity.n3()}' in lines


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Report fixture checks, or target coverage on a local Turtle data graph (include its pinned profile).')
    parser.add_argument('--coverage', metavar='TURTLE')
    args = parser.parse_args()
    questions = question_shapes()
    if args.coverage:
        for line in coverage_lines(Graph().parse(args.coverage, format='turtle'), questions):
            print(line)
    else:
        for q, shapes in questions:
            for line in check_shapes(q, shapes):
                print(('::notice::' if ' deferred: ' in line else '') + line)
            for line in coverage_lines(fixture_data(q), questions):
                print(f'coverage {q["id"]} {line}')