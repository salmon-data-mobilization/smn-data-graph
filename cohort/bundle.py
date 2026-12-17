"""Model-input bundle: one brood-year table as a Salmon Data Package plus a model contract. Local only."""

import argparse
import csv
import json
import math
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
FILES = (f'data/{TABLE}.csv', 'metadata/column_dictionary.csv')
RECORDED = {'split', 'holds', 'rights', 'contested_by', 'assumptions', 'source_flags', 'release', 'code_commit', 'files', 'spec'}
NOT_STATED = 'none stated in release'
NO_UNCERTAINTY = (None, '', 'not supplied')  # 'not supplied' is the release's own token for an absent statement
PLACEHOLDERS = {'none', 'n/a', 'na', 'not applicable', 'not stated', 'not supplied', 'unknown', 'tbd', NOT_STATED}
USE = ('Model-input bundle exported from a local cohort release. A technical export only: not a use assessment, '
       'scientific approval or permission to redistribute. The holds in the model contract apply.')
KEY = dict(source='export specification', evidence_status='not_applicable', uncertainty='none: exact key',
           assumption='none', release_assumptions='none', release_terms='none')
NOT_A_COMPONENT = 'a given column cannot take the name of a target component; the components of the target come from release selectors'
GIVEN = dict(evidence_status='not_in_release', uncertainty=NOT_STATED, release_assumptions='none', release_terms='none')


def check_spec(spec):
    keys = {'bundle', 'problem', 'stock', 'brood_years', 'metric', 'direction', 'split', 'exclude_flags', 'target', 'variable'}
    require(isinstance(spec, dict) and spec.keys() <= keys and keys - {'split', 'exclude_flags'} <= spec.keys(),
            f'spec: expected the keys {sorted(keys)} (split and exclude_flags are optional)')
    for key in ('bundle', 'problem', 'stock', 'metric'):
        require(isinstance(spec[key], str) and spec[key].strip() and '\n' not in spec[key], f'spec: {key} must be one non-empty line')
    require(re.fullmatch('[a-z][a-z0-9-]*', spec['bundle']), 'spec: bundle must be a lower-case identifier')
    require(spec['direction'] in ('minimize', 'maximize'), 'spec: direction must be minimize or maximize')
    years = spec['brood_years']
    require(isinstance(years, list) and len(years) == 2 and all(type(y) is int for y in years) and years[0] <= years[1],
            'spec: brood_years must be [FIRST, LAST]')
    fractions(spec.get('split', SPLIT))
    flags = spec.get('exclude_flags', ['x'])
    require(isinstance(flags, list) and flags and len(set(map(str, flags))) == len(flags) and
            all(isinstance(f, str) and re.fullmatch(r'\w+', f) for f in flags),
            'spec: exclude_flags is a list of publisher flag keys: the text before "=" in a release source flag')
    require(isinstance(spec['target'], dict) and isinstance(spec['variable'], list) and spec['variable'],
            'spec: expected one [target] and at least one [[variable]]')
    names = []
    for col in (spec['target'], *spec['variable']):
        given = {'name', 'given', 'unit', 'source', 'assumption'}
        require(isinstance(col, dict) and (col.keys() - {'description'} == given if 'given' in col else
                                           {'name', 'table'} <= col.keys() <= {'name', 'table', 'where', 'sum', 'per', 'description', 'assumption'}),
                'spec: a column has name, table, where or sum (with optional per), and optional description and assumption; '
                'or name, given, unit, source and assumption, and optional description')
        name = col['name']
        require(isinstance(name, str) and re.fullmatch('[a-z][a-z0-9_]*', name) and name not in ('id', 'by', *names),
                f'spec: invalid, reserved or repeated column name: {name}')
        names.append(name)
        if 'given' in col:
            stated = col['given']
            require(col is not spec['target'] and isinstance(stated, dict) and stated and
                    all(isinstance(k, str) and k.isdecimal() and str(int(k)) == k and years[0] <= int(k) <= years[1] and
                        type(v) in (int, float) and math.isfinite(v) for k, v in stated.items()),
                    f'spec: {name}: given maps brood years of the spec to finite numbers, and the target is never given')
            components = comparable(v for group in groups(spec['target']) for selector in group for v in selector.values())
            require(not comparable([name]) & components, f'spec: {name}: {NOT_A_COMPONENT}')
        else:
            require(col['table'] in SOURCES, f'spec: {name}: table must be one of {SOURCES}')
            require(('where' in col) != ('sum' in col) and ('sum' in col or 'per' not in col), f'spec: {name}: give where, or sum with optional per')
        for selector in (s for group in groups(col) for s in group):
            require(isinstance(selector, dict) and selector and not {'population', 'brood_year'} & selector.keys() and
                    all(type(v) in (str, int) for v in selector.values()),
                    f'spec: {name}: a selector maps release columns to text or whole numbers (stock and brood years come from the spec)')
        for key in ('description', 'assumption', 'unit', 'source'):
            require(isinstance(col.get(key, 'x'), str) and col.get(key, 'x').strip() and '\n' not in col.get(key, 'x'),
                    f'spec: {name}: {key} must be one non-empty line')
        require(col.get('assumption', 'x').strip().lower() not in PLACEHOLDERS,
                f'spec: {name}: the assumption is a placeholder; state the assumption, or leave it out when the release covers every value')
    return spec


