"""Answer the page from the cache, on this computer only. See docs/visualizer.md."""

import json
import re
import sqlite3
import threading
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from cohort.visualizer.index import COLUMNS, KINDS, PER_ROW, STRUCTURE, curie, describe, is_filter, walk

PAGE = 50
CHAIN_LIMIT = 150  # nodes drawn in one evidence chain, besides its cautions, which are all drawn
WALK_LIMIT = 5000  # nodes that one request enters
NEAR_LIMIT = 8  # incoming nodes drawn one by one; a larger group is drawn as one count
FILES = {'/': ('page.html', 'text/html'), '/page.js': ('page.js', 'text/javascript'), '/drawing.js': ('drawing.js', 'text/javascript'),
         '/page.css': ('page.css', 'text/css')}
HEADERS = {
    # The browser itself refuses every request that does not go to this server.
    'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
    'Cross-Origin-Resource-Policy': 'same-origin',
}


class Graph:
    """Read-only questions to one cache. A hidden literal leaves here only when the caller asks for values."""

    def __init__(self, cache):
        self.cache, self.local = cache, threading.local()
        self.overview = json.loads(self.sql('SELECT json FROM overview')[0][0])
        self.places = [n for n, in self.sql('SELECT id FROM place ORDER BY position')]
        self.bits = {n: int.from_bytes(rows, 'little') for n, rows in self.sql('SELECT id, rows FROM bits')}
        self.names = {n: (kind, label) for n, kind, label in self.sql(
            'SELECT id, kind, label FROM term WHERE id IN (SELECT id FROM bits)')}
        self.structure = {n for n, iri in self.sql("SELECT id, iri FROM term WHERE kind = 'term'") if curie(iri) in STRUCTURE}
        per_row = ','.join(f"'{kind}'" for kind in sorted(PER_ROW))
        about = defaultdict(list)
        for n, value in self.sql(f'''SELECT s, value FROM literal JOIN term ON id = s
                WHERE NOT hidden AND kind NOT IN ({per_row})'''):
            about[n].append(value)
        self.searched = [(label.casefold(), ' '.join([label, *about[n], iri]).casefold(), n, kind, label) for n, iri, kind, label
                         in self.sql(f'SELECT id, iri, kind, label FROM term WHERE kind NOT IN ({per_row})')]

    def sql(self, query, values=()):
        if not hasattr(self.local, 'db'):
            self.local.db = sqlite3.connect(f'{self.cache.resolve().as_uri()}?mode=ro', uri=True)
        return self.local.db.execute(query, values).fetchall()

    def terms(self, ids):
        found = self.sql('SELECT id, kind, label FROM term WHERE id IN (SELECT value FROM json_each(?))', [json.dumps(list(ids))])
        return {n: dict(id=n, kind=kind, label=label) for n, kind, label in found}

    def start(self):
        order = {kind: place for place, kind in enumerate(KINDS)}
        kinds = {*KINDS} | {kind for kind, in self.sql('SELECT DISTINCT kind FROM term')}
        return self.overview | dict(columns=COLUMNS, describe={
            kind: [*describe(kind), is_filter(kind)] for kind in sorted(kinds, key=lambda kind: (order.get(kind, len(order)), kind))})

    def search(self, text, limit=40):
        words = text.casefold().split()
        if not words:
            return []
        # A pasted identifier can name any node, also one that the text search does not hold.
        exact = [dict(id=n, kind=kind, label=label, rows=self.count(n)) for n, kind, label in self.sql(
            'SELECT id, kind, label FROM term WHERE iri = ?', [text.strip().removeprefix('<').removesuffix('>')])]
        hits = []
        for label, everything, n, kind, shown in self.searched:
            if all(word in everything for word in words):
                in_label = all(word in label for word in words)
                hits.append((not in_label, not label.startswith(words[0]), -self.count(n), kind != 'id/computed-result', shown, n, kind))
        found = [dict(id=n, kind=kind, label=label, rows=-rows) for _, _, rows, _, label, n, kind in sorted(hits)[:limit]]
        return exact + [hit for hit in found if hit not in exact]

    def count(self, n):
        return self.bits[n].bit_count() if n in self.bits else 0

    def members(self, kind, offset=0):
        """The nodes of one kind. Filters come first by the number of rows that they qualify."""
        if is_filter(kind):
            found = sorted((-self.count(n), label, n) for n, (k, label) in self.names.items() if k == kind)
            known = {n for *_, n in found}
            found += [(0, label, n) for n, label in self.sql('SELECT id, label FROM term WHERE kind = ? ORDER BY label, id', [kind])
                      if n not in known]
            items = [dict(id=n, kind=kind, label=label, rows=-rows) for rows, label, n in found[offset:offset + PAGE]]
            return dict(kind=kind, total=len(found), offset=offset, items=items)
        total = self.sql('SELECT count(*) FROM term WHERE kind = ?', [kind])[0][0]
        items = [dict(id=n, kind=kind, label=label) for n, label in self.sql(
            'SELECT id, label FROM term WHERE kind = ? ORDER BY label, id LIMIT ? OFFSET ?', [kind, PAGE, offset])]
        return dict(kind=kind, total=total, offset=offset, items=items)

    def rows(self, filters, offset=0):
        """The rows that every filter qualifies, and how the other filters divide them."""
        if any(n not in self.bits for n in filters):
            raise KeyError('not a filter')
        current = (1 << len(self.places)) - 1
        for n in filters:
            current &= self.bits[n]
        facets = defaultdict(list)
        for n, (kind, label) in self.names.items():
            if n not in filters and (count := (current & self.bits[n]).bit_count()):
                facets[kind].append(dict(id=n, kind=kind, label=label, rows=count))
        for kind, items in facets.items():
            items.sort(key=lambda item: (item['label'],) if kind in ('brood-year', 'age') else (-item['rows'], item['label']))
        page, flags, position = [], bin(current)[:1:-1], -1
        for _ in range(offset + PAGE):
            position = flags.find('1', position + 1)
            if position < 0:
                break
            page.append(self.places[position])
        page = page[offset:]
        terms = self.terms(page)
        return dict(total=current.bit_count(), offset=offset, items=[terms[n] for n in page], facets=facets,
                    filters=[dict(id=n, kind=self.names[n][0], label=self.names[n][1], rows=self.count(n)) for n in filters])

    def literals(self, ids, values):
        found = defaultdict(list)
        for s, p, value, hidden in self.sql('''SELECT s, p, value, hidden FROM literal
                WHERE s IN (SELECT value FROM json_each(?)) ORDER BY s, p, value''', [json.dumps(ids)]):
            found[s].append(dict(p=p, hidden=True) if hidden and not values else dict(p=p, value=value))
        return found

    def node(self, n, values=False):
        """One node: its literals, its links by predicate and kind, and its evidence chain."""
        found = self.sql('SELECT iri, kind, label FROM term WHERE id = ?', [n])
        if not found:
            raise KeyError('no such node')
        iri, kind, label = found[0]
        out = self.sql('SELECT p, kind, count(*) FROM link JOIN term ON id = o WHERE s = ? GROUP BY 1, 2 ORDER BY 1, 2', [n])
        into = self.sql('SELECT p, kind, count(*) FROM link JOIN term ON id = s WHERE o = ? GROUP BY 1, 2 ORDER BY 1, 2', [n])
        groups = [dict(way=way, p=p, kind=k, count=count) for way, found in (('out', out), ('in', into)) for p, k, count in found]
        for group in groups:
            if group['count'] <= NEAR_LIMIT:
                group['items'] = self.linked(n, group['way'], group['p'], group['kind'])['items']
        nodes, edges, cut, unread = self.chain(n, groups)
        literals = self.literals(list(nodes), values)
        for m, item in nodes.items():
            item['literals'] = literals.get(m, [])
        stated = self.sql('SELECT label FROM stated JOIN term ON id = g WHERE s = ? ORDER BY label', [n])
        return dict(id=n, iri=iri, kind=kind, label=label, rows=self.count(n), literals=literals.get(n, []), groups=groups,
                    graphs=[g for g, in stated], chain=dict(nodes=list(nodes.values()), edges=edges, cut=cut, unread=unread))

    def chain(self, n, groups):
        """The part of one evidence chain to draw: every caution, then as many other nodes as the limit allows.

        `cut` is true when a node of the chain is not in the answer, and `unread` when the chain was too long to read, so that
        a caution can also be missing.
        """
        terms, links, entered = self.terms([n]), [], 0

        def outward(m):
            nonlocal entered
            entered += 1
            if entered > WALK_LIMIT:
                return []
            found = self.sql('SELECT p, id, kind, label FROM link JOIN term ON id = o WHERE s = ?', [m])
            return note([((m, p, o), o, kind, label) for p, o, kind, label in found if o not in self.structure])

        def qualifiers(m):
            found = self.sql('SELECT p, id, kind, label FROM qualifier JOIN term ON id = s WHERE o = ?', [m])
            return note([((s, p, m), s, kind, label) for p, s, kind, label in found])

        def note(found):
            for _, other, kind, label in found:
                terms.setdefault(other, dict(id=other, kind=kind, label=label, rows=self.count(other)))
            return [link for link, *_ in found]

        for link, _, _ in walk(n, lambda m: terms[m]['kind'], outward, qualifiers):
            links.append(link)
        met = defaultdict(int)
        others = []
        for place, item in enumerate(terms.values()):
            if item['id'] != n and describe(item['kind'])[2] != 'caution':
                others.append((met[item['kind']], place, item['id']))
                met[item['kind']] += 1
        # One node of each kind comes before the second of any kind, so many source cells cannot push out the population.
        left_out = {m for *_, m in sorted(others)[CHAIN_LIMIT - 1:]}
        nodes = {m: item for m, item in terms.items() if m not in left_out}
        edges = {(s, p, o) for s, p, o in links if s in nodes and o in nodes}
        for group in groups:  # the direct neighbours that point to this node, and are not on its chain
            if group['way'] == 'in':
                for item in group.get('items', []):
                    nodes.setdefault(item['id'], item | dict(aside=True))
                    edges.add((item['id'], group['p'], n))
        unread = entered > WALK_LIMIT
        return nodes, sorted(edges), unread or bool(left_out), unread

    def linked(self, n, way, p, kind, offset=0):
        here, there = ('s', 'o') if way == 'out' else ('o', 's')
        found = self.sql(f'''SELECT id, label FROM link JOIN term ON id = {there} WHERE {here} = ? AND p = ? AND kind = ?
            ORDER BY {there} LIMIT ? OFFSET ?''', [n, p, kind, PAGE, offset])
        return dict(offset=offset, items=[dict(id=m, kind=kind, label=label, rows=self.count(m)) for m, label in found])


