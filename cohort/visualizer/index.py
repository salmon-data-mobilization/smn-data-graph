"""Index N-Quads files into one local SQLite cache for the visualizer. See docs/visualizer.md."""

import json
import os
import re
import sqlite3
import tempfile
from collections import Counter, defaultdict, deque
from pathlib import Path
from urllib.parse import unquote

from pyoxigraph import BlankNode, Literal, NamedNode, RdfFormat, parse

PREFIXES = {
    'http://purl.org/dc/terms/': 'dct:', 'http://www.w3.org/1999/02/22-rdf-syntax-ns#': 'rdf:',
    'http://www.w3.org/2000/01/rdf-schema#': 'rdfs:', 'http://www.w3.org/ns/prov#': 'prov:',
    'http://www.w3.org/ns/sosa/': 'sosa:', 'http://www.w3.org/2006/time#': 'time:',
    'http://www.w3.org/ns/dcat#': 'dcat:', 'http://qudt.org/schema/qudt/': 'qudt:',
    'https://w3id.org/iadopt/ont/': 'iadopt:', 'http://xmlns.com/foaf/0.1/': 'foaf:',
    'http://www.w3.org/2004/02/skos/core#': 'skos:', 'https://w3id.org/smn/': 'smn:',
}
COLUMNS = ['Published by', 'Source', 'Source cell or run', 'Row or result', 'Describes', 'Defined by', 'Status and cautions']
ROWS = ('observation', 'native-row')
# kind: (one, many, colour role, column). Every view draws a kind in its column, so left is always the source.
KINDS = {
    'code/source-authority': ('Source authority', 'Source authorities', 'source', 0),
    'id/commit': ('Code commit', 'Code commits', 'source', 0),
    'file': ('Pinned file', 'Pinned files', 'source', 0),
    'id/source': ('Source product', 'Source products', 'source', 1),
    'id/usage': ('Pin', 'Pins', 'source', 1),
    'id/source-location': ('Source cell', 'Source cells', 'source', 2),
    'activity/build': ('Computation', 'Computations', 'source', 2),
    'dataset': ('Release table', 'Release tables', 'source', 2),
    'graph': ('Named graph', 'Named graphs', 'source', 2),
    'observation': ('Observation', 'Observations', 'row', 3),
    'native-row': ('Native-only row', 'Native-only rows', 'row', 3),
    'id/computed-result': ('Computed result', 'Computed results', 'result', 3),
    'id/system': ('Population', 'Populations', 'meaning', 4),
    'id/region': ('Region', 'Regions', 'meaning', 4),
    'id/variable': ('Variable', 'Variables', 'meaning', 4),
    'brood-year': ('Brood year', 'Brood years', 'meaning', 4),
    'age': ('Age', 'Ages', 'meaning', 4),
    'id/age-field': ('Age field', 'Age fields', 'meaning', 4),
    'id/interval': ('Time window', 'Time windows', 'meaning', 4),
    'id/question': ('Question', 'Questions', 'meaning', 4),
    'id/assessment': ('Assessment', 'Assessments', 'caution', 4),
    'id/inference': ('Inference', 'Inferences', 'caution', 4),
    'activity/review': ('Approval', 'Approvals', 'caution', 4),
    'id/estimand': ('Property', 'Properties', 'meaning', 5),
    'code/window-variable': ('Window variable', 'Window variables', 'meaning', 5),
    'code/stage': ('Life stage', 'Life stages', 'meaning', 5),
    'code/window-stage': ('Window stage', 'Window stages', 'meaning', 5),
    'code/window-statistic': ('Statistic', 'Statistics', 'meaning', 5),
    'code/release-unit': ('Unit', 'Units', 'meaning', 5),
    'id/age-assignment': ('Age notation', 'Age notations', 'meaning', 5),
    'code/age-basis': ('Age basis', 'Age bases', 'meaning', 5),
    'code/event-year-basis': ('Event-year basis', 'Event-year bases', 'meaning', 5),
    'id/date': ('Date', 'Dates', 'meaning', 5),
    'term': ('Shared term', 'Shared terms', 'meaning', 5),
    'code/statement-kind': ('Statement kind', 'Statement kinds', 'meaning', 5),
    'code/pin-role': ('Pin role', 'Pin roles', 'meaning', 5),
    'id/association': ('Inference plan link', 'Inference plan links', 'caution', 5),
    'agent/person': ('Person', 'People', 'caution', 5),
    'hold': ('Hold', 'Holds', 'caution', 6),
    'id/rights': ('Rights', 'Rights', 'caution', 6),
    'code/pending': ('Pending assertion', 'Pending assertions', 'caution', 6),
    'code/contested-by': ('Contested by', 'Contested by', 'caution', 6),
    'code/assumption': ('Assumption', 'Assumptions', 'caution', 6),
    'code/source-flag': ('Publisher flag', 'Publisher flags', 'caution', 6),
    'code/evidence-status': ('Evidence status', 'Evidence statuses', 'caution', 6),
    'code/source-status': ('Source status', 'Source statuses', 'caution', 6),
    'code/exposure-status': ('Exposure status', 'Exposure statuses', 'caution', 6),
    'code/censor-reason': ('Censor reason', 'Censor reasons', 'caution', 6),
    'code/intended-use': ('Intended use', 'Intended uses', 'caution', 6),
    'code/claim-status': ('Claim status', 'Claim statuses', 'caution', 6),
    'code/approval': ('Approval kind', 'Approval kinds', 'caution', 6),
}
# These qualify the node that they point to, so an evidence chain follows them backwards through these predicates.
SATELLITES = {'id/assessment', 'id/age-field', 'id/age-assignment', 'activity/review'}
QUALIFIES = ('dct:subject', 'dct:isPartOf', 'prov:used')
# One or more nodes for each row: listed page by page, never searched by text or used as a filter.
PER_ROW = {*ROWS, *SATELLITES, 'id/source-location', 'id/interval', 'id/inference', 'id/association'}
FILTERS = {'id/system', 'id/region', 'id/variable', 'id/estimand', 'id/source', 'id/rights', 'brood-year', 'age', 'hold',
           'dataset', 'graph', 'term'}
