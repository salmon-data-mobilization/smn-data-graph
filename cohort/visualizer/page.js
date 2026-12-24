// The page asks the local server for one small view at a time and draws it. See docs/visualizer.md.
import { Drawing } from './drawing.js';

const $ = (id) => document.getElementById(id);
const count = new Intl.NumberFormat('en').format;
const MEASURED = { observation: 'sosa:hasSimpleResult', 'id/computed-result': 'dct:description' };
const DRAWN = 14; // cards in one column of a row group
let start, turn = 0;

const drawing = new Drawing($('canvas'), (card) => card.open?.(), (card) => { $('said').textContent = `${card.top}: ${card.text}`; });

async function ask(path, fields = {}) {
  const reply = await fetch(`/api/${path}?${new URLSearchParams(fields)}`)
    .catch(() => { throw new Error('The visualizer does not answer. Start it again in the terminal, then reload this page.'); });
  if (!reply.ok) throw new Error(reply.status === 404 ? 'This item is not in the graph that is open now.' : 'The server refused the request. Open the address that the terminal shows, in a current browser.');
  return reply.json();
}

// Text goes into the page with textContent only, because labels come from source files.
function el(name, fields = {}, ...inside) {
  const made = Object.assign(document.createElement(name), fields);
  made.append(...parts(inside));
  return made;
}
const parts = (inside) => inside.flat(Infinity).filter((part) => part !== null && part !== undefined);
const fill = (box, ...inside) => box.replaceChildren(...parts(inside));

const kindOf = (kind) => {
  const [one, many, role, column, filter] = start.describe[kind];
  return { one, many, role, column, filter };
};
const order = (kind) => Object.keys(start.describe).indexOf(kind);
const amount = (kind, n) => `${count(n)} ${n === 1 ? kindOf(kind).one.toLowerCase() : kindOf(kind).many.toLowerCase()}`;

function go(hash) {
  if (location.hash === hash) show(); else location.hash = hash;
}
const openNode = (item) => go(kindOf(item.kind).filter && item.rows !== 0 ? `#rows=${item.id}` : `#node=${item.id}`);

function item(node, open = () => openNode(node), kind = false) {
  return el('li', { className: node.label === 'none' ? 'none' : '' }, el('button', { type: 'button', className: 'item', onclick: open },
    kind ? el('span', { className: 'k', textContent: kindOf(node.kind).one }) : null,
    el('span', { textContent: node.label }),
    node.rows ? el('span', { className: 'n', textContent: count(node.rows) }) : null));
}

/** A list that loads its next page from the server. `first` is the answer already in hand, if any. */
function pages(total, load, make = (node) => item(node), first = null) {
  const list = el('ul'), more = el('button', { type: 'button', className: 'more' });
  let shown = 0;
  const add = (items) => {
    const old = list.children.length;
    list.append(...items.map(make));
    shown += items.length;
    more.textContent = `Show more (${count(shown)} of ${count(total)})`;
    more.hidden = shown >= total || !items.length;
    return old;
  };
  more.onclick = async () => {
    more.disabled = true; // a second click must not load the same page again
    try {
      const old = add((await load(shown)).items);
      list.children[old]?.querySelector('button').focus();
    } catch { more.textContent = 'The visualizer does not answer. Try again'; }
    more.disabled = false;
  };
  more.hidden = true;
  if (first) add(first); else load(0).then(({ items }) => add(items)).catch(() => {});
  return el('div', {}, list, more);
}

const sortCards = (cards) => cards.sort((a, b) => order(a.kind) - order(b.kind));
const card = (key, kind, top, text, more = {}) => ({ key, kind, top, text, role: kindOf(kind).role, column: kindOf(kind).column, ...more });

// --- Overview: one card for each kind ---------------------------------------------------------------------------