def answer(graph, path, ask):
    """The JSON answer to one request path. `ask` reads one query field."""
    offset = max(int(ask('offset') or 0), 0)
    match path:
        case '/api/start':
            return graph.start()
        case '/api/search':
            return graph.search(ask('q'))
        case '/api/kind':
            return graph.members(ask('kind'), offset)
        case '/api/rows':
            return graph.rows([int(n) for n in ask('filters').split(',') if n], offset)
        case '/api/node':
            return graph.node(int(ask('id')), values=ask('values') == '1')
        case '/api/links':
            return graph.linked(int(ask('id')), ask('way'), ask('p'), ask('kind'), offset)
    raise KeyError(path)


def allowed(headers, data, start):
    """Whether this program's own page sent the request. A browser states where a request comes from, and a page cannot change it.

    Any link can open the start page, which holds no data. Only that page gets the data.
    """
    hosts, origin, site = headers.get_all('Host', []), headers.get('Origin'), headers.get('Sec-Fetch-Site')
    if len(hosts) != 1 or not re.fullmatch(r'(127\.0\.0\.1|localhost)(:[0-9]{1,5})?', hosts[0]):
        return False  # a web page elsewhere can point its own name at 127.0.0.1
    if origin not in (None, f'http://{hosts[0]}'):
        return False
    return site == 'same-origin' if data else start or site in (None, 'none', 'same-origin')


def serve(cache, port):
    """Return a server that is bound to the loopback address. The caller runs it."""
    graph = Graph(cache)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_GET(self):
            path, _, fields = self.path.partition('?')
            if not allowed(self.headers, path.startswith('/api/'), path == '/'):
                return self.reply(403, b'{"error": "only the page on 127.0.0.1 gets an answer here"}')
            if path in FILES:
                name, kind = FILES[path]
                return self.reply(200, (Path(__file__).parent / name).read_bytes(), kind)
            query = parse_qs(fields)
            try:
                body = answer(graph, path, lambda name: query.get(name, [''])[0])
            except (KeyError, ValueError, OverflowError):
                return self.reply(404, b'{"error": "not found"}')
            self.reply(200, json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode())

        def reply(self, status, body, kind='application/json'):
            self.send_response(status)
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.send_header('Content-Type', f'{kind}; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass  # a search text or a node is nobody's log line

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.graph = graph
    return server