# The literals that the page may show, by the kind of their node. Every other literal can be a measurement, so the page
# hides it, and no label, search, filter or order uses it. A row and a computed result show almost nothing of their own.
SHOWN = {
    'observation': {'smn:broodYear', 'dct:temporal'},
    'id/source': {'dct:identifier', 'dcat:version'},
    'id/source-location': {'dct:identifier', 'dct:description'},
    'id/rights': {'dct:identifier', 'dct:description'},
    'id/estimand': {'rdfs:label'},
    'id/commit': {'dct:identifier'},
    'id/date': {'time:inXSDDate'},
    'id/age-field': {'rdf:value'},
    'activity/review': {'rdfs:label', 'dct:date'},
    'agent/person': {'foaf:name'},
}
CODE_SHOWN = {'rdfs:label', 'dct:description'}
XSD = 'http://www.w3.org/2001/XMLSchema#'
WORDS = {XSD + 'string', 'http://www.w3.org/1999/02/22-rdf-syntax-ns#langString'}
# A shown literal is text, except these. A number in any other place is hidden.
TYPES = {'smn:broodYear': {XSD + 'gYear'}, 'dct:temporal': {XSD + 'gYear'}, 'dct:date': {XSD + 'date'},
         'time:inXSDDate': {XSD + 'date'}}
STRUCTURE = {'sosa:Observation', 'prov:Activity', 'prov:Person', 'prov:Plan'}
OTHER_HOLD = 'a hold that is not plain text (hidden)'


def is_filter(kind):
    return kind in FILTERS or kind.startswith('code/')


def is_structure(names, p, o):
    """A class that the kind of the node already says, such as sosa:Observation."""
    return p == 'rdf:type' and curie(names[o]) in STRUCTURE


def describe(kind):
    if kind in KINDS:
        return KINDS[kind]
    name = kind.rsplit('/', 1)[-1].replace('-', ' ').capitalize()
    # A code of an unknown scheme can be a warning, so it is listed with the cautions.
    return (name, name, 'caution', 6) if kind.startswith('code/') else (name, name, 'meaning', 4)


def curie(iri):
    for namespace, prefix in PREFIXES.items():
        if iri.startswith(namespace):
            return prefix + iri[len(namespace):]
    return iri


def base():
    """The instance base of `salmongraph.config`, which this command does not need to have installed."""
    found = os.environ.get('SALMONGRAPH_BASE') or 'https://w3id.org/salmon-demo-corpus/'
    if not found.endswith('/'):
        raise ValueError('SALMONGRAPH_BASE must end with /')
    return found