function overview() {
  const kinds = Object.entries(start.kinds);
  const open = (kind) => () => go(kind === 'observation' ? '#rows=' : `#kind=${encodeURIComponent(kind)}`);
  const joined = new Map();
  for (const [from, p, to, n] of start.edges) {
    if (from === to) continue;
    const edge = joined.get(`${from} ${to}`) ?? { from, to, n: 0, text: [] };
    edge.n += n; edge.text.push(p);
    joined.set(`${from} ${to}`, edge);
  }
  const top = Math.log(Math.max(...[...joined.values()].map((edge) => edge.n), 2));
  drawing.show(start.columns, sortCards(kinds.map(([kind, n]) => card(kind, kind, n === 1 ? kindOf(kind).one : kindOf(kind).many, count(n), { big: true, open: open(kind) }))),
    [...joined.values()].map((edge) => ({ ...edge, text: edge.text.join(', '), width: 1 + 4 * Math.log(edge.n) / top })));
  const results = start.kinds['id/computed-result'];
  fill($('panel'),
    el('h1', { textContent: 'What this graph holds' }),
    el('p', { textContent: `${count(start.rows)} rows, ${count(start.links)} links and ${count(start.literals)} texts and numbers from ${start.files.join(', ')}.` }),
    el('p', { className: 'quiet', textContent: 'Each card is one kind of node with its count. Read every drawing from left to right: where a row comes from, the row, what it describes, and its cautions.' }),
    el('p', { className: 'quiet', textContent: 'Measured values and result texts stay hidden until you turn on “Show values”.' }),
    el('h2', { textContent: 'Start here' }),
    el('ul', {}, item({ kind: 'observation', label: 'All rows', rows: start.rows }, () => go('#rows=')),
      results ? item({ kind: 'id/computed-result', label: 'Computed results', rows: results }, open('id/computed-result')) : null),
    start.columns.map((name, column) => {
      const here = sortCards(kinds.map(([kind, n]) => ({ kind, label: kindOf(kind).many, rows: n })).filter(({ kind }) => kindOf(kind).column === column));
      return here.length ? [el('h3', { textContent: name }), el('ul', {}, here.map((node) => item(node, open(node.kind))))] : [];
    }));
}

async function members(kind) {
  const first = await ask('kind', { kind });
  return () => {
    overview();
    drawing.select(kind);
    const { many, filter } = kindOf(kind);
    fill($('panel'), el('h1', { textContent: many }),
      el('p', { className: 'quiet', textContent: `${count(first.total)} in this graph.${filter ? ' The number beside each one counts the rows that it qualifies.' : ''}` }),
      pages(first.total, (offset) => ask('kind', { kind, offset }), undefined, first.items));
  };
}

// --- Rows: a group of rows and what divides it -------------------------------------------------------------------

async function rows(filters) {
  const [group, about] = await Promise.all([ask('rows', { filters }), filters.length ? ask('node', { id: filters.at(-1), values: values() }) : null]);
  return () => {
    const add = (node) => () => go(`#rows=${[...filters, node.id]}`);
    const drop = (node) => () => go(`#rows=${filters.filter((id) => id !== node.id)}`);
    const cards = [card('rows', 'observation', filters.length ? 'Rows that match' : 'All rows', count(group.total), { big: true, focus: true, still: true })];
    const edges = [];
    const put = (made, n) => {
      cards.push(made);
      edges.push({ ...(made.column < 3 ? { from: made.key, to: 'rows' } : { from: 'rows', to: made.key }), text: '', width: 1 + 5 * Math.sqrt(n / Math.max(group.total, 1)) });
    };
    for (const node of group.filters) put(card(`t${node.id}`, node.kind, `${kindOf(node.kind).one} · filter`, node.label, { focus: true, open: drop(node) }), group.total);
    const facets = Object.entries(group.facets).sort(([a], [b]) => order(a) - order(b));
    for (const column of new Set(facets.map(([kind]) => kindOf(kind).column))) {
      const here = facets.filter(([kind]) => kindOf(kind).column === column);
      const each = Math.max(1, Math.floor(DRAWN / here.length));
      for (const [kind, items] of here) {
        const { one, many } = kindOf(kind);
        const drawn = items.length <= each ? items : items.slice(0, each - 1);
        for (const node of drawn) put(card(`t${node.id}`, kind, `${one} · ${count(node.rows)}`, node.label, { muted: node.label === 'none', open: add(node) }), node.rows);
        if (drawn.length < items.length) put(card(`more ${kind}`, kind, drawn.length ? 'In the side panel' : many, `${count(items.length - drawn.length)} ${drawn.length ? 'more' : 'to choose from'}`, { muted: true, open: () => reveal(kind) }), 0);
      }
    }
    if (group.total <= DRAWN) for (const node of group.items) cards.push(card(`t${node.id}`, node.kind, kindOf(node.kind).one, node.label, { open: () => openNode(node) }));
    drawing.show(start.columns, sortCards(cards), edges);
    const reveal = (kind) => {
      const found = $('panel').querySelector(`details[data-kind="${CSS.escape(kind)}"]`);
      found.open = true;
      found.scrollIntoView();
      found.querySelector('summary').focus();
    };
    fill($('panel'),
      el('h1', { textContent: about ? about.label : 'All rows' }),
      about ? el('p', { className: 'quiet', textContent: kindOf(about.kind).one }) : null,
      about ? texts(about) : null,
      filters.length ? el('div', { className: 'chips' }, group.filters.map((node) => el('button', { type: 'button', textContent: `${kindOf(node.kind).one}: ${node.label} ×`, ariaLabel: `Remove the filter ${node.label}`, onclick: drop(node) }))) : null,
      el('h2', { textContent: `${count(group.total)} ${group.total === 1 ? 'row' : 'rows'}` }),
      pages(group.total, (offset) => ask('rows', { filters, offset }), undefined, group.items),
      el('h2', { textContent: 'Narrow the rows' }),
      facets.map(([kind, items]) => el('details', {}, el('summary', { textContent: `${kindOf(kind).many} (${count(items.length)})` }),
        el('ul', {}, items.map((node) => item(node, add(node)))))).map((made, i) => { made.dataset.kind = facets[i][0]; return made; }),
      about ? links(about) : null, about ? identity(about) : null);
  };
}

