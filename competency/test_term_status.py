"""Gate canonical terms on pinned publisher status, without live vocabulary fetches."""
from datetime import datetime
from hashlib import sha256
import json
import re

import pytest
from rdflib import Graph, Namespace, RDF, SH, URIRef
from rdflib.paths import AlternativePath

from shape_terms import query_nodes, shape_terms
from test_register import FILES, NS, PREFIXES, ROOT, profile_bytes, read

PINS = json.loads((ROOT/'snapshots/term-status.json').read_text())
Q = Namespace(NS['qudt'])


def check_terms(q, pins=PINS, shape=None):
    # Every query IRI is canonical unless it occurs ONLY in the explicitly
    # supported compatibility path. A declaration alone cannot confer exemption.
    nodes = query_nodes(PREFIXES + q['query'])
    used = {str(n) for n in nodes if isinstance(n, URIRef)}
    known = {s for pin in pins for s in pin['checked']}
    assert used <= known, ('missing status evidence', sorted(used - known))
    deprecated = {s for pin in pins for s in pin['deprecated']}
    profile = Graph().parse(data=profile_bytes(q['profile']), format='turtle')
    for s, p, o in profile:
        if ((str(p) in {'http://www.w3.org/2002/07/owl#deprecated', str(Q.deprecated)} and str(o).lower() in {'1', 'true'}) or
                (str(p) == 'http://www.w3.org/2003/06/sw-vocab-status/ns#term_status' and str(o).lower() in {'archaic', 'deprecated', 'obsolete'})):
            deprecated.add(str(s))
    accepted = []
    for term in sorted(used & deprecated):
        old = URIRef(term)
        compat = [n for n in nodes if isinstance(n, AlternativePath) and n.args == [Q.hasUnit, Q.unit]]
        assert old == Q.unit and compat and nodes.count(old) == len(compat), ('deprecated canonical query term', q['id'], term)
        accepted.append(f'{q["id"]} accepted deprecated {term}; canonical {Q.hasUnit}')
    if shape is None:
        shape = Graph().parse(ROOT/'shapes'/f'{q["id"]}.ttl')
    core, queries = shape_terms(shape)
    bad = core & deprecated
    assert not bad, ('deprecated canonical shape term', q['id'], sorted(bad))
    assert core <= known, ('missing shape status evidence', sorted(core - known))
    for is_target, terms in queries:
        iris = {str(n) for n in terms if isinstance(n, URIRef)}
        assert iris <= known, ('missing SPARQL status evidence', sorted(iris - known))
        for term in iris & deprecated:
            # Targeting both unit forms is intentional. Requiring a deprecated
            # predicate (or using one to validate a field) is never canonical.
            compat = [n for n in terms if isinstance(n, AlternativePath) and n.args == [Q.hasUnit, Q.unit]]
            assert is_target and term == str(Q.unit) and compat and terms.count(Q.unit) == len(compat), (
                'deprecated shape SPARQL term', q['id'], term)
    return accepted


@pytest.mark.parametrize('key,old,new', [
    ('smolt-abundance', 'sh:path sosa:usedProcedure', 'sh:path <https://example.invalid/new>'),
    ('ocean-entry', '$this ?path ?value .', '$this ?path ?value ; <http://qudt.org/schema/qudt/unit> ?u .'),
    ('catch-effort', '(qudt:hasUnit|qudt:unit)', 'qudt:unit'),
    ('catch-effort', 'unit:PER-HR,unit:NUM-PER-HR', 'unit:PER-HR,<https://example.invalid/new>'),
])
def test_shape_status_evidence(key, old, new):
    text = (ROOT/'shapes'/f'{key}.ttl').read_text()
    assert old in text
    with pytest.raises(AssertionError, match='status evidence|deprecated shape'):
        check_terms(read(ROOT/'questions'/f'{key}.toml'), shape=Graph().parse(data=text.replace(old, new, 1), format='turtle'))


def test_pins():
    assert len(PINS) == len({p['source'] for p in PINS})
    for pin in PINS:
        assert re.fullmatch(r'[0-9a-f]{64}', pin['sha256']) and pin['url'].startswith('https://')
        assert datetime.fromisoformat(pin['at']).utcoffset().total_seconds() == 0
        if 'local' in pin:
            assert sha256((ROOT/pin['local']).read_bytes()).hexdigest() == pin['sha256']
        assert pin['checked'] == sorted(set(pin['checked'])) and pin['checked']
        assert pin['deprecated'] == sorted(set(pin['deprecated']))


@pytest.mark.parametrize('path', FILES, ids=lambda p: p.stem)
def test_canonical_terms(path):
    check_terms(read(path))


if __name__ == '__main__':
    for path in FILES:
        for line in check_terms(read(path)):
            print(line)