def comparable(names):
    """Names as a reader could match them to a column name: lower case, each run of other characters as one underscore, none at the ends."""
    return {re.sub('[^a-z0-9]+', '_', str(name).lower()).strip('_') for name in names if name is not None}


def groups(col):
    """The selector lists of a column: the values to add, then those of the divisor when there is one."""
    if 'given' in col:
        return []
    found = [[col['where']]] if 'where' in col else [col['sum'], *([col['per']] if 'per' in col else [])]
    require(all(isinstance(g, list) and g for g in found), f"spec: {col['name']}: sum and per are non-empty lists of selectors")
    return found


def header(spec):
    """The contract fields that follow from the specification alone."""
    return dict(format=FORMAT, use=USE, bundle=spec['bundle'], problem=spec['problem'], stock=spec['stock'], table=TABLE,
                id='id', by='by', target=spec['target']['name'], variables=[c['name'] for c in spec['variable']],
                metric=spec['metric'], direction=spec['direction'])


def units(spec):
    """One unit per brood year of the stock: the years, and the identifier of each."""
    years = list(range(spec['brood_years'][0], spec['brood_years'][1] + 1))
    return years, [f"{spec['stock']}/{y}" for y in years]


def fractions(split):
    require(isinstance(split, (list, tuple)) and len(split) == 3 and all(type(x) in (int, float) for x in split),
            'split: expected three fractions')
    parts = [Fraction(str(x)) for x in split]
    require(all(p > 0 for p in parts) and sum(parts) == 1, 'split: expected three positive fractions that sum to 1')
    return parts


def year_split(spec, years, with_target, flags):
    """A brood with a listed publisher flag on any release row used is excluded, with the flag text as the reason.
    Of the other broods that have a target, the earliest train the search, the next validate it, and the latest are the sealed test."""
    listed = spec.get('exclude_flags', [])
    absent = sorted(set(listed) - {flag.partition('=')[0] for flag in flags})
    require(not absent, f'exclude_flags: no release row used carries {absent}')
    reasons = {y: [flag for flag in sorted(flags) if flag.partition('=')[0] in listed and y in flags[flag]] for y in years}
    kept = [y for y in years if y in with_target and not reasons[y]]
    split = spec.get('split', SPLIT)
    train, validation, _ = fractions(split)
    i, j = int(len(kept) * train), int(len(kept) * (train + validation))
    parts = dict(zip(PARTS, (kept[:i], kept[i:j], kept[j:]), strict=True))
    require(all(parts.values()), f'empty split part: {len(kept)} brood years with a target and no exclusion cannot fill {list(split)}')
    return dict(method='brood-year order', fractions=list(split), **parts,
                excluded=[dict(by=y, reasons=reasons[y]) for y in years if reasons[y]],
                no_target=[y for y in years if y not in with_target and not reasons[y]])


