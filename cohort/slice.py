"""Build a local cohort slice from a pinned D1 observations export. No network or SDK."""

import argparse
import csv
import io
import json
import re
import tempfile
from decimal import Decimal
from pathlib import Path

import duckdb
from salmongraph import iri
from salmongraph.graph import GraphBuilder, L
from salmongraph.io import det


# The blind-loop fitness uses. stock_recruit refers to S, not a complete S/R series.
USES = ('trend', 'stock_recruit', 'regional_sum')
TABLES = ('cohort.parquet', 'evidence_use.parquet')
OUTCOMES = {
    'G2': {'reproduced', 'cited_discrepancy', 'silent_mismatch', 'missing'},
    'G4': {'resolved', 'unresolved'},
    'G5': {'stable', 'unstable'},
    'question': {'open'},
}
FIELDS = ('stock brood_year stage estimand age age_basis event_year_basis event_year value unit '
          'status uncertainty method_detail source version source_record source_column detailed_recruit_record').split()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_record(data):
    def unique(fields):
        result = dict(fields)
        require(len(result) == len(fields), 'duplicate JSON field')
        return result
    return json.loads(data, object_pairs_hook=unique)


def digest(value):
    require(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value), 'expected SHA-256')
    return value


def text(value):
    require(isinstance(value, str) and value.strip() and value == value.strip(), 'expected nonempty text')
    return value


