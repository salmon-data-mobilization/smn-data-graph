"""Compare the same invented release terms in the fixture and door engines."""
from collections import Counter

import pytest
from pyoxigraph import RdfFormat, Store, serialize
from pyshacl import validate
from rdflib import Dataset, Graph, Literal, SH, URIRef, XSD

import door
from test_register import FILES, PREFIXES, ROOT, profile_bytes, read
from test_shapes import EXTRA


def cell(term):
    # RDF 1.1 simple literals are xsd:string. Use the door's explicit spelling.
    if isinstance(term, Literal) and term.datatype is None and term.language is None:
        term = Literal(str(term), datatype=XSD.string)
    return term.n3() if term is not None else 'UNBOUND'


@pytest.mark.parametrize('path', FILES, ids=lambda p: p.stem)
def test_engine_parity(path):
    q, key = read(path), path.stem
    release = Dataset()
    fixture = release.graph(URIRef('urn:toy:release'))
    fixture.parse(data=PREFIXES + q['fixture'] + EXTRA.get(key, {}).get('fixture', ''), format='turtle')
    profile = profile_bytes(q['profile'])
    fixture_only = Graph().parse(data=profile, format='turtle') + fixture
    edges = serialize((e.triple for e in door.class_hierarchy()), format=RdfFormat.N_TRIPLES)
    reference = fixture_only + Graph().parse(data=edges, format='nt')
    store = Store()
    door.load_view(store, release.serialize(format='nquads', encoding='utf-8'))
    door.load_register(store, profile)
    actual = door.dataset(store)

    # Targets can select nodes even on another question's fixture. Compare
    # membership by node shape, not just the union or its size.
    for entry in FILES:
        shapes = Graph().parse(ROOT / 'shapes' / f'{entry.stem}.ttl')
        expected = door.focus_sets(reference, shapes)
        assert door.focus_sets(actual, door.shape_graph(entry.stem)) == expected, entry.stem
        if entry == path:
            own_shapes, own_targets = shapes, expected

    _, report, _ = validate(reference, shacl_graph=own_shapes, advanced=True, inference='none')
    failing, groups = set(), Counter()
    for r in report.objects(None, SH.result):
        focus, source, result_path = (report.value(r, prop, any=False) for prop in
                                      (SH.focusNode, SH.sourceShape, SH.resultPath))
        steps = [result_path] if isinstance(result_path, URIRef) else list(report.items(result_path))
        failing.add(cell(focus))
        groups[str(source), tuple(map(str, steps))] += 1

    _, result = door.question_report(actual, key, q)
    targets = set().union(*own_targets.values())
    assert result['targeted'] == sorted(map(cell, targets))
    assert result['focus_counts'] == {str(s): len(nodes) for s, nodes in own_targets.items()}
    assert result['failing'] == sorted(failing)
    assert result['failures'] == [dict(sourceShape=s, resultPath=p, count=n) for (s, p), n in sorted(groups.items())]
    select = reference.query(PREFIXES + q['query'])
    assert result['columns'] == list(map(str, select.vars))
    assert result['rows'] == sorted([cell(t) for t in row] for row in select)
    # A register fixture states its own classes, so the pinned hierarchy adds no answer to it.
    assert sorted(select, key=str) == sorted(fixture_only.query(PREFIXES + q['query']), key=str)