def release_rows(release, manifest, table, stock, first, last):
    path = release / f'{table}.parquet'
    require(path.is_file() and sha(path) == manifest.get('outputs', {}).get(path.name), f'release {table} pin mismatch')
    with duckdb.connect(config={'threads': 1}) as db:
        names = [d[0] for d in db.execute('FROM read_parquet(?) LIMIT 0', [str(path)]).description]
        require(NEEDED <= set(names), f'release {table} lacks columns: {sorted(NEEDED - set(names))}')
        rows = db.execute('FROM read_parquet(?) WHERE population = ? AND brood_year > ? AND brood_year < ? ORDER BY row_id',
                          [str(path), stock, first - 1, last + 1]).fetchall()
    require(rows, f'release {table} has no rows for stock {stock!r} in brood years {first}-{last}')
    rows = [dict(zip(names, r, strict=True)) for r in rows]
    for r in rows:  # a fractional year would join to no brood, and its value would be lost
        require(r['brood_year'] == int(r['brood_year']), f"release {table} has a brood year that is not a whole number: {r['brood_year']}")
        r['brood_year'] = int(r['brood_year'])
    return names, rows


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


def given_description(col):
    """The description of a given column. The package descriptor repeats it, so it names the evidence status as well."""
    return ' '.join(filter(None, [col.get('description', '').strip(), 'Given in the export specification for the brood years '
                                  f"{', '.join(sorted(col['given'], key=int))}; missing in every other year. "
                                  f"Not a release value: evidence status {GIVEN['evidence_status']}."]))


def given_column(col, years):
    """A column that the specification states, for example a scenario count. No release row is behind it, so it has no release evidence."""
    name = col['name']
    entry = dict(
        column_name=name, column_label=name.replace('_', ' '), column_role='measurement', value_type='number', required=False,
        column_description=given_description(col), unit_label=col['unit'].strip(), property_iri='', constraint_iri='',
        source=col['source'].strip(), assumption=col['assumption'], **GIVEN)
    return entry, [col['given'].get(str(y)) for y in years], [], {}