def kind_of(iri):
    """The kind that the IRI layout of this repository states directly under its base, else None."""
    if re.fullmatch('urn:sha256:[0-9a-f]{64}', iri):
        return 'file'
    if not iri.startswith(base()):
        return None
    top, *rest = iri[len(base()):].split('/')
    if top in ('id', 'code', 'activity', 'agent') and len(rest) > 1:
        return f'{top}/{rest[0]}'
    return {'obs': 'native-row', 'graph': 'graph', 'dataset': 'dataset'}.get(top) if rest else None


def kinds_of(names, links, literals):
    """The kind of each term. What makes a node a row or a computed result comes before every other sign."""
    types, measured, results, parts = defaultdict(list), set(), set(), set()
    for s, p, o in links:
        if p == 'rdf:type':
            types[s].append(names[o])
        elif p == 'dct:type' and names[o] == base() + 'code/statement-kind/computed-result':
            results.add(s)
    for s, p, *_ in literals:
        if p == 'sosa:hasSimpleResult':
            measured.add(s)
    kinds = []
    for n, name in enumerate(names):
        kind = kind_of(name)
        if n in measured or any(curie(one) == 'sosa:Observation' for one in types[n]):
            kind = 'observation'
        elif n in results:
            kind = 'id/computed-result'
        elif kind is None:
            named = min((one for one in types[n] if curie(one) not in STRUCTURE), default=None)
            kind = 'type/' + re.split('[/#:]', named.rstrip('/#:'))[-1] if named else 'term'
        kinds.append(kind)
    # Only an age field of a row holds an age. Its look-alike can hold a measurement.
    for s, p, o in links:
        if p == 'dct:isPartOf' and kinds[o] in ROWS:
            parts.add(s)
    return ['term' if kind == 'id/age-field' and n not in parts else kind for n, kind in enumerate(kinds)]


def shown(kind, predicate, datatype):
    if predicate == 'dct:accessRights':  # a hold is a caution wherever it is stated
        return datatype in WORDS
    if (kind, predicate) == ('id/source-location', 'dct:identifier') and datatype == XSD + 'integer':
        return True  # the number of the source record
    allowed = CODE_SHOWN if kind.startswith('code/') else SHOWN.get(kind, ())
    return predicate in allowed and datatype in TYPES.get(predicate, WORDS)


def made_node(kind, predicate):
    """The kind of node that a shown literal becomes, because many rows share it."""
    return {'dct:accessRights': 'hold', 'smn:broodYear': 'brood-year'}.get(predicate) or (
        'age' if (kind, predicate) == ('id/age-field', 'rdf:value') else None)


def walk(start, kinds, outward, qualifiers):
    """Yield (link, neighbour, is a qualifier) along one evidence chain. The filters and the drawn chain both use this rule.

    The chain follows every link outwards, and comes back only to the nodes that qualify a node on it, which it visits first.
    It names another row or a named graph, but does not enter it: that row has its own source and its own cautions.
    """
    seen, todo = {start}, deque([start])
    while todo:
        n = todo.popleft()
        if kinds(n) == 'graph' or (kinds(n) in ROWS and n != start):
            continue
        for back, found in ((True, qualifiers(n)), (False, outward(n))):
            for link in found:
                other = link[0] if back else link[2]
                yield link, other, back
                if other not in seen:
                    seen.add(other)
                    (todo.appendleft if back else todo.append)(other)


def read(files):
    """Return the terms, links, literals and graphs of the files. No message quotes a line, which can hold a value."""
    ids, links, literals, graphs = {}, set(), set(), set()

    def number(key):
        return ids.setdefault(key, len(ids))

    for position, path in enumerate(files):
        def term(node):
            if isinstance(node, NamedNode):
                return number(node.value)
            if isinstance(node, BlankNode):  # a label is local to its file
                return number(f'_:{position}-{node.value}')
            raise ValueError(f'{path.name}: quoted triples are not supported')

        try:
            for quad in parse(path=path, format=RdfFormat.N_QUADS):
                s, p, o = term(quad.subject), curie(quad.predicate.value), quad.object
                if isinstance(quad.graph_name, NamedNode):
                    graphs.add((s, number(quad.graph_name.value)))
                if isinstance(o, Literal):
                    literals.add((s, p, o.value, o.datatype.value))
                elif p == 'sosa:hasSimpleResult':  # a result that is not a literal is still a result
                    literals.add((s, p, str(o), ''))
                else:
                    links.add((s, p, term(o)))
        except SyntaxError as error:
            raise ValueError(f'{path.name}: not valid N-Quads near line {error.lineno}') from None
    return ids, links, literals, graphs


