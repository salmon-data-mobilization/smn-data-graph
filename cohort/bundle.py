"""Model-input bundle: one brood-year table as a Salmon Data Package plus a model contract. Local only."""

import argparse
import json
import re
import subprocess
import tempfile
import tomllib
import warnings
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

import duckdb
import pandas as pd
from metasalmonpy import validate_salmon_datapackage, write_salmon_datapackage

from cohort.mapping_terms import ROLES, row_mapping
from cohort.release import read_json, sha, tree
from cohort.release_rules import STATUS, flag_tokens, parse_holds
from cohort.slice import require

FORMAT = 'model-input-bundle/1'
TABLE = 'units'
CONTRACT = 'metadata/model_contract.json'
PARTS = ('search_train', 'search_validation', 'sealed_test')
SPLIT = (0.6, 0.2, 0.2)
SOURCES = ('observations', 'exposures')
NEEDED = {'population', 'brood_year', 'value', 'source', 'row_id', 'evidence_status', 'rights', 'holds',
          'assumptions', 'contested_by'}
EVIDENCE = ('source', 'evidence_status', 'uncertainty', 'assumption', 'release_assumptions', 'release_terms')
REQUIRED = ('bundle', 'problem', 'stock', 'table', 'id', 'by', 'target', 'variables', 'split', 'metric', 'direction',
            'holds', 'rights', 'release', 'code_commit', 'files', 'spec')
NOT_STATED = 'none stated in release'
NO_UNCERTAINTY = (None, '', 'not supplied')  # 'not supplied' is the release's own token for an absent statement
USE = ('Model-input bundle exported from a local cohort release. A technical export only: not a use assessment, '
       'scientific approval or permission to redistribute. The holds in the model contract apply.')
KEY = dict(source='export specification', evidence_status='not_applicable', uncertainty='none: exact key',
           assumption='none', release_assumptions='none', release_terms='none')


def check_spec(spec):
    keys = {'bundle', 'problem', 'stock', 'brood_years', 'metric', 'direction', 'split', 'target', 'variable'}
    require(isinstance(spec, dict) and spec.keys() <= keys and keys - {'split'} <= spec.keys(),
            f'spec: expected the keys {sorted(keys)} (split is optional)')
    for key in ('bundle', 'problem', 'stock', 'metric'):
        require(isinstance(spec[key], str) and spec[key].strip() and '\n' not in spec[key], f'spec: {key} must be one non-empty line')
    require(re.fullmatch('[a-z][a-z0-9-]*', spec['bundle']), 'spec: bundle must be a lower-case identifier')
    require(spec['direction'] in ('minimize', 'maximize'), 'spec: direction must be minimize or maximize')
    years = spec['brood_years']
    require(isinstance(years, list) and len(years) == 2 and all(type(y) is int for y in years) and years[0] <= years[1],
            'spec: brood_years must be [FIRST, LAST]')
    fractions(spec.get('split', SPLIT))
    require(isinstance(spec['target'], dict) and isinstance(spec['variable'], list) and spec['variable'],
            'spec: expected one [target] and at least one [[variable]]')
    names = []
    for col in (spec['target'], *spec['variable']):
        require(isinstance(col, dict) and {'name', 'table'} <= col.keys() <= {'name', 'table', 'where', 'sum', 'per', 'description', 'assumption'},
                'spec: a column has name, table, where or sum (with optional per), and optional description and assumption')
        name = col['name']
        require(isinstance(name, str) and re.fullmatch('[a-z][a-z0-9_]*', name) and name not in ('id', 'by', *names),
                f'spec: invalid, reserved or repeated column name: {name}')
        names.append(name)
        require(col['table'] in SOURCES, f'spec: {name}: table must be one of {SOURCES}')
        require(('where' in col) != ('sum' in col) and ('sum' in col or 'per' not in col), f'spec: {name}: give where, or sum with optional per')
        for selector in selectors(col):
            require(isinstance(selector, dict) and selector and not {'population', 'brood_year'} & selector.keys() and
                    all(type(v) in (str, int) for v in selector.values()),
                    f'spec: {name}: a selector maps release columns to text or whole numbers (stock and brood years come from the spec)')
        for key in ('description', 'assumption'):
            require(isinstance(col.get(key, 'x'), str) and col.get(key, 'x').strip() and '\n' not in col.get(key, 'x'),
                    f'spec: {name}: {key} must be one non-empty line')
    return spec