def build_column(col, tables, years, manifest):
    if 'given' in col:
        return given_column(col, years)
    name, (names, rows) = col['name'], tables[col['table']]
    picked = [[select(names, rows, w, name) for w in group] for group in groups(col)]
    chosen = [r for group in picked for found in group for r in found.values()]
    used = {r['row_id']: r for r in chosen}
    require(len(used) == len(chosen), f'{name}: selectors overlap: a release row would count more than once')
    values = []
    for year in years:
        totals = []
        for group in picked:
            cells = [found.get(year) for found in group]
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
        found = {text(r.get('unit')) for selected in group for r in selected.values()}
        require('' not in found, f'{name}: a selected release row has no unit')
        require(len(found) == 1, f'{name}: selected release rows mix units: {sorted(found)}')
        units.append(found.pop())
    # An operand's statement is not the uncertainty of a derived quantity, and a statement on some years does not cover the rest.
    stated = sorted({r.get('uncertainty') for r in used} - set(NO_UNCERTAINTY)) if 'where' in col else []
    covered = stated and not any(r.get('uncertainty') in NO_UNCERTAINTY for r in used)
    require(covered or 'assumption' in col, f'{name}: the release states no uncertainty for every value; give the assumption used in its place')
    derivation = f"Release {col['table']} value where {json.dumps(col.get('where'), sort_keys=True)}."
    terms = {}
    if 'where' in col:
        terms = release_terms(used, manifest, name)
    else:
        derivation = (f"Derived: sum of release {col['table']} values where {json.dumps(col['sum'], sort_keys=True)}" +
                      (f", divided by the sum where {json.dumps(col['per'], sort_keys=True)}, rounded to 12 decimal places"
                       if 'per' in col else '') + '. Missing when any operand is missing. The release has no term for a derived quantity.')
    flags = defaultdict(set)
    for r in used:
        for flag in flag_tokens(r.get('source_flags') or 'none'):
            if flag != 'none':
                flags[flag].add(r['brood_year'])
    entry = dict(
        column_name=name, column_label=name.replace('_', ' '), column_role='measurement', value_type='number', required=False,
        column_description=' '.join(filter(None, [col.get('description', '').strip(), derivation])), unit_label=' per '.join(units),
        property_iri=terms.get('property_class', ''), constraint_iri=terms.get('constraint_value', ''),
        source='; '.join(sorted({r['source'] for r in used})),
        evidence_status=';'.join(f'{k}={n}' for k, n in sorted(Counter(r['evidence_status'] for r in used).items())),
        uncertainty='; '.join([*stated, *([] if covered else [NOT_STATED])]), assumption=col.get('assumption', 'none'),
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
    years, ids = units(spec)
    columns = [spec['target'], *spec['variable']]
    used_tables = sorted({c['table'] for c in columns if 'table' in c})
    tables = {t: release_rows(release, manifest, t, spec['stock'], years[0], years[-1]) for t in used_tables}
    frame = pd.DataFrame({'id': ids, 'by': pd.array(years, dtype='Int64')})
    meta = dict(dataset_id=spec['bundle'], table_id=TABLE)
    dictionary = [
        dict(**meta, column_name='id', column_label='unit identifier', column_role='identifier', value_type='string', required=True,
             column_description='Stock and brood year, as given in the export specification.', unit_label='none (identifier)', **KEY),
        dict(**meta, column_name='by', column_label='brood year', column_role='temporal', value_type='integer', required=True,
             column_description='Brood year: the year in which the parents spawned.', unit_label='year', **KEY)]
    rows, flags = {}, defaultdict(set)
    for col in columns:
        entry, values, used, flagged = build_column(col, tables, years, manifest)
        if col is spec['target']:  # the first column: what the release calls the rows that its operands select
            components = comparable(r.get(key) for r in used for key in ('source_column', 'variable'))
        require('given' not in col or not comparable([col['name']]) & components, f"{col['name']}: {NOT_A_COMPONENT}")
        frame[col['name']] = pd.Series(values, dtype='float64')  # None becomes NaN: an empty CSV field
        dictionary.append(dict(**meta, **entry))
        rows.update((r['row_id'], r) for r in used)
        for flag, affected in flagged.items():
            flags[flag] |= affected
    target = frame[spec['target']['name']]
    with_target = {y for y, missing in zip(years, target.isna(), strict=True) if not missing}
    source_flags = {flag: sorted(affected) for flag, affected in sorted(flags.items())}
    holds = set().union(*(parse_holds(r['holds']) for r in rows.values()))
    statements = manifest.get('assumptions', {})
    applied = tokens(r['assumptions'] for r in rows.values())
    applied = [] if applied == 'none' else applied.split(';')
    require(set(applied) <= statements.keys(), 'release rows cite an assumption the manifest does not state')
    dataset = pd.DataFrame([dict(dataset_id=spec['bundle'], title=f"Model-input bundle {spec['bundle']}", description=USE)])
    table = pd.DataFrame([dict(**meta, file_name=FILES[0], table_label='Model input units', primary_key='id',
                               description='One row per brood year of the stock named in the model contract. Missing is not zero.',
                               observation_unit='One brood (population × brood year)')])
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)  # the SDK reminds that term fields are blank; they are, explicitly
        write_salmon_datapackage({TABLE: frame}, dataset, table, pd.DataFrame(dictionary), None, path=str(folder))
    contract = dict(
        **header(spec), split=year_split(spec, years, with_target, source_flags),
        holds=';'.join(sorted(holds - {'none'})) or 'none', rights=sorted({r['rights'] for r in rows.values()}),
        contested_by=tokens(r['contested_by'] for r in rows.values()),
        assumptions={k: statements[k] for k in applied}, source_flags=source_flags,
        release=dict(manifest_sha256=sha(release / 'manifest.json'), profile=manifest.get('profile'),
                     tables={f'{t}.parquet': manifest['outputs'][f'{t}.parquet'] for t in used_tables}),
        code_commit=commit, spec=spec,
        files={name: sha(folder / name) for name in FILES})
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


