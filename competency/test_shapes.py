"""Validate the actual fixture graph with the published targets; never force focus nodes."""
from collections import defaultdict

from jsonschema import Draft202012Validator
from pyshacl import validate
import pytest
from rdflib import BNode, DCTERMS, Graph, Namespace, PROV, RDF, SH, URIRef

from test_register import FILES, NS, PREFIXES, ROOT, SCHEMA, expected_term, profile_bytes, read

SOSA, IA, QUDT = (Namespace(NS[k]) for k in ('sosa', 'iadopt', 'qudt'))


def path_key(graph, path):
    if isinstance(path, URIRef):
        return str(path)
    # Named fixture constraints currently use simple predicates or RDF list sequences.
    assert (path, RDF.first, None) in graph, 'unexpected SHACL path'
    return '/'.join(map(str, graph.items(path)))


def results(data, shapes):
    conforms, report, _ = validate(data, shacl_graph=shapes, advanced=True, inference='none')
    assert isinstance(report, Graph), str(report)
    found = defaultdict(set)
    for node in report.objects(None, SH.result):
        focus, shape, path = (report.value(node, p, any=False) for p in (SH.focusNode, SH.sourceShape, SH.resultPath))
        assert focus is not None and isinstance(shape, URIRef) and path is not None
        found[focus].add((str(shape), path_key(report, path)))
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


def check_shapes(q, shapes):
    key = q['id']
    cases = q.get('shape_cases') or read(ROOT/'shapes'/f'{key}.cases.toml')['shape_cases']
    Draft202012Validator(SCHEMA).validate(dict(q, shape_cases=cases))
    assert set(cases['near_miss']) == set(q['near_miss'])
    assert set(cases['positive']) == {r[0] for r in q['expected']}
    data = Graph().parse(data=profile_bytes(q['profile']), format='turtle')
    data.parse(data=PREFIXES + q['fixture'], format='turtle')
    found = results(data, shapes)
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
            wanted = set()
            for v in case.get('violations', []):
                g = Graph().parse(data=PREFIXES + 'ex:w rdf:value '+v['path']+' .', format='turtle')
                wanted.add((f'urn:smn:shape:{key}:'+v['shape'], path_key(g, next(g.objects(None, RDF.value)))))
            assert actual == wanted, (key, token, actual ^ wanted)
            if kind in {'legacy', 'deferred'}:
                twin = canonical_twin(data, key, item)
                twin_results = results(twin, shapes)
                assert not nodes.intersection(twin_results), (key, token, 'canonical twin')
                rows = [tuple(row) for row in twin.query(PREFIXES + q['query']) if row[0] == item]
                assert sorted(rows) == sorted(tuple(map(expected_term, r)) for r in q['expected'] if r[0] == token)
            lines.append(f'{key} {token} {kind}' + (': '+case['deferred_path'] if kind == 'deferred' else ''))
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


if __name__ == '__main__':
    for path in FILES:
        print('\n'.join(check_shapes(read(path), Graph().parse(ROOT/'shapes'/f'{path.stem}.ttl'))))