def selectors(col):
    groups = [[col['where']]] if 'where' in col else [col['sum'], col.get('per', [])]
    require(all(isinstance(g, list) for g in groups) and groups[0] and ('per' not in col or groups[1]),
            f"spec: {col['name']}: sum and per are non-empty lists of selectors")
    return [s for g in groups for s in g]


def fractions(split):
    require(isinstance(split, (list, tuple)) and len(split) == 3 and all(type(x) in (int, float) for x in split),
            'split: expected three fractions')
    parts = [Fraction(str(x)) for x in split]
    require(all(p > 0 for p in parts) and sum(parts) == 1, 'split: expected three positive fractions that sum to 1')
    return parts


def year_split(years, split):
    """Earliest years train the search, the next validate it, and the latest are the sealed test."""
    train, validation, _ = fractions(split)
    n = len(years)
    i, j = int(n * train), int(n * (train + validation))
    parts = dict(zip(PARTS, (years[:i], years[i:j], years[j:]), strict=True))
    require(all(parts.values()), f'empty split part: {n} brood years with a target cannot fill {list(split)}')
    return parts


def release_rows(release, manifest, table, stock, first, last):
    path = release / f'{table}.parquet'
    require(path.is_file() and sha(path) == manifest.get('outputs', {}).get(path.name), f'release {table} pin mismatch')
    with duckdb.connect(config={'threads': 1}) as db:
        names = [d[0] for d in db.execute('FROM read_parquet(?) LIMIT 0', [str(path)]).description]
        require(NEEDED <= set(names), f'release {table} lacks columns: {sorted(NEEDED - set(names))}')
        rows = db.execute('FROM read_parquet(?) WHERE population = ? AND brood_year BETWEEN ? AND ? ORDER BY row_id',
                          [str(path), stock, first, last]).fetchall()
    require(rows, f'release {table} has no rows for stock {stock!r} in brood years {first}-{last}')
    return names, [dict(zip(names, r, strict=True)) for r in rows]


def select(names, rows, where, label):
    require(where.keys() <= set(names), f'{label}: release has no column {sorted(where.keys() - set(names))}')
    found = {}
    for r in rows:
        if all(r[k] == v for k, v in where.items()):
            require(r['brood_year'] not in found, f"{label}: {where} selects more than one release row for brood year {r['brood_year']}")
            found[r['brood_year']] = r
    require(found, f'{label}: {where} selects no release rows')
    return found


def exact(value):
    return None if value is None or value != value else Fraction(value)  # NaN is missing, never zero


def release_terms(rows, manifest, label):
    """Terms the release itself binds to every selected row; the exporter never supplies one."""
    rulings = manifest.get('assumption_evidence', {})
    found = set()
    for r in rows:
        proof = r.get('recipe_evidence')
        terms, _ = row_mapping(json.loads(proof)['terms'] if proof else [], r['assumptions'].split(';'), rulings)
        found.add(json.dumps(terms, sort_keys=True))
    require(len(found) == 1, f'{label}: selected release rows carry different terms')
    return json.loads(found.pop())