def stated(cell):
    """The number that a data cell states, or None for an empty cell. Text that is not a number stays text: it is never a missing value."""
    try:
        return float(cell) if cell else None
    except ValueError:
        return cell


def check_dictionary(dictionary, assumptions, given):
    """Every column has its evidence fields, and its assumption is the one that the specification records."""
    entries = {text(r['column_name']): {k: text(v) for k, v in r.items()}
               for r in dictionary.to_dict('records') if text(r['table_id']) == TABLE}
    require(list(entries) == ['id', 'by', *assumptions], 'the dictionary does not describe exactly the data columns')
    cited = set()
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
        if name not in assumptions:
            require(all(row[k] == v for k, v in KEY.items()), f'{name}: a key column has no evidence of its own')
            continue
        require(row['assumption'] == assumptions[name], f'{name}: the assumption differs from the recorded specification')
        require(row.get('value_type') == 'number', f'{name}: the dictionary must declare a number')
        if name in given:
            expected = dict(GIVEN, unit_label=given[name]['unit'].strip(), source=given[name]['source'].strip(),
                            column_description=given_description(given[name]))
            require(all(row[k] == v for k, v in expected.items()),
                    f'{name}: a given column carries the unit, source and description of the recorded specification and no release evidence')
            continue
        cited |= set(row['release_assumptions'].split(';')) - {'none'}
        counts = [part.partition('=') for part in row['evidence_status'].split(';')]
        require(all(k in STATUS and n.isdecimal() and int(n) > 0 for k, _, n in counts) and
                len({k for k, _, _ in counts}) == len(counts), f'{name}: invalid evidence status')
        require(not row['uncertainty'].endswith(NOT_STATED) or row['assumption'] != 'none',
                f'{name}: neither an uncertainty for every value nor the assumption used in its place')
    return cited


