"""Gate canonical terms on pinned publisher status, without live vocabulary fetches."""
from datetime import datetime
from hashlib import sha256
import json
import re

import pytest
from rdflib import Graph, Namespace, RDF, SH, URIRef
from rdflib.paths import AlternativePath
from rdflib.plugins.sparql import prepareQuery

from test_register import FILES, NS, PREFIXES, ROOT, profile_bytes, read, walk

PINS = json.loads((ROOT/'snapshots/term-status.json').read_text())
Q = Namespace(NS['qudt'])


def check_terms(q, pins=PINS, shape=None):
    # Every query IRI is canonical unless it occurs ONLY in the explicitly
    # supported compatibility path. A declaration alone cannot confer exemption.
    nodes = list(walk(prepareQuery(PREFIXES + q['query']).algebra))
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
    # Selecting legacy records for validation is not requiring their old term.
    # Read Core constraints (including all nested path and value lists), not targets.
    bad = {str(o) for _, p, o in shape if p != SH.target and isinstance(o, URIRef)} & deprecated
    assert not bad, ('deprecated canonical shape term', q['id'], sorted(bad))
    return accepted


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