"""Local CSV SDP logical projection with physical evidence. No inferred cohort mapping."""

import csv
import tempfile
from collections import defaultdict
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path

import duckdb
import pandas as pd
from metasalmonpy import extract_sdp_observations, read_salmon_datapackage, read_sdp_observation_structures
from salmongraph import iri
from salmongraph.graph import GraphBuilder, L
from salmongraph.io import det

from cohort.slice import require

MAX_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 20_000
RESERVED = {'obs_iri', 'source_sha256', 'source_column', 'source_records', 'source_tokens'}


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = csv.DictReader(f)
        require(rows.fieldnames and len(rows.fieldnames) <= 256 and
                len(rows.fieldnames) == len(set(rows.fieldnames)), 'invalid CSV header')
        for n, row in enumerate(rows, 2):
            require(n <= MAX_RECORDS + 1 and None not in row and None not in row.values(), 'invalid or oversized CSV')
            yield n, row


def snapshot(package, dest):
    """Freeze regular local package files; validate all paths the SDK will open before extraction."""
    require(package.is_dir() and not package.is_symlink(), 'expected local package directory')
    pins, total = {}, 0
    for i, p in enumerate(package.rglob('*')):
        require(i < 512 and not p.is_symlink(), 'unsupported package inventory')
        if p.is_dir():
            continue
        require(p.is_file(), 'non-regular package member')
        total += p.stat().st_size
        require(total <= MAX_BYTES, 'package exceeds byte bound')
        content = p.read_bytes()
        name = p.relative_to(package)
        dst = dest / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(content)
        pins[name.as_posix()] = det.sha256_bytes(content)
    for name in ['datapackage.json', 'metadata/dataset.csv', 'metadata/tables.csv', 'metadata/column_dictionary.csv']:
        require(name in pins, 'canonical CSV metadata required')
    tables = {}
    for _, row in csv_rows(dest / 'metadata/tables.csv'):
        name = row['file_name']
        require(name in pins and name.startswith('data/') and name.endswith('.csv') and
                row['table_id'] not in tables and name not in tables.values(), 'expected distinct local CSV tables')
        tables[row['table_id']] = name
    for name in tables.values():
        for _ in csv_rows(dest / name):  # bound every table before SDK whole-package validation
            pass
    return pins, tables


def comparable(value, kind):
    """A conservative comparison only. Normalization and grain validation belong to the SDK."""
    if pd.isna(value) or value == '':
        return None
    if kind in ('integer', 'number'):
        numeric = Decimal(str(value))
        require(numeric.is_finite(), 'non-finite component')
        return numeric
    require(kind == 'string', 'unsupported component type')
    return str(value)


