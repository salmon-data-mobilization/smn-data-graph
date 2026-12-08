"""An RDF position is declared by evidence, never inferred from an IRI or label."""

import hashlib
import json
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'competency/snapshots'
PINS = {'aae8d569749c455baeaf1bf2bf3712ffba3f65bc/smn.ttl': 'b8dfc3e9049560f7e303880389b7cd6d725d4052ac79a684928c3254ff0f5d03',
        'nvs-s11-v1/S1173.ttl': 'f16d69d7eb3d550cb8b51f2dedacc1f32e594d0f0572d43adb8da14489b0bde1'}
ROLES = ('age_basis_value', 'property_class', 'constraint_value')


@cache
def subjects():
    from pyoxigraph import NamedNode, RdfFormat, parse
    iris = set()
    for path, pin in PINS.items():
        data = (ROOT/path).read_bytes()
        if hashlib.sha256(data).hexdigest() != pin:
            raise ValueError('term-snapshot-pin')
        iris.update(q.subject.value for q in parse(data, RdfFormat.TURTLE) if isinstance(q.subject, NamedNode))
    return frozenset(iris)


def bindings(terms):
    """One value per supported role. Match RDF subjects, not labels, prefixes or objects."""
    if not isinstance(terms, list):
        raise ValueError('term-structure: expected a list')
    result = {}
    for t in terms:
        if not isinstance(t, dict) or t.keys() != {'role', 'iri'}:
            raise ValueError('term-structure: expected role and iri')
        role, iri = t['role'], t['iri']
        if role not in ROLES or role in result:
            raise ValueError('term-role: unknown or repeated role')
        if not isinstance(iri, str) or iri not in subjects():
            raise ValueError('term-not-subject: no exact pinned subject')
        result[role] = iri
    return result


def assumption_evidence(rows):
    """Keep legacy statements unchanged; retain the ruled predicate and author for typed rules."""
    evidence = {}
    for r in rows:
        kind = r.get('kind', '')
        terms = json.loads(r['terms']) if r.get('terms') else []
        bindings(terms)
        if kind not in ('', 'coordinator-inference'):
            raise ValueError('unknown assumption kind')
        if kind or terms:
            if r['table'] != 'observations' or (kind and not r.get('ruled_by', '').strip()):
                raise ValueError('mapping requires observation scope and attributed inference')
            evidence[r['id']] = {**{k: v for k, v in r.items() if k not in ('id', 'statement')}, 'kind': kind, 'terms': terms}
    return evidence