def check(bundle, release=None):
    """Validate a bundle on its own; with the release, also confirm its hash and re-derive every byte."""
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)  # expected reminders: blank term fields and contact placeholders
        package = validate_salmon_datapackage(bundle)['package']
    require((bundle / CONTRACT).is_file(), 'no model contract')
    contract = read_json(bundle / CONTRACT)
    require(isinstance(contract, dict), 'contract: expected an object')
    spec = check_spec(contract.get('spec'))
    expected = header(spec)
    for key, value in expected.items():
        require(contract.get(key) == value, f'contract: {key} differs from the recorded specification')
    require(contract.keys() == expected.keys() | RECORDED,
            f'contract: missing or unknown keys: {sorted(contract.keys() ^ (expected.keys() | RECORDED))}')
    # Both declarations of the table, in the SDP metadata and in the descriptor, name the file whose bytes are pinned.
    declared = [r.get('path') for r in read_json(bundle / 'datapackage.json')['resources'] if r.get('name') == TABLE]
    require(list(package['resources']) == [TABLE] and [text(f) for f in package['tables']['file_name']] == declared == [FILES[0]],
            f'the package must declare only the pinned data table {FILES[0]}')
    frame = package['resources'][TABLE]
    columns = [spec['target'], *spec['variable']]
    assumptions = {c['name']: c.get('assumption', 'none') for c in columns}
    require(list(frame.columns) == ['id', 'by', *assumptions], 'the data columns differ from the recorded specification')
    years, ids = units(spec)
    require(frame['id'].tolist() == ids and pd.to_numeric(frame['by'], errors='coerce').tolist() == years,
            'id and by are not the stock and brood years of the recorded specification')
    target = frame[expected['target']]
    copies = [name for name in expected['variables'] if frame[name].equals(target)]
    require(not copies, f'{copies}: a variable repeats the target in every brood year')
    given = {c['name']: c for c in columns if 'given' in c}
    with (bundle / FILES[0]).open(encoding='utf-8', newline='') as fp:
        cells = list(csv.DictReader(fp))
    for name, col in given.items():
        require([stated(row.get(name)) for row in cells] == [col['given'].get(str(y)) for y in years],
                f'{name}: the values differ from those that the recorded specification gives')
    cited = check_dictionary(package['dictionary'], assumptions, given)
    # The descriptor repeats each column's type and description. It must be the one that the metadata tables give.
    with tempfile.TemporaryDirectory() as tmp, warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        write_salmon_datapackage(package['resources'], package['dataset'], package['tables'], package['dictionary'], None,
                                 path=str(Path(tmp) / 'again'))
        require((Path(tmp) / 'again/datapackage.json').read_bytes() == (bundle / 'datapackage.json').read_bytes(),
                'the package descriptor differs from the one that the metadata tables give')
    flags = contract['source_flags']
    require(isinstance(flags, dict) and all(isinstance(v, list) and v and all(type(y) is int for y in v) and v == sorted(set(v) & set(years))
                                            for v in flags.values()), 'contract: source_flags must map each flag to its brood years')
    require(contract['split'] == year_split(spec, years, {y for y, missing in zip(years, target.isna(), strict=True) if not missing}, flags),
            'split: differs from the one that the table, the recorded specification and the recorded flags give')
    require(isinstance(contract['holds'], str) and ';'.join(sorted(parse_holds(contract['holds']))) == contract['holds'], 'contract: noncanonical holds')
    require(isinstance(contract['rights'], list) and contract['rights'] and isinstance(contract['contested_by'], str) and
            all(isinstance(v, str) and v.strip() for v in (*contract['rights'], contract['contested_by'])),
            'contract: expected rights and contested_by')
    statements = contract['assumptions']
    require(isinstance(statements, dict) and statements.keys() == cited and all(isinstance(v, str) and v.strip() for v in statements.values()),
            'contract: assumptions must state every release assumption that the dictionary cites')
    pins = contract['release']
    require(isinstance(pins, dict) and pins.keys() == {'manifest_sha256', 'profile', 'tables'} and isinstance(pins['tables'], dict) and
            pins['tables'].keys() == {f"{c['table']}.parquet" for c in columns if 'table' in c} and
            all(isinstance(d, str) and re.fullmatch('[0-9a-f]{64}', d) for d in (pins['manifest_sha256'], *pins['tables'].values())) and
            re.fullmatch('[0-9a-f]{40}', str(contract['code_commit'])), 'contract: expected a release SHA-256, its table pins and a code commit')
    require(contract['files'] == {name: sha(bundle / name) for name in FILES}, 'data or dictionary changed after export')
    if release is not None:
        require(sha(release / 'manifest.json') == pins['manifest_sha256'], 'release hash differs from the bundle record')
        with tempfile.TemporaryDirectory() as tmp:
            build(release, spec, Path(tmp) / 'bundle', contract['code_commit'])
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
                          split={p: len(contract['split'][p]) for p in (*PARTS, 'excluded', 'no_target')},
                          release_manifest_sha256=contract['release']['manifest_sha256'], code_commit=contract['code_commit']),
                     sort_keys=True))


if __name__ == '__main__':
    main()