def label_all(names, kinds, links, text):
    """A readable label for each term, from shown literals and IRIs only."""
    first = {}  # (subject, predicate, kind of the object) -> object
    for s, p, o in sorted(links):
        first.setdefault((s, p, kinds[o]), o)
    labels = [None] * len(names)

    def tail(n):
        name = names[n]
        return unquote(re.split('[/#]', name.rstrip('/#'))[-1]) or name

    def follow(n, *steps):
        for step in steps:
            n = first.get((n, *step))
            if n is None:
                return None
        return labels[n] or label(n)

    def label(n):
        kind, get = kinds[n], lambda p: text.get((n, p))
        named = get('rdfs:label') or get('foaf:name')
        match kind:
            case 'file':
                return names[n].removeprefix('urn:sha256:')[:12]
            case 'id/commit':
                return tail(n)[:12]
            case 'id/usage':
                return follow(n, ('prov:hadRole', 'code/pin-role')) or tail(n)
            case 'id/source':
                return ' · '.join(filter(None, [get('dct:identifier'), get('dcat:version')])) or tail(n)
            case 'id/source-location':
                record, column = get('dct:identifier'), get('dct:description')
                return ' · '.join(filter(None, [record and f'record {record}', column])) or tail(n)
            case 'id/rights':
                return get('dct:identifier') or tail(n)
            case 'id/variable':
                parts = [follow(n, ('iadopt:hasProperty', k)) for k in ('id/estimand', 'code/window-variable')]
                parts += [follow(n, ('dct:type', 'code/window-statistic')), follow(n, ('iadopt:hasConstraint', 'code/stage')),
                          follow(n, ('qudt:hasUnit', 'code/release-unit'))]
                return ' · '.join(filter(None, parts)) or tail(n)
            case 'id/interval':
                ends = [follow(n, (p, 'id/date')) for p in ('time:hasBeginning', 'time:hasEnd')]
                return ' to '.join(end or '?' for end in ends)
            case 'id/age-field':
                return f"Age {get('rdf:value') or 'not stated'}"
            case 'id/age-assignment':
                return follow(n, ('rdf:value', 'term')) or follow(n, ('rdf:value', 'code/age-basis')) or 'Age notation'
            case 'id/computed-result':
                return follow(n, ('dct:subject', 'id/question')) or tail(n)
            case 'id/assessment' | 'id/inference' | 'id/association':
                return describe(kind)[0]
            case 'dataset' | 'graph':
                return ' / '.join(unquote(part) for part in re.split('/(?:dataset|graph)/', names[n], maxsplit=1)[-1].split('/'))
        return named or tail(n)

    for n, kind in enumerate(kinds):
        if kind not in ROWS:
            labels[n] = label(n)
    return labels, follow


def chains(names, kinds, links):
    """For each row, every filter node on its evidence chain."""
    outward, qualifiers = defaultdict(list), defaultdict(list)
    for link in links:
        s, p, o = link
        if not is_structure(names, p, o):
            outward[s].append(link)
            if kinds[s] in SATELLITES and p in QUALIFIES:
                qualifiers[o].append(link)
    for row, kind in enumerate(kinds):
        if kind in ROWS:
            met = {n for _, n, _ in walk(row, kinds.__getitem__, outward.__getitem__, qualifiers.__getitem__)}
            yield row, [n for n in met if is_filter(kinds[n])]


