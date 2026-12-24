// Draw cards in columns, joined by lines, on one canvas. It knows nothing about the graph's meaning.

const WIDTH = 156, HEIGHT = 50, GAP = 10, BETWEEN = 44, HEAD = 30;
const FONT = 'system-ui, sans-serif';

export class Drawing {
  #canvas; #ink; #open; #say; #cards = []; #lines = []; #heads = []; #size = [1, 1]; #at = null; #over = null;
  #view = { x: 0, y: 0, scale: 1 }; #asked = false; #colour = {}; #fitted = true;

  constructor(canvas, open, say) {
    this.#canvas = canvas; this.#ink = canvas.getContext('2d'); this.#open = open; this.#say = say;
    new ResizeObserver(() => this.#resize()).observe(canvas);
    const dark = matchMedia('(prefers-color-scheme: dark)');
    dark.onchange = () => { this.#readColours(); this.#ask(); };
    this.#readColours();
    this.#listen();
  }

  /** columns: names. cards: {key, column, top, text, role, big, focus, still, muted, open}. Lines of a still card are not lit. lines: {from, to, text, width}. */
  show(columns, cards, lines) {
    const used = [...new Set(cards.map((card) => card.column))].sort((a, b) => a - b);
    const stacks = used.map((column) => cards.filter((card) => card.column === column));
    const tallest = Math.max(...stacks.map((stack) => stack.length), 1) * (HEIGHT + GAP) - GAP;
    stacks.forEach((stack, i) => stack.forEach((card, j) => {
      card.x = i * (WIDTH + BETWEEN);
      card.y = HEAD + (tallest - (stack.length * (HEIGHT + GAP) - GAP)) / 2 + j * (HEIGHT + GAP);
      this.#fitText(card);
    }));
    const byKey = new Map(cards.map((card) => [card.key, card]));
    this.#cards = cards;
    this.#lines = lines.map((line) => ({ ...line, a: byKey.get(line.from), b: byKey.get(line.to) })).filter(({ a, b }) => a && b);
    this.#heads = used.map((column, i) => ({ x: i * (WIDTH + BETWEEN), text: columns[column] }));
    this.#size = [Math.max(1, used.length) * (WIDTH + BETWEEN) - BETWEEN, HEAD + tallest];
    this.#over = null;
    this.#canvas.title = '';
    this.#canvas.classList.remove('over');
    this.#at = cards.find((card) => card.focus) ?? null;
    this.fit();
  }

  /** Remove the drawing now, not at the next frame. */
  clear() { this.show([], [], []); this.#draw(); }

  select(key) { this.#at = this.#cards.find((card) => card.key === key) ?? null; this.#ask(); }

  fit() {
    const { clientWidth: w, clientHeight: h } = this.#canvas;
    const scale = Math.max(0.3, Math.min(1.25, (w - 32) / this.#size[0], (h - 64) / this.#size[1]));
    this.#view = { scale, x: (w - this.#size[0] * scale) / 2, y: Math.max(12, (h - 40 - this.#size[1] * scale) / 2) };
    this.#fitted = true;
    this.#ask();
  }

  /** Multiply the scale about one point, or fit when the factor is 0. */
  zoom(factor, x = this.#canvas.clientWidth / 2, y = this.#canvas.clientHeight / 2) {
    if (!factor) return this.fit();
    const view = this.#view, scale = Math.max(0.15, Math.min(4, view.scale * factor)), by = scale / view.scale;
    this.#view = { scale, x: x - (x - view.x) * by, y: y - (y - view.y) * by };
    this.#fitted = false;
    this.#ask();
  }

  #pan(dx, dy) { this.#view.x += dx; this.#view.y += dy; this.#fitted = false; this.#ask(); }

  #fitText(card) {
    const ink = this.#ink, room = WIDTH - 21;
    const cut = (text) => {
      if (ink.measureText(text).width <= room) return text;
      let low = 0, high = text.length;
      while (low < high) { const mid = (low + high + 1) >> 1; if (ink.measureText(`${text.slice(0, mid)}…`).width <= room) low = mid; else high = mid - 1; }
      return `${text.slice(0, low)}…`;
    };
    ink.font = `12px ${FONT}`;
    card.first = cut(card.top);
    ink.font = card.big ? `600 16px ${FONT}` : `14px ${FONT}`;
    card.second = cut(card.text);
  }

  #readColours() {
    const style = getComputedStyle(document.documentElement);
    for (const name of ['page', 'surface', 'ink', 'quiet', 'line', 'link', 'source', 'row', 'result', 'meaning', 'caution']) this.#colour[name] = style.getPropertyValue(`--${name}`).trim();
  }

  #resize() {
    const { clientWidth: w, clientHeight: h } = this.#canvas, dense = devicePixelRatio || 1;
    this.#canvas.width = Math.round(w * dense); this.#canvas.height = Math.round(h * dense);
    if (this.#fitted) this.fit();
    this.#asked = false;
    this.#draw(); // at once: a resized canvas is blank
  }

  #ask() { if (!this.#asked) { this.#asked = true; requestAnimationFrame(() => { if (this.#asked) { this.#asked = false; this.#draw(); } }); } }

  #draw() {
    const ink = this.#ink, colour = this.#colour, { x, y, scale } = this.#view, dense = devicePixelRatio || 1;
    ink.setTransform(1, 0, 0, 1, 0, 0);
    ink.clearRect(0, 0, this.#canvas.width, this.#canvas.height);
    ink.setTransform(dense * scale, 0, 0, dense * scale, dense * x, dense * y);
    ink.textBaseline = 'alphabetic';
    const near = this.#over ?? (this.#at?.still ? null : this.#at);
    ink.fillStyle = colour.quiet; ink.font = `600 12px ${FONT}`;
    for (const head of this.#heads) ink.fillText(head.text, head.x, 14);
    const names = [];
    for (const line of this.#lines) {
      const on = near && (line.a === near || line.b === near);
      const [a, b] = line.a.x <= line.b.x ? [line.a, line.b] : [line.b, line.a];
      const same = a.x === b.x, ax = a.x + WIDTH, ay = a.y + HEIGHT / 2, bx = same ? b.x + WIDTH : b.x, by = b.y + HEIGHT / 2;
      const bend = same ? 36 : Math.max(30, (bx - ax) / 2);
      ink.beginPath();
      ink.moveTo(ax, ay);
      ink.bezierCurveTo(ax + bend, ay, same ? bx + bend : bx - bend, by, bx, by);
      ink.strokeStyle = on ? colour.link : colour.line;
      ink.lineWidth = on ? line.width + 0.5 : line.width;
      ink.stroke();
      if (on && this.#over && line.text) names.push([line.text, (ax + bx) / 2 + (same ? 27 : 0), (ay + by) / 2]);
    }
    for (const card of this.#cards) {
      ink.beginPath();
      ink.roundRect(card.x, card.y, WIDTH, HEIGHT, 6);
      ink.fillStyle = colour.surface; ink.fill();
      const on = card === this.#at || card === this.#over || card.focus;
      ink.strokeStyle = on ? colour.link : colour.line; ink.lineWidth = card === this.#at || card.focus ? 2.5 : 1; ink.stroke();
      ink.globalAlpha = card.muted ? 0.4 : 1;
      ink.fillStyle = colour[card.role];
      ink.beginPath(); ink.roundRect(card.x + 5, card.y + 7, 4, HEIGHT - 14, 2); ink.fill();
      ink.globalAlpha = 1;
      ink.fillStyle = colour.quiet; ink.font = `12px ${FONT}`;
      ink.fillText(card.first, card.x + 16, card.y + 18);
      ink.fillStyle = card.muted ? colour.quiet : colour.ink; ink.font = card.big ? `600 16px ${FONT}` : `14px ${FONT}`;
      ink.fillText(card.second, card.x + 16, card.y + 38);
    }
    ink.font = `12px ${FONT}`;
    for (const [text, cx, cy] of names) {
      const width = ink.measureText(text).width + 8;
      ink.fillStyle = colour.surface; ink.fillRect(cx - width / 2, cy - 8, width, 16);
      ink.fillStyle = colour.ink; ink.fillText(text, cx - width / 2 + 4, cy + 4);
    }
  }

  #find(event) {
    const box = this.#canvas.getBoundingClientRect(), { x, y, scale } = this.#view;
    const px = (event.clientX - box.left - x) / scale, py = (event.clientY - box.top - y) / scale;
    return this.#cards.find((card) => px >= card.x && px <= card.x + WIDTH && py >= card.y && py <= card.y + HEIGHT) ?? null;
  }

  #hover(card) {
    if (card === this.#over) return;
    this.#over = card;
    this.#canvas.classList.toggle('over', Boolean(card?.open));
    this.#canvas.title = card ? `${card.top}: ${card.text}` : '';
    this.#ask();
  }

  #listen() {
    const canvas = this.#canvas, held = new Map();
    let moved = 0;
    canvas.onpointerdown = (event) => { canvas.setPointerCapture(event.pointerId); held.set(event.pointerId, [event.clientX, event.clientY]); if (held.size === 1) moved = 0; };
    canvas.onpointermove = (event) => {
      const old = held.get(event.pointerId);
      if (!old) return this.#hover(this.#find(event));
      const now = [event.clientX, event.clientY], other = [...held].find(([id]) => id !== event.pointerId)?.[1];
      if (other) { // two fingers
        const box = canvas.getBoundingClientRect(), apart = (p) => Math.hypot(p[0] - other[0], p[1] - other[1]);
        this.zoom(apart(now) / Math.max(apart(old), 1), (now[0] + other[0]) / 2 - box.left, (now[1] + other[1]) / 2 - box.top);
      }
      this.#pan((now[0] - old[0]) / held.size, (now[1] - old[1]) / held.size);
      moved += Math.abs(now[0] - old[0]) + Math.abs(now[1] - old[1]);
      held.set(event.pointerId, now);
    };
    canvas.onpointerup = (event) => {
      held.delete(event.pointerId);
      const card = moved < 5 ? this.#find(event) : null;
      if (card) { this.#at = card; this.#ask(); this.#open(card); }
    };
    canvas.onpointercancel = (event) => held.delete(event.pointerId);
    canvas.onpointerleave = () => this.#hover(null);
    canvas.addEventListener('wheel', (event) => {
      event.preventDefault();
      const box = canvas.getBoundingClientRect(), lines = event.deltaMode ? 16 : 1;
      this.zoom(Math.exp(-Math.max(-120, Math.min(120, event.deltaY * lines)) * (event.ctrlKey ? 0.01 : 0.002)), event.clientX - box.left, event.clientY - box.top);
    }, { passive: false });
    canvas.onkeydown = (event) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const way = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
      if (way && event.shiftKey) this.#pan(-60 * way[0], -60 * way[1]);
      else if (way) this.#step(way);
      else if (event.key === '+' || event.key === '=') this.zoom(1.25);
      else if (event.key === '-') this.zoom(0.8);
      else if (event.key === '0') this.fit();
      else if (event.key === 'Enter' && this.#at) this.#open(this.#at);
      else return;
      event.preventDefault();
    };
  }

  /** Move to the nearest card in one direction, and bring it into view. */
  #step([dx, dy]) {
    const from = this.#at;
    if (!from) this.#at = this.#cards[0] ?? null;
    else {
      const away = (card) => (dx ? Math.abs(card.x - from.x) * 10 + Math.abs(card.y - from.y) : Math.abs(card.y - from.y));
      const ahead = this.#cards.filter((card) => (dx ? (card.x - from.x) * dx > 0 : card.x === from.x && (card.y - from.y) * dy > 0));
      this.#at = ahead.sort((a, b) => away(a) - away(b))[0] ?? from;
    }
    if (!this.#at) return;
    this.#over = null;
    const { x, y, scale } = this.#view, { clientWidth: w, clientHeight: h } = this.#canvas;
    const left = this.#at.x * scale + x, top = this.#at.y * scale + y, fits = (low, size, room) => (low < 8 ? 8 - low : Math.min(0, room - 48 - low - size));
    this.#pan(fits(left, WIDTH * scale, w), fits(top, HEIGHT * scale, h));
    this.#say(this.#at);
  }
}
