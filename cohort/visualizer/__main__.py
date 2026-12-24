"""Serve a read-only visualizer of N-Quads files on this computer. See docs/visualizer.md."""

import argparse
import hashlib
import os
import sqlite3
import time
from pathlib import Path

from cohort.visualizer import index
from cohort.visualizer.server import serve


def digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def cached(files, folder):
    """The cache of exactly these files and this indexer. It is built when it does not exist."""
    view = hashlib.sha256(' '.join([index.base(), *(f'{path.name}:{digest(path)}' for path in files)]).encode()).hexdigest()[:16]
    cache = folder / f'{view}-{digest(Path(index.__file__))[:8]}.sqlite'
    if not cache.exists():
        print('Building the cache. This is necessary once for each set of files.', flush=True)
        start = time.perf_counter()
        index.build(files, cache)
        print(f'Built in {time.perf_counter() - start:.0f} s, {cache.stat().st_size / 1e6:.0f} MB: {cache}', flush=True)
        for old in folder.glob(f'{view}-*.sqlite'):  # the same files, from an earlier indexer
            if old != cache:
                old.unlink(missing_ok=True)  # another start can remove it first
    return cache


def main():
    default = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'smn-graph-visualizer'
    cli = argparse.ArgumentParser(prog='python -m cohort.visualizer', description=__doc__)
    cli.add_argument('view', type=Path, nargs='+', help='N-Quads file, for example from cohort.rdf_view')
    cli.add_argument('--port', type=int, default=8765, help='port on 127.0.0.1 (default 8765)')
    cli.add_argument('--cache', type=Path, default=default, help=f'cache folder outside the repository (default {default})')
    args = cli.parse_args()
    try:
        server = serve(cached(args.view, args.cache), args.port)
    except (OSError, ValueError, sqlite3.Error) as error:
        raise SystemExit(f'refused: {error}') from None
    print(f'Open http://127.0.0.1:{server.server_port}/ in a browser on this computer. Press Ctrl+C to stop.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