def build_column(col, tables, years, manifest):
    name, (names, rows) = col['name'], tables[col['table']]
    groups = [[col['where']]] if 'where' in col else [col['sum'], *([col['per']] if 'per' in col else [])]
    picked = [[select(names, rows, w, name) for w in group] for group in groups]
    values, used = [], {}
    for year in years:
        totals = []
        for group in picked:
            cells = [found.get(year) for found in group]
            used.update((c['row_id'], c) for c in cells if c)
            operands = [exact(c['value']) if c else None for c in cells]
            totals.append(None if None in operands else sum(operands, Fraction()))
        if None in totals or (len(totals) == 2 and totals[1] == 0):
            values.append(None)  # missing operand or zero divisor: missing, never zero or a partial sum
        elif len(totals) == 2:
            values.append(float(format(totals[0] / totals[1], '.12f')))
        else:
            values.append(float(totals[0]))
    used = [used[k] for k in sorted(used)]
    units = []
    for group in picked:
        found = {r.get('unit') or NOT_STATED for chosen in group for r in chosen.values()}
        require(len(found) == 1, f'{name}: selected release rows mix units: {sorted(found)}')
        units.append(found.pop())
    # An operand's statement is not the uncertainty of a derived quantity, and a statement on some years does not cover the rest.
    stated = sorted({r.get('uncertainty') for r in used} - set(NO_UNCERTAINTY)) if 'where' in col else []
    covered = stated and not any(r.get('uncertainty') in NO_UNCERTAINTY for r in used)
    require(covered or 'assumption' in col, f'{name}: the release states no uncertainty for every value; give the assumption used in its place')
    derivation = f"Release {col['table']} value where {json.dumps(groups[0][0], sort_keys=True)}."
    terms = {}
    if 'where' in col:
        terms = release_terms(used, manifest, name)
    else:
        derivation = (f"Derived: sum of release {col['table']} values where {json.dumps(groups[0], sort_keys=True)}" +
                      (f', divided by the sum where {json.dumps(groups[1], sort_keys=True)}, rounded to 12 decimal places'
                       if 'per' in col else '') + '. Missing when any operand is missing. The release has no term for a derived quantity.')
    flags = defaultdict(set)
    for r in used:
        for flag in flag_tokens(r.get('source_flags') or 'none'):
            if flag != 'none':
                flags[flag].add(r['brood_year'])
    entry = dict(
        column_name=name, column_label=name.replace('_', ' '), column_role='measurement', value_type='number', required=False,
        column_description=' '.join(filter(None, [col.get('description'), derivation])), unit_label=' per '.join(units),
        property_iri=terms.get('property_class', ''), constraint_iri=terms.get('constraint_value', ''),
        source='; '.join(sorted({r['source'] for r in used})),
        evidence_status=';'.join(f'{k}={n}' for k, n in sorted(Counter(r['evidence_status'] for r in used).items())),
        uncertainty='; '.join(stated) or NOT_STATED, assumption=col.get('assumption', 'none'),
        release_assumptions=tokens(r['assumptions'] for r in used),
        release_terms=json.dumps(terms, sort_keys=True) if terms else 'none')
    return entry, values, used, flags


def tokens(cells):
    return ';'.join(sorted({t for cell in cells for t in cell.split(';')} - {'none'})) or 'none'


def build(release, spec, folder, commit):
    """Write one bundle. The same release, spec and commit give the same bytes."""
    check_spec(spec)
    require((release / 'manifest.json').is_file(), 'expected a cohort release directory with manifest.json')
    manifest = read_json(release / 'manifest.json')
    first, last = spec['brood_years']
    years = list(range(first, last + 1))
    columns = [spec['target'], *spec['variable']]
    used_tables = sorted({c['table'] for c in columns})
    tables = {t: release_rows(release, manifest, t, spec['stock'], first, last) for t in used_tables}
    frame = pd.DataFrame({'id': [f"{spec['stock']}/{y}" for y in years], 'by': pd.array(years, dtype='Int64')})
    meta = dict(dataset_id=spec['bundle'], table_id=TABLE)
    dictionary = [
        dict(**meta, column_name='id', column_label='unit identifier', column_role='identifier', value_type='string', required=True,
             column_description='Stock and brood year, as given in the export specification.', unit_label='none (identifier)', **KEY),
        dict(**meta, column_name='by', column_label='brood year', column_role='temporal', value_type='integer', required=True,
             column_description='Brood year: the year in which the parents spawned.', unit_label='year', **KEY)]
    rows, flags = {}, defaultdict(set)
    for col in columns:
        entry, values, used, flagged = build_column(col, tables, years, manifest)
        frame[col['name']] = pd.Series(values, dtype='float64')  # None becomes NaN: an empty CSV field
        dictionary.append(dict(**meta, **entry))
        rows.update((r['row_id'], r) for r in used)
        for flag, affected in flagged.items():
            flags[flag] |= affected
    target = frame[spec['target']['name']]
    with_target = [y for y, missing in zip(years, target.isna(), strict=True) if not missing]
    split = spec.get('split', SPLIT)
    holds = set().union(*(parse_holds(r['holds']) for r in rows.values()))
    statements = manifest.get('assumptions', {})
    applied = tokens(r['assumptions'] for r in rows.values())
    applied = [] if applied == 'none' else applied.split(';')
    require(set(applied) <= statements.keys(), 'release rows cite an assumption the manifest does not state')
    dataset = pd.DataFrame([dict(dataset_id=spec['bundle'], title=f"Model-input bundle {spec['bundle']}", description=USE)])
    table = pd.DataFrame([dict(**meta, file_name=f'data/{TABLE}.csv', table_label='Model input units', primary_key='id',
                               description='One row per brood year of the stock named in the model contract. Missing is not zero.',
                               observation_unit='One brood (population × brood year)')])
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)  # the SDK reminds that term fields are blank; they are, explicitly
        write_salmon_datapackage({TABLE: frame}, dataset, table, pd.DataFrame(dictionary), None, path=str(folder))
    contract = dict(
        format=FORMAT, use=USE, bundle=spec['bundle'], problem=spec['problem'], stock=spec['stock'], table=TABLE,
        id='id', by='by', target=spec['target']['name'], variables=[c['name'] for c in spec['variable']],
        split=dict(method='brood-year order', fractions=list(split), **year_split(with_target, split),
                   no_target=sorted(set(years) - set(with_target))),
        metric=spec['metric'], direction=spec['direction'],
        holds=';'.join(sorted(holds - {'none'})) or 'none', rights=sorted({r['rights'] for r in rows.values()}),
        contested_by=tokens(r['contested_by'] for r in rows.values()),
        assumptions={k: statements[k] for k in applied},
        source_flags={flag: sorted(affected) for flag, affected in sorted(flags.items())},
        release=dict(manifest_sha256=sha(release / 'manifest.json'), profile=manifest.get('profile'),
                     tables={f'{t}.parquet': manifest['outputs'][f'{t}.parquet'] for t in used_tables}),
        code_commit=commit, spec=spec,
        files={name: sha(folder / name) for name in (f'data/{TABLE}.csv', 'metadata/column_dictionary.csv')})
    (folder / CONTRACT).write_text(json.dumps(contract, sort_keys=True, indent=2) + '\n', encoding='utf-8')