def build_sdp(package, out, table, structure):
    require(version('metasalmonpy') == '0.6.0', 'supported SDK is MetaSalmonPy 0.6.0')
    require(not out.exists() and not out.resolve().is_relative_to(package.resolve()), 'choose fresh output outside input')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, duckdb.connect(config={'threads': 1}) as db:
        root = Path(tmp) / 'input'
        pins, tables = snapshot(package, root)
        require(table in tables, 'table not found')
        basis = det.sha256_bytes(det.json_bytes(pins))
        source = tables[table]
        sha = pins[source]
        frame = extract_sdp_observations(root, table_id=table, observation_structure_id=structure)[f'{table}::{structure}']
        components = read_sdp_observation_structures(root, validate=False)['components']
        selected = components[(components.table_id == table) & (components.observation_structure_id == structure)]
        measure, = selected.loc[selected.component_role == 'measure', 'column_name']
        kinds = {r['column_name']: r['value_type'] for _, r in csv_rows(root / 'metadata/column_dictionary.csv')
                 if r['table_id'] == table}
        cols = list(frame.columns)
        require(len(set(c.casefold() for c in cols) | RESERVED) == len(cols) + len(RESERVED) and
                all(kinds[c] in ('string', 'integer', 'number') for c in cols), 'ambiguous or unsupported columns')
        require(kinds[measure] in ('integer', 'number'), 'numeric measure required')

        def key(values):
            return tuple(comparable(v, kinds[c]) for c, v in zip(cols, values, strict=True))

        matches, gaps = defaultdict(list), []
        # The pinned SDK's resource reader preserves physical order and applies dictionary
        # coercions before grain collapse. Pair it with the lexical reread of the same
        # frozen file; do not try to reimplement its normalization of identifiers.
        typed_rows = read_salmon_datapackage(str(root))['resources'][table][cols]
        for (record, row), normalized in zip(csv_rows(root / source),
                                             typed_rows.itertuples(index=False, name=None), strict=True):
            if not row[measure].strip():
                gaps.append((sha, record, measure, row[measure]))
            else:
                matches[key(normalized)].append((record, row[measure]))
        ids, records, tokens = [], [], []
        for values in frame.itertuples(index=False, name=None):
            cells = matches.pop(key(values), None)
            require(cells, 'SDK row cannot be reconciled to the packaged source')
            witnesses, lexical = zip(*cells)
            ids.append(iri.obs('sdp-logical', basis, table, structure, witnesses[0], measure))
            records.append(list(witnesses))
            tokens.append(list(lexical))
        require(not matches, 'nonblank source cell absent from SDK output')

        folder = Path(tmp) / 'out'
        folder.mkdir(mode=0o700)
        frame = frame.assign(obs_iri=ids, source_sha256=sha, source_column=measure,
                             source_records=records, source_tokens=tokens)
        db.register('sdk_rows', frame)
        # Explicit column types even for all-missing measures (SDK then returns a zero-row frame).
        sql_types = {'string': 'VARCHAR', 'integer': 'BIGINT', 'number': 'DOUBLE'}
        typed = {**{c: sql_types[kinds[c]] for c in cols}, 'obs_iri': 'VARCHAR', 'source_sha256': 'VARCHAR',
                 'source_column': 'VARCHAR', 'source_records': 'INTEGER[]', 'source_tokens': 'VARCHAR[]'}
        def cast(c, t):
            quoted = '"' + c.replace('"', '""') + '"'
            return f'{quoted}::{t} AS {quoted}'
        query = ', '.join(cast(c, t) for c, t in typed.items())
        logical = folder / 'logical.parquet'
        db.sql(f'SELECT {query} FROM sdk_rows ORDER BY obs_iri').write_parquet(str(logical), compression='zstd')
        db.execute('CREATE TABLE gaps(source_sha256 VARCHAR, source_record INTEGER, source_column VARCHAR, source_token VARCHAR)')
        if gaps:
            gap_frame = pd.DataFrame(gaps, columns=['source_sha256', 'source_record', 'source_column', 'source_token'])
            db.register('gap_rows', gap_frame)
            db.execute('INSERT INTO gaps SELECT * FROM gap_rows')
        db.sql('SELECT * FROM gaps ORDER BY source_record').write_parquet(str(folder / 'gaps.parquet'), compression='zstd')
        graph = GraphBuilder()
        g = iri.named_graph('sdp-logical', basis, 'provenance')
        for obs, digest, col, locs in db.execute('SELECT obs_iri, source_sha256, source_column, source_records '
                                                 'FROM read_parquet(?)', [str(logical)]).fetchall():
            graph.add(obs, 'dcterms:isPartOf', iri.dataset('sdp-logical', basis), g)
            graph.add(obs, 'prov:wasDerivedFrom', 'urn:sha256:' + digest, g)
            for i in locs:
                graph.add(obs, 'dcterms:identifier', L(f'record {i}, column {col}'), g)
        (folder / 'discovery.nq').write_bytes(graph.nquads())
        det.write_json(folder / 'manifest.json', {
            'format': 'sdp-logical/1', 'scope': 'local only; no evidence, rights or cohort mapping asserted',
            'sdk': version('metasalmonpy'), 'package_sha256': basis, 'source_sha256': sha,
            'table': table, 'structure': structure, 'measure': measure, 'components': cols,
            'logical_rows': len(ids), 'blank_packaged_cells': len(gaps),
            'outputs': {f.name: det.sha256_file(f) for f in sorted(folder.iterdir())},
        })
        folder.rename(out)