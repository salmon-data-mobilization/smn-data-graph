"""An RDF position is declared by evidence, never inferred from an IRI or label."""

import hashlib
import json
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'competency/snapshots'
PINS = {'aae8d569749c455baeaf1bf2bf3712ffba3f65bc/smn.ttl': 'b8dfc3e9049560f7e303880389b7cd6d725d4052ac79a684928c3254ff0f5d03'}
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
        if terms and not kind:
            raise ValueError('assumption terms require coordinator-inference')
        if kind or terms:
            if r['table'] != 'observations' or (kind and not r.get('ruled_by', '').strip()):
                raise ValueError('mapping requires observation scope and attributed inference')
            evidence[r['id']] = {**{k: v for k, v in r.items() if k not in ('id', 'statement')}, 'kind': kind, 'terms': terms}
    return evidence


def row_mapping(recipe_terms, tokens, evidence):
    """Resolve a row without attributing any recipe declaration to a ruling."""
    declared = bindings(recipe_terms)
    terms = declared.copy()
    rulings = []
    for token in tokens:
        rule = evidence.get(token)
        if rule is None:
            continue
        approved = bindings(rule['terms'])
        if rule['kind'] == 'coordinator-inference':
            rulings.append((token, approved))
        elif rule['kind'] != '':
            raise ValueError('unknown assumption kind')
        elif approved:
            raise ValueError('assumption terms require coordinator-inference')
        for role, value in approved.items():
            if role in declared or terms.setdefault(role, value) != value:
                raise ValueError('conflicting row term evidence')
    return terms, rulings