def build(files, output):
    """Write the complete cache file or nothing."""
    ids, links, literals, graphs = read(files)
    names = list(ids)
    kinds = kinds_of(names, links, literals)
    text, facts = {}, []
    for s, p, value, datatype in sorted(literals):
        ok = shown(kinds[s], p, datatype)
        # A hold is a caution also when its text is hidden.
        if (ok or p == 'dct:accessRights') and (made := made_node(kinds[s], p)):
            name = value if ok else OTHER_HOLD
            key = f'{made} {name}'  # no IRI has a space
            if key not in ids:
                ids[key] = len(names)
                names.append(key)
                kinds.append(made)
                text[ids[key], 'rdfs:label'] = name
            links.add((s, p, ids[key]))
            if ok:
                text.setdefault((s, p), value)
                continue
        if ok:
            text.setdefault((s, p), value)
        facts.append((s, p, value, not ok))
    labels, follow = label_all(names, kinds, links, text)

    found = dict(chains(names, kinds, links))
    for s, g in graphs:
        if s in found and is_filter(kinds[g]):
            found[s].append(g)
    order = []
    for row, tags in found.items():
        by_kind = {kinds[n]: labels[n] for n in tags}
        place = by_kind.get('id/region') or by_kind.get('id/system')
        subject = by_kind.get('id/system') if place != by_kind.get('id/system') else None
        what = by_kind.get('id/estimand') or by_kind.get('code/window-variable')
        year, age = by_kind.get('brood-year'), by_kind.get('age')
        # Two rows about one cohort differ by their source cell or time window.
        where = follow(row, ('prov:hadPrimarySource', 'id/source-location')) or follow(row, ('sosa:phenomenonTime', 'id/interval'))
        parts = [place, subject, what, by_kind.get('code/window-statistic'), year and f'brood {year}', age and f'age {age}', where]
        labels[row] = ' · '.join(filter(None, parts)) or 'Row ' + names[row].rsplit('/', 1)[-1]
        # Rows sort by what they describe, and rows that name no place come last. The order never depends on a value.
        order.append((not place, place or '', what or '', year or '', age or '', names[row], row))
    order = [entry[-1] for entry in sorted(order)]
    bits = defaultdict(lambda: bytearray((len(order) + 7) // 8))
    for place, row in enumerate(order):
        for n in found[row]:
            bits[n][place >> 3] |= 1 << (place & 7)

    drawn = [link for link in links if not is_structure(names, link[1], link[2])]
    edges = Counter((kinds[s], p, kinds[o]) for s, p, o in drawn)
    used = {n for s, _, o in drawn for n in (s, o)} | {s for s, *_ in facts} | {g for _, g in graphs}
    overview = dict(
        files=[path.name for path in files], links=len(links), literals=len(literals), rows=len(order),
        kinds=dict(Counter(kinds[n] for n in used)), edges=[[*edge, count] for edge, count in edges.items()])

    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=output.parent, suffix='.tmp')  # readable by this user only
    os.close(handle)
    try:
        db = sqlite3.connect(temporary)
        db.executescript('''PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
            CREATE TABLE term(id INTEGER PRIMARY KEY, iri TEXT, kind TEXT, label TEXT);
            CREATE TABLE link(s INTEGER, p TEXT, o INTEGER, PRIMARY KEY(s, p, o)) WITHOUT ROWID;
            CREATE TABLE literal(s INTEGER, p TEXT, value TEXT, hidden INTEGER);
            CREATE TABLE qualifier(o INTEGER, s INTEGER, p TEXT, PRIMARY KEY(o, s, p)) WITHOUT ROWID;
            CREATE TABLE stated(s INTEGER, g INTEGER, PRIMARY KEY(s, g)) WITHOUT ROWID;
            CREATE TABLE bits(id INTEGER PRIMARY KEY, rows BLOB);
            CREATE TABLE place(position INTEGER PRIMARY KEY, id INTEGER);
            CREATE TABLE overview(json TEXT);''')
        db.executemany('INSERT INTO term VALUES(?,?,?,?)', zip(range(len(names)), names, kinds, labels, strict=True))
        db.executemany('INSERT INTO link VALUES(?,?,?)', sorted(links))
        db.executemany('INSERT INTO qualifier VALUES(?,?,?)', sorted((o, s, p) for s, p, o in links if kinds[s] in SATELLITES and p in QUALIFIES))
        db.executemany('INSERT INTO literal VALUES(?,?,?,?)', facts)
        db.executemany('INSERT INTO stated VALUES(?,?)', sorted(graphs))
        db.executemany('INSERT INTO bits VALUES(?,?)', bits.items())
        db.executemany('INSERT INTO place VALUES(?,?)', enumerate(order))
        db.execute('INSERT INTO overview VALUES(?)', [json.dumps(overview)])
        db.executescript('''CREATE INDEX link_o ON link(o, p, s); CREATE INDEX literal_s ON literal(s);
            CREATE INDEX term_kind ON term(kind, label, id); CREATE INDEX term_iri ON term(iri); ANALYZE;''')
        db.commit()
        db.close()
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)