def export(release, spec_path, out):
    require(not out.exists() and not out.resolve().is_relative_to(release.resolve()), 'choose a fresh output outside the release')
    with spec_path.open('rb') as fp:
        spec = tomllib.load(fp)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parent, encoding='utf-8').strip()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=out.name + '-stage-', dir=out.parent) as tmp:
        stage = Path(tmp) / 'bundle'
        build(release, spec, stage, commit)
        check(stage, release)  # also a second, independent build that must give the same bytes
        stage.rename(out)
    return read_json(out / CONTRACT)


def text(value):
    return '' if value is None or pd.isna(value) else str(value).strip()


def check_dictionary(dictionary, names, table, key_columns):
    entries = {text(r['column_name']): {k: text(v) for k, v in r.items()}
               for r in dictionary.to_dict('records') if text(r['table_id']) == table}
    require(list(entries) == names, 'the dictionary does not describe exactly the data columns')
    for name, row in entries.items():
        for field in ('unit_label', *EVIDENCE):
            require(row.get(field), f'{name}: the dictionary lacks {field}')
        terms = {} if row['release_terms'] == 'none' else json.loads(row['release_terms'])
        require(isinstance(terms, dict) and (terms or row['release_terms'] == 'none') and terms.keys() <= set(ROLES) and
                all(isinstance(v, str) and re.fullmatch(r'https?://\S+', v) for v in terms.values()),
                f'{name}: release_terms must be none or a role-to-IRI object')
        require(row.get('property_iri', '') == terms.get('property_class', '') and
                row.get('constraint_iri', '') == terms.get('constraint_value', '') and not row.get('term_iri'),
                f'{name}: a term field differs from release_terms')
        if name in key_columns:
            require(row['evidence_status'] == 'not_applicable', f'{name}: a key column has no evidence status')
            continue
        counts = [part.partition('=') for part in row['evidence_status'].split(';')]
        require(all(k in STATUS and n.isdecimal() and int(n) > 0 for k, _, n in counts) and
                len({k for k, _, _ in counts}) == len(counts), f'{name}: invalid evidence status')
        require(row['uncertainty'] != NOT_STATED or row['assumption'] != 'none',
                f'{name}: neither an uncertainty nor the assumption used in its place')


def check_split(split, years, has_target):
    require(isinstance(split, dict) and all(isinstance(split.get(p), list) for p in (*PARTS, 'no_target')), 'split: incomplete')
    assigned = [y for p in PARTS for y in split[p]]
    require(all(split[p] for p in PARTS), 'split: empty part')
    require(len(set(assigned)) == len(assigned) and not set(assigned) & set(split['no_target']), 'split: a year is in two parts')
    require(assigned == sorted(assigned), 'split: years are out of order; sealed test years must come last')
    require(sorted(assigned + split['no_target']) == years, 'split: its years are not the brood years of the table')
    require(all(has_target[y] for y in assigned) and not any(has_target[y] for y in split['no_target']),
            'split: target presence disagrees with the table')
    require(year_split(assigned, split.get('fractions')) == {p: split[p] for p in PARTS}, 'split: parts do not follow the stated fractions')


