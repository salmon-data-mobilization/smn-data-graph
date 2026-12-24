"""Measure the visualizer in a headless Chromium. Prints counts, times and memory only. See docs/visualizer.md."""

import argparse
import json
import random
import resource
import sys
import tempfile
import threading
import time
from pathlib import Path
from statistics import median

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cohort.visualizer.__main__ import cached
from cohort.visualizer.server import serve

# Resolve after the browser painted the view for the new address.
VIEW = '''(hash) => new Promise((done) => {
  const root = document.documentElement, before = root.dataset.view, start = performance.now();
  new MutationObserver((_, watch) => { if (root.dataset.view !== before) { watch.disconnect();
    requestAnimationFrame(() => setTimeout(() => done(performance.now() - start))); } }).observe(root, { attributes: true });
  location.hash = hash;
})'''
SEARCH = '''(text) => new Promise((done) => {
  const box = document.getElementById('search'), hits = document.getElementById('hits'), start = performance.now();
  new MutationObserver((_, watch) => { watch.disconnect();
    requestAnimationFrame(() => setTimeout(() => done(performance.now() - start))); }).observe(hits, { childList: true });
  box.value = text; box.dispatchEvent(new Event('input'));
})'''
# Pan with the pointer or zoom with the wheel once for each frame, and record the time between frames.
FRAMES = '''([way, frames]) => new Promise((done) => {
  const canvas = document.getElementById('canvas'), box = canvas.getBoundingClientRect(), gaps = [];
  const at = (n) => ({ clientX: box.x + box.width / 2 + 200 * Math.sin(n / 15), clientY: box.y + box.height / 2 + 100 * Math.cos(n / 15), bubbles: true, pointerId: 1, cancelable: true });
  canvas.setPointerCapture = () => {};
  let n = 0, last;
  if (way === 'pan') canvas.dispatchEvent(new PointerEvent('pointerdown', at(0)));
  const step = (now) => {
    if (last !== undefined) gaps.push(now - last);
    last = now;
    if (n++ >= frames) { canvas.dispatchEvent(new PointerEvent('pointercancel', at(n))); return done(gaps); }
    canvas.dispatchEvent(way === 'pan' ? new PointerEvent('pointermove', at(n)) : new WheelEvent('wheel', { ...at(n), deltaY: n % 60 < 30 ? -40 : 40 }));
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
})'''


def spread(times):
    times = sorted(times)
    return dict(n=len(times), median=round(median(times), 1), p95=round(times[int(0.95 * (len(times) - 1))], 1), max=round(times[-1], 1))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('view', type=Path, nargs='+')
    cli.add_argument('--browser', help='path of a Chromium program (default: the one that Playwright installed)')
    cli.add_argument('--clicks', type=int, default=40, help='nodes to open of each type')
    cli.add_argument('--scratch', type=Path, help='folder for the temporary cache (default: the system folder)')
    args = cli.parse_args()
    report = {}
    with tempfile.TemporaryDirectory(dir=args.scratch) as folder:
        start = time.perf_counter()
        cache = cached(args.view, Path(folder))
        report['build_s'], report['cache_mb'] = round(time.perf_counter() - start, 1), round(cache.stat().st_size / 1e6)
        report['build_peak_memory_mb'] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e3)
        start = time.perf_counter()
        server = serve(cached(args.view, Path(folder)), 0)
        report['later_start_s'] = round(time.perf_counter() - start, 2)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        graph, pick = server.graph, random.Random(0)
        report['rows'], report['links'] = graph.overview['rows'], graph.overview['links']
        with sync_playwright() as play:
            browser = play.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport=dict(width=1440, height=900))
            received, elsewhere = [], []
            page.on('response', lambda reply: received.append(int(reply.headers.get('content-length', 0))))
            page.on('request', lambda ask: None if ask.url.startswith((f'http://127.0.0.1:{server.server_port}/', 'data:')) else elsewhere.append(ask.url))
            opened = []
            for _ in range(5):
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.wait_for_selector('html[data-view]')
                opened.append(page.evaluate('new Promise((done) => requestAnimationFrame(() => setTimeout(() => done(performance.now()))))'))
            report['first_view_ms'] = spread(opened)
            shared = pick.sample(sorted(graph.bits), min(args.clicks, len(graph.bits)))
            widest = sorted(graph.bits, key=graph.count, reverse=True)[:5]
            report['open_shared_node_ms'] = spread([page.evaluate(VIEW, f'#rows={n}') for n in dict.fromkeys(widest + shared)])
            report['open_row_ms'] = spread([page.evaluate(VIEW, f'#node={n}') for n in pick.sample(graph.places, min(args.clicks, len(graph.places)))])
            report['open_kind_ms'] = spread([page.evaluate(VIEW, f'#kind={kind.replace("/", "%2F")}') for kind in graph.overview['kinds']])
            names = [label.split()[0] for _, label in (graph.names[n] for n in shared)]
            report['search_ms'] = spread([page.evaluate(SEARCH, text) for text in [*names, 'a', 'no-such-name']])
            page.keyboard.press('Escape')
            for view, hash in (('overview', '#'), ('rows', f'#rows={widest[0]}')):
                page.evaluate(VIEW, hash)
                for way in ('pan', 'zoom'):
                    gaps = page.evaluate(FRAMES, [way, 300])
                    report[f'{view}_{way}_frame_ms'] = spread(gaps) | dict(frames_per_second=round(1000 * len(gaps) / sum(gaps), 1))
            page.evaluate(VIEW, '#')
            session = page.context.new_cdp_session(page)
            session.send('HeapProfiler.collectGarbage')
            report['browser_script_memory_mb'] = round(session.send('Runtime.getHeapUsage')['usedSize'] / 1e6, 1)
            report['largest_answer_kb'], report['requests_elsewhere'] = round(max(received) / 1e3), len(elsewhere)
            browser.close()
        server.shutdown()
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