def number(raw):
    if not raw:
        return None  # published NA; never zero
    require(re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', raw), 'invalid abundance')
    value = Decimal(raw)
    require(value < 10**26 and value.as_tuple().exponent >= -12, 'not exact in DECIMAL(38,12)')
    return value


def evidence_status(value, checks):
    outcomes = {c['outcome'] for c in checks}
    if outcomes & {'cited_discrepancy', 'silent_mismatch', 'unstable'}:
        return 'contested'
    if 'open' in outcomes:
        return 'open-question'
    if value is None or outcomes & {'unresolved', 'missing'}:
        return 'unsupported'
    for outcome, status in [('reproduced', 'reproduced'), ('stable', 'stable'), ('resolved', 'quote-verified')]:
        if outcome in outcomes:
            return status
    return 'unsupported'


def evidence(receipt, slug, manifest_hash):
    """Normalize trusted, already performed checks, never synthesize G2/G4/G5 results."""
    if receipt is None:
        return {}, {}
    require(receipt.keys() == {'dataset', 'manifest_sha256', 'holds', 'checks'} and
            receipt['dataset'] == slug and receipt['manifest_sha256'] == manifest_hash, 'wrong receipt basis')
    holds = {}
    for sha, ids in receipt['holds'].items():
        require(isinstance(ids, list) and all(isinstance(i, str) and re.fullmatch(r'hold:[\w.-]+', i) for i in ids)
                and len(set(ids)) == len(ids), 'invalid hold declaration')
        holds[digest(sha)] = ids
    indexed = {}
    for c in receipt['checks']:
        require(c.keys() == {'source_sha256', 'source_record', 'source_column', 'use', 'test', 'outcome',
                             'reference_sha256', 'locator'}, 'invalid check fields')
        require(type(c['source_record']) is int and c['source_record'] >= 2 and c['use'] in USES and
                c['outcome'] in OUTCOMES.get(c['test'], ()), 'invalid check scope or outcome')
        cell = digest(c['source_sha256']), c['source_record'], text(c['source_column'])
        item = {k: c[k] for k in ('test', 'outcome', 'reference_sha256', 'locator')}
        digest(item['reference_sha256'])
        text(item['locator'])
        rows = indexed.setdefault((*cell, c['use']), [])
        require(item not in rows, 'duplicate check')
        rows.append(item)
    return indexed, holds


def populate(db, source, slug, receipt):
    manifest_bytes = (source / 'manifest.json').read_bytes()
    manifest_hash = det.sha256_bytes(manifest_bytes)
    manifest = read_record(manifest_bytes)
    raw = (source / 'observations.csv').read_bytes()
    require(det.sha256_bytes(raw) == manifest['outputs']['observations.csv'], 'D1 export hash mismatch')
    # Manifest keys may refer to private paths. Never follow them or export them.
    sources = {Path(k).name: digest(v) for k, v in manifest['inputs'].items()}
    require(len(sources) == len(manifest['inputs']), 'ambiguous source basename')
    checks, holds = evidence(receipt, slug, manifest_hash)
    dependencies = set(sources.values()) | {c['reference_sha256'] for items in checks.values() for c in items}
    require(holds.keys() <= dependencies, 'hold declaration without a matching input')
    rows = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
    require(rows.fieldnames and sorted(rows.fieldnames) == sorted(FIELDS), 'not a D1 observations export')

    db.execute('''CREATE TABLE cohort (
        obs_iri VARCHAR PRIMARY KEY, dataset_iri VARCHAR, stock VARCHAR, brood_year INTEGER,
        stage VARCHAR, estimand VARCHAR, age VARCHAR, age_basis VARCHAR, event_year_basis VARCHAR,
        event_year INTEGER, value DECIMAL(38,12), value_lexical VARCHAR, unit VARCHAR, source_status VARCHAR,
        uncertainty VARCHAR, method_detail VARCHAR, version VARCHAR, source_sha256 VARCHAR,
        source_record INTEGER, source_column VARCHAR, detailed_recruit_record INTEGER,
        UNIQUE(source_sha256, source_record, source_column))''')
    db.execute('''CREATE TABLE evidence_use (
        obs_iri VARCHAR, intended_use VARCHAR, evidence_status VARCHAR,
        checks STRUCT(test VARCHAR, outcome VARCHAR, reference_sha256 VARCHAR, locator VARCHAR)[],
        hold_ids VARCHAR[], unassessed_inputs VARCHAR[], PRIMARY KEY(obs_iri, intended_use))''')
    count = 0
    for r in rows:
        require(None not in r and None not in r.values(), 'incomplete D1 row')
        for f in ('stock', 'stage', 'estimand', 'event_year_basis', 'unit', 'version', 'source_column', 'uncertainty'):
            text(r[f])
        sha = sources[r['source']]
        record = int(r['source_record'])
        require(record >= 2 and r['status'] == ('provisional' if r['value'] else 'source NA'), 'invalid D1 cell')
        cell = sha, record, r['source_column']
        version = r['version']
        obs = iri.obs(slug, version, *cell)
        value = number(r['value'])
        values = (obs, iri.dataset(slug, version), r['stock'], int(r['brood_year']), r['stage'], r['estimand'],
                  r['age'] or None, r['age_basis'] or None, r['event_year_basis'], int(r['event_year']),
                  value, r['value'] or None, r['unit'], r['status'], r['uncertainty'], r['method_detail'] or None,
                  version, *cell, int(r['detailed_recruit_record']) if r['detailed_recruit_record'] else None)
        db.execute(f"INSERT INTO cohort VALUES ({','.join('?' for _ in values)})", values)
        for use in USES:
            items = sorted(checks.pop((*cell, use), []), key=det.json_bytes)
            # D1 has no dependency DAG. Take the conservative closure of the whole input manifest.
            dependencies = set(sources.values()) | {i['reference_sha256'] for i in items}
            ids = sorted({h for d in dependencies for h in holds.get(d, [])})
            db.execute('INSERT INTO evidence_use VALUES (?,?,?,?,?,?)',
                       [obs, use, evidence_status(value, items), items, ids, sorted(dependencies - holds.keys())])
        count += 1
    require(count > 0 and not checks, 'empty export or check without a matching cell')
    return manifest_hash, count


def project(db, folder):
    """Read the two Parquets back. Project discovery and provenance, never a live mapping or value."""
    graph = GraphBuilder()
    basis = iri.stable_key(*(det.sha256_file(folder / f) for f in TABLES), length=64)
    g = iri.corpus_graph('quality', basis)
    for obs, dataset, estimand, sha, record, column, use, status, checks, holds, unknown in db.execute('''
        SELECT obs_iri, dataset_iri, estimand, source_sha256, source_record, source_column,
               intended_use, evidence_status, checks, hold_ids, unassessed_inputs
        FROM read_parquet(?) c JOIN read_parquet(?) e USING (obs_iri)''',
        [str(folder / f) for f in TABLES]).fetchall():
        key = iri.stable_key(obs, use, length=64)
        claim = iri.quality('estimate-use', key)
        graph.add(obs, 'dcterms:isPartOf', dataset, g)
        graph.add(obs, 'rdfs:label', L(estimand), g)
        graph.add(obs, 'prov:wasDerivedFrom', f'urn:sha256:{sha}', g)
        graph.add(obs, 'dcterms:identifier', L(f'record {record}, column {column}'), g)
        graph.add(claim, 'dcterms:subject', obs, g)
        graph.add(claim, 'dcterms:type', iri.code('intended-use', use), g)
        graph.add(claim, 'dcterms:type', iri.code('evidence-status', status), g)
        for item in checks:
            ref = f"urn:sha256:{item['reference_sha256']}"
            witness = iri.quality('check', key, iri.stable_key(det.json_bytes(item).hex(), length=64))
            graph.add(claim, 'prov:wasDerivedFrom', witness, g)
            graph.add(witness, 'dcterms:source', ref, g)
            graph.add(witness, 'dcterms:identifier', L(item['locator']), g)
            graph.add(witness, 'dcterms:type', iri.code(item['test'].lower(), item['outcome']), g)
        for h in holds:
            graph.add(claim, 'dcterms:accessRights', L(h), g)
        if unknown:
            graph.add(claim, 'dcterms:accessRights', L('unassessed'), g)
    return graph.nquads()


def build(source, out, slug, receipt=None):
    require(not out.exists(), 'output already exists; choose a new directory')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, duckdb.connect(config={'threads': 1}) as db:
        folder = Path(tmp) / 'slice'
        folder.mkdir(mode=0o700)
        pin, count = populate(db, source, slug, receipt)
        for table, order in [('cohort', 'obs_iri'), ('evidence_use', 'obs_iri, intended_use')]:
            db.sql(f'SELECT * FROM {table} ORDER BY {order}').write_parquet(
                str(folder / f'{table}.parquet'), compression='zstd')
        (folder / 'discovery.nq').write_bytes(project(db, folder))
        det.write_json(folder / 'manifest.json', {
            'format': 'cohort-slice/1', 'scope': 'local diagnostic; not a model-input or public release',
            'input_manifest_sha256': pin, 'receipt_sha256': det.sha256_bytes(det.json_bytes(receipt)) if receipt else None,
            'dataset': slug, 'cells': count, 'duckdb': duckdb.__version__,
            'outputs': {f.name: det.sha256_file(f) for f in sorted(folder.iterdir())},
        })
        folder.rename(out)


def candidates(folder, use):
    """A narrow local evidence filter, not review, authorization or model fitness."""
    require(use in USES, 'an explicit supported use is required')
    manifest = read_record((folder / 'manifest.json').read_bytes())
    require(manifest['format'] == 'cohort-slice/1' and all(
        det.sha256_file(folder / f) == manifest['outputs'][f] for f in TABLES), 'cohort slice hash mismatch')
    with duckdb.connect() as db:
        return db.execute('''SELECT obs_iri, value FROM read_parquet(?) c JOIN read_parquet(?) e USING (obs_iri)
            WHERE intended_use = ? AND evidence_status = 'reproduced' AND value IS NOT NULL
              AND len(hold_ids) = 0 AND len(unassessed_inputs) = 0 ORDER BY obs_iri''',
            [*(str(folder / f) for f in TABLES), use]).fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('build')
    make.add_argument('source', type=Path)
    make.add_argument('out', type=Path)
    make.add_argument('--dataset', required=True)
    make.add_argument('--receipt', type=Path, help='optional trusted, pinned estimate/use check records')
    select = commands.add_parser('candidates')
    select.add_argument('folder', type=Path)
    select.add_argument('--use', required=True, choices=USES)
    args = parser.parse_args()
    if args.command == 'build':
        build(args.source, args.out, args.dataset, read_record(args.receipt.read_bytes()) if args.receipt else None)
    else:
        for obs, value in candidates(args.folder, args.use):
            print(f'{obs}\t{value:f}')


if __name__ == '__main__':
    main()