// --- One node: its evidence chain --------------------------------------------------------------------------------

const values = () => ($('values').checked ? '1' : '0');

function measured(node, unit) {
  if (!(node.kind in MEASURED)) return null;
  const found = node.literals.filter(({ p }) => p === MEASURED[node.kind]);
  if (!found.length) return 'No value in the source';
  return found.some(({ hidden }) => hidden) ? 'Value hidden' : found.map(({ value }) => (node.kind === 'observation' && unit ? `${value} ${unit}` : value)).join(' or ');
}

const literal = ({ p, value, hidden }) => el('p', { className: 'note' }, el('span', { className: 'quiet', textContent: `${p}  ` }),
  hidden ? el('span', { className: 'hidden', textContent: 'hidden' }) : value);
const texts = (node) => el('div', {}, node.literals.map(literal));

async function node(id) {
  const found = await ask('node', { id, values: values() });
  return () => {
    const { nodes, edges, cut, unread } = found.chain;
    const units = nodes.filter(({ kind }) => kind === 'code/release-unit');
    const unit = units.length === 1 ? units[0].label : null; // a chain that reaches another row can have two
    const cards = nodes.map((one) => card(one.id, one.kind, one.id === found.id && one.kind === 'observation' ? measured(one, unit) : kindOf(one.kind).one, one.label,
      { focus: one.id === found.id, muted: one.label === 'none', open: one.id === found.id ? null : () => openNode(one) }));
    const lines = edges.map(([from, text, to]) => ({ from, to, text, width: 1.5 }));
    for (const group of found.groups.filter((one) => one.way === 'in' && !one.items)) {
      const key = `more ${group.p} ${group.kind}`;
      cards.push(card(key, group.kind, 'In the side panel', amount(group.kind, group.count), { muted: true, open: () => $('panel').querySelector('#links').scrollIntoView() }));
      lines.push({ from: key, to: found.id, text: group.p, width: 1.5 });
    }
    drawing.show(start.columns, sortCards(cards), lines);
    const value = measured(found, unit);
    const others = nodes.filter((one) => one.id !== found.id);
    const cautions = others.filter(({ kind, aside }) => !aside && kindOf(kind).role === 'caution' && kindOf(kind).filter && kind !== 'code/intended-use');
    const chain = others.filter((one) => !cautions.includes(one));
    const rowsToo = others.some(({ kind, aside }) => !aside && kindOf(kind).role === 'row');
    const holds = cautions.some(({ kind }) => kind === 'hold');
    const listed = (some, notes) => [...new Set(some.map(({ kind }) => kind))].sort((a, b) => order(a) - order(b)).map((kind) => [
      el('h3', { textContent: kindOf(kind).one }),
      el('ul', {}, some.filter((one) => one.kind === kind).map((one) => {
        const made = item({ ...one, rows: undefined }, () => openNode(one));
        if (notes) made.append(...one.literals?.filter(({ p }) => p === 'dct:description')
          .map(({ value, hidden }) => el('p', { className: hidden ? 'note hidden' : 'note', textContent: hidden ? 'This item has a text that is hidden.' : value })) ?? []);
        return made;
      }))]);
    fill($('panel'),
      el('p', { className: 'quiet', textContent: kindOf(found.kind).one }),
      el('h1', { textContent: found.label }),
      value ? el('p', { className: value === 'Value hidden' ? 'hidden' : 'value', textContent: value }) : null,
      el('div', {}, found.literals.filter(({ p }) => !value || p !== MEASURED[found.kind]).map(literal)),
      cautions.length || rowsToo || unread ? el('section', { className: 'cautions' }, el('h2', { textContent: 'Holds, rights, pending assertions and status' }),
        unread ? el('p', { textContent: 'This chain is too long to read completely. It can have more cautions than this list.' }) : null,
        rowsToo ? el('p', { textContent: 'This chain names another row. Open that row to see its own source, holds and rights.' }) : null,
        found.kind === 'id/computed-result' && !holds ? el('p', { textContent: 'The statement names no holds of its own. The holds of the bundle that it pins still apply.' }) : null, listed(cautions.sort((a, b) => kindOf(b.kind).column - kindOf(a.kind).column), true)) : null,
      chain.length ? el('h2', { textContent: 'Evidence chain' }) : null,
      cut ? el('p', { className: 'quiet', textContent: 'This chain has more nodes than are shown here. “Links” lists every link of this node.' }) : null,
      start.columns.map((name, column) => {
        const here = chain.filter(({ kind }) => kindOf(kind).column === column);
        return here.length ? listed(here) : [];
      }),
      links(found), identity(found));
  };
}

function links(found) {
  const groups = found.groups.map(({ way, p, kind, count: n, items }) => {
    const load = (offset) => ask('links', { id: found.id, way, p, kind, offset });
    const made = el('details', {}, el('summary', { textContent: `${way === 'out' ? p : `is ${p} of`} → ${amount(kind, n)}` }));
    made.ontoggle = () => { if (made.open && made.children.length === 1) made.append(pages(n, load, undefined, items)); };
    return made;
  });
  return groups.length ? el('section', { id: 'links' }, el('h2', { textContent: 'Links' }), groups) : null;
}

const identity = (found) => el('section', {}, el('h2', { textContent: 'Identifier' }), el('code', { textContent: found.iri }),
  found.graphs.length ? el('p', { className: 'quiet', textContent: `Stated in ${found.graphs.join(', ')}` }) : null);

// --- Page --------------------------------------------------------------------------------------------------------

async function show(place = 0) {
  const mine = ++turn;
  const [, name, value] = /^#(\w+)=(.*)$/.exec(location.hash) ?? [];
  try {
    start ??= await ask('start');
    const draw = name === 'kind' ? await members(decodeURIComponent(value))
      : name === 'rows' ? await rows(value.split(',').filter(Boolean).map(Number))
        : name === 'node' ? await node(Number(value)) : overview;
    if (mine !== turn) return; // a newer request replaced this one
    $('said').textContent = '';
    draw();
    $('panel').scrollTop = place;
    document.title = `${$('panel').querySelector('h1').textContent} · Graph visualizer`;
    document.documentElement.dataset.view = mine;
  } catch (error) {
    if (mine !== turn) return;
    forget();
    fill($('panel'), el('h1', { textContent: 'Nothing to show' }),
      el('p', { textContent: error.message }));
  }
}

/** Remove every text that can hold a value, before the next answer comes and also when none comes. */
function forget() {
  drawing.clear();
  $('said').textContent = '';
  $('panel').replaceChildren();
}

let typed;
async function search() {
  const text = $('search').value.trim(), mine = typed = Symbol('search');
  if (!text) { $('hits').hidden = true; return; }
  const found = await ask('search', { q: text }).catch(() => []);
  if (mine !== typed) return;
  $('hits').replaceChildren(...(found.length ? found.map((one) => item(one, () => { close(); openNode(one); }, true)) : [el('li', { className: 'quiet', textContent: 'No match. The search covers names, not measured values.' })]));
  $('hits').hidden = false;
}
function close() { typed = null; $('hits').hidden = true; $('search').value = ''; $('canvas').focus({ preventScroll: true }); }

$('search').oninput = search;
$('find').onkeydown = (event) => {
  const buttons = [...$('hits').querySelectorAll('button')], at = buttons.indexOf(document.activeElement);
  if (event.key === 'Escape') { close(); event.preventDefault(); }
  if (event.key === 'Enter' && at < 0) buttons[0]?.click();
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const next = at + (event.key === 'ArrowDown' ? 1 : -1);
    (next < 0 ? $('search') : buttons[Math.min(next, buttons.length - 1)])?.focus();
  }
};
document.addEventListener('pointerdown', (event) => { if (!$('find').contains(event.target)) $('hits').hidden = true; });
document.addEventListener('keydown', (event) => {
  if (event.key === '/' && document.activeElement !== $('search') && !event.ctrlKey && !event.metaKey) { event.preventDefault(); $('search').focus(); $('search').select(); }
});
for (const button of document.querySelectorAll('[data-zoom]')) button.onclick = () => drawing.zoom(Number(button.dataset.zoom));
$('values').onchange = () => {
  const place = $('panel').scrollTop;
  if (!$('values').checked) forget();
  show(place);
};
// A reload or a page from the browser's memory must not start with values on.
$('values').checked = false;
addEventListener('pageshow', (event) => { if (event.persisted) { $('values').checked = false; forget(); show(); } });
addEventListener('hashchange', () => show());
show();