def check(bundle, release=None):
    """Validate a bundle on its own; with the release, also confirm its hash and re-derive every byte."""
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)  # expected reminders: blank term fields and contact placeholders
        package = validate_salmon_datapackage(bundle)['package']
    require((bundle / CONTRACT).is_file(), 'no model contract')
    contract = read_json(bundle / CONTRACT)
    require(contract.get('format') == FORMAT, 'unknown model contract format')
    for key in REQUIRED:
        require(contract.get(key) not in (None, '', [], {}), f'contract: missing {key}')
    for key in ('problem', 'metric', 'id', 'by', 'target'):
        require(isinstance(contract[key], str) and contract[key].strip() and '\n' not in contract[key], f'contract: {key} must be one line')
    require(contract['direction'] in ('minimize', 'maximize'), 'contract: direction must be minimize or maximize')
    require(isinstance(contract['variables'], list) and all(isinstance(v, str) for v in contract['variables']), 'contract: variables must be a list of column names')
    names = [contract['id'], contract['by'], contract['target'], *contract['variables']]
    require(len(set(names)) == len(names) and contract['table'] in package['resources'], 'contract: repeated column or unknown table')
    frame = package['resources'][contract['table']]
    require(list(frame.columns) == names, 'contract columns differ from the data table')
    ids, by = frame[contract['id']], frame[contract['by']]
    require(not ids.isna().any() and ids.is_unique and not by.isna().any() and all(float(y).is_integer() for y in by),
            'id and by must be present, and id unique')
    years = [int(y) for y in by]
    require(years == sorted(set(years)), 'expected one row per brood year, in year order')
    check_dictionary(package['dictionary'], names, contract['table'], names[:2])
    check_split(contract['split'], years, dict(zip(years, ~frame[contract['target']].isna(), strict=True)))
    require(isinstance(contract['holds'], str) and ';'.join(sorted(parse_holds(contract['holds']))) == contract['holds'], 'contract: noncanonical holds')
    pins = contract['release']
    require(isinstance(pins, dict) and re.fullmatch('[0-9a-f]{64}', str(pins.get('manifest_sha256'))) and
            re.fullmatch('[0-9a-f]{40}', str(contract['code_commit'])), 'contract: expected a release SHA-256 and a code commit')
    require(isinstance(contract['files'], dict) and contract['files'].keys() == {f"data/{contract['table']}.csv", 'metadata/column_dictionary.csv'} and
            all(sha(bundle / name) == digest for name, digest in contract['files'].items()), 'data or dictionary changed after export')
    if release is not None:
        require(sha(release / 'manifest.json') == pins['manifest_sha256'], 'release hash differs from the bundle record')
        with tempfile.TemporaryDirectory() as tmp:
            build(release, contract['spec'], Path(tmp) / 'bundle', contract['code_commit'])
            require(tree(Path(tmp) / 'bundle') == tree(bundle), 'bundle differs from a fresh export of this release by the current code')
    return contract


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    e = commands.add_parser('export', help='write a new bundle from a local cohort release and a TOML specification')
    e.add_argument('release', type=Path)
    e.add_argument('spec', type=Path)
    e.add_argument('output', type=Path)
    c = commands.add_parser('check', help='validate a bundle; with --release, also against the release it names')
    c.add_argument('bundle', type=Path)
    c.add_argument('--release', type=Path)
    args = parser.parse_args()
    contract = export(args.release, args.spec, args.output) if args.command == 'export' else check(args.bundle, args.release)
    # Values stay in the bundle; print only the shape of the hand-off.
    print(json.dumps(dict(bundle=contract['bundle'], target=contract['target'], variables=contract['variables'], holds=contract['holds'],
                          split={p: len(contract['split'][p]) for p in (*PARTS, 'no_target')},
                          release_manifest_sha256=contract['release']['manifest_sha256'], code_commit=contract['code_commit']),
                     sort_keys=True))


if __name__ == '__main__':
    main()
