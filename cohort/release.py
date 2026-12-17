"""Build and verify a rights-bearing local cohort release candidate from a supplied intake."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import duckdb

from cohort.calendar import Age
from cohort.mapping_terms import assumption_evidence
from cohort.d1_join import FULL_AGES, _compare_admitted, key as path_key, records
from cohort import recipe_evidence as policy
from cohort import exposure_usgs
from cohort.exposure_fetch import canonical, check as require
from cohort.release_package import USE, verify_package, write_package
from cohort.release_rules import (COMMON, D1_KEY, DETAIL, KEYS, PROXY, PSC, PSE, STATUS, Evidence, References, SourceFlags,
                                  authority, by_key, flag_description, flag_tokens, holds_for, holds_map, parse_holds, refetch_versions, row_id)
from cohort.slice import FIELDS, number

D1 = ('chilko-d1', 'round6-d1/build')
D2 = 'round8-release/d2/d2.parquet'
RULES = 'round8-release'
REG = 'open-questions/index.json'
READS = 'round6-d1/read-fable'
FETCH = 'round7-exposure/refetch'
PINK_JOIN = 'round7-exposure/pink_join.csv'
PSC_FETCH = f'{RULES}/psc-refetch'
USGS_FETCH = f'{RULES}/raw-usgs/refetch.json'
PSE_DIR = 'pse/dataset1'
TABLES = tuple(KEYS)
RENAMES = {'stock': 'population', 'status': 'source_status', 'version': 'source_version'}
D1_TYPES = {'brood_year': 'INTEGER', 'event_year': 'INTEGER', 'source_record': 'INTEGER',
            'detailed_recruit_record': 'INTEGER', 'value': 'DECIMAL(38,12)'}


def sha(path):
    with path.open('rb') as fp:
        return hashlib.file_digest(fp, 'sha256').hexdigest()


def tree(path):
    return {f.relative_to(path).as_posix(): sha(f) for f in sorted(path.rglob('*')) if f.is_file()}


def read_json(path):
    return json.loads(path.read_bytes())


@dataclass(frozen=True)
class Inputs:
    d1: tuple = D1
    rules: str = RULES
    psc_fetch: str = PSC_FETCH
    pse_fetch: str | None = None

    def __post_init__(self):
        for path in (*self.d1, self.rules, self.psc_fetch, self.pse_fetch):
            if path is not None:
                require(path and not Path(path).is_absolute() and '..' not in Path(path).parts, 'expected intake-relative input')


def inventory(root, d2, cfg=Inputs()):
    d2_manifest = str(Path(d2).with_name('manifest.json'))
    files = [REG, PINK_JOIN, f'{cfg.rules}/contested_scope.csv', f'{cfg.rules}/holds_by_rights.csv', d2,
             d2_manifest, f'{cfg.rules}/reference_independence.csv',
             f'{cfg.d1[1]}/cells.csv', f'{cfg.d1[0]}/reference_checks.csv', f'{cfg.rules}/assumptions.csv',
             f'{PSE_DIR}/{PSE}', f'{PSE_DIR}/record.json', f'{cfg.psc_fetch}/refetch.json', f'{cfg.psc_fetch}/{PSC}', f'{cfg.psc_fetch}/{DETAIL}']
    if cfg.pse_fetch:
        files.extend([f'{cfg.pse_fetch}/{PSE}', f'{cfg.pse_fetch}/refetch.json'])
    if (root / USGS_FETCH).exists():
        files.append(USGS_FETCH)
        files.append(f'{RULES}/raw-usgs/manifest.json')
        for r in read_json(root / USGS_FETCH)['files']:
            require(Path(r['file']).name == r['file'], 'invalid USGS filename')
            files.append(f"{RULES}/raw-usgs/{r['file']}")
    held = f'{cfg.rules}/held_values.csv'
    if (root / held).exists():
        files.append(held)
    for name in cfg.d1:
        files.extend(f'{name}/{f}' for f in ('observations.csv', 'manifest.json'))
        require(sha(root / name / 'observations.csv') == read_json(root / name / 'manifest.json')['outputs']['observations.csv'],
                f'D1 output changed: {name}/observations.csv')
        if _recipe_input(root / name):
            files.extend(f'{name}/{f}' for f in ('evidence.jsonl', 'recipe.toml'))
    for name in (READS, FETCH):
        files.extend(f'{name}/{f}' for f in tree(root / name))
    pins = {k: sha(root / k) for k in files}
    require(read_json(root / d2_manifest)['outputs'].get(Path(d2).name) == pins[d2], 'D2 output pin mismatch')
    detailed = flags_source(root, pins, cfg)
    pins[detailed] = sha(root / detailed)
    for name in cfg.d1:
        outputs = read_json(root / name / 'manifest.json')['outputs']
        for member in ('observations.csv', 'reference_checks.csv' if name == cfg.d1[0] else 'cells.csv'):
            require(pins[f'{name}/{member}'] == outputs[member], f'D1 output changed: {name}/{member}')
    return pins


def flags_source(root, pins, cfg=Inputs()):
    # If the publisher updated the detailed file on re-fetch, flags still come from the D1 edition.
    inputs = read_json(root / cfg.d1[0] / 'manifest.json')['inputs']
    (original, expected), = [(k, v) for k, v in inputs.items() if Path(k).name == DETAIL]
    fresh = f'{cfg.psc_fetch}/{DETAIL}'
    if pins[fresh] == expected:
        return fresh
    relative = Path(original).relative_to('data/intake')
    require('..' not in relative.parts and sha(root / relative) == expected, 'missing original detailed PSC pin')
    return relative.as_posix()


def _recipe_input(folder):
    return ((folder / 'recipe.toml').exists() or (folder / 'evidence.jsonl').exists() or
            sha(folder / 'observations.csv') not in policy.LEGACY_D1)


def d1_rows(root, cfg=Inputs(), denied=None):
    if denied is None:
        denied = policy.Abstentions()
    for folder in cfg.d1:
        path = root / folder
        if _recipe_input(path):
            pairs = policy.Export(path).pairs
            rows = (r for r, proof in pairs if not denied.blocked(r['stock'], proof, 'age', 'event year', 'smolt scope'))
        else:
            rows = records(path / 'observations.csv')
        for row in rows:
            yield typed_d1(row)


def typed_d1(row, *, comparable=True):
    require(list(row) == FIELDS, 'unexpected D1 header')
    result = {}
    for col, token in row.items():
        if col == 'value':
            v = number(token)
        elif D1_TYPES.get(col) == 'INTEGER':
            v = int(token) if token else None
        else:
            v = token or None
        result[RENAMES.get(col, col)] = v
    result['age_european'] = Age.parse(result['age']).european if comparable and result['age_basis'] in FULL_AGES else None
    return result


def pse_rows(root, meta, folder=PSE_DIR):
    for line, r in enumerate(records(root / folder / PSE), 2):
        if r['cuid'] not in {'720', '721'} or not 2015 <= int(r['year']) <= 2019:
            continue
        for field, estimand in [('estimated_count', 'estimated spawner abundance'), ('observed_count', 'observed spawner count')]:
            val = None if r[field] == '-989898' else number(r[field])
            yield dict(population=f"PSE:CU {r['cuid']} {r['cu_name_pse']}", stage='parent spawner',
                       brood_year=int(r['year']), event_year=int(r['year']), event_year_basis='spawning', unit='fish',
                       estimand=estimand, source_column=field, source_record=line, method_detail=r['source_id'],
                       value=val, source_status=None, source_version=meta['updatedon'],
                       source=PSE, age=None, age_basis=None, age_european=None, detailed_recruit_record=None, uncertainty='not supplied')


def evidence_inputs(root, pins, cfg=Inputs()):
    original = read_json(root / cfg.d1[0] / 'manifest.json')['inputs']
    original = {Path(k).name: v for k, v in original.items()}
    fetch = by_key(read_json(root / cfg.psc_fetch / 'refetch.json')['files'], 'file')
    psc_matches = {}
    for file in (PSC, DETAIL):
        r = fetch[file]
        digest = pins[f'{cfg.psc_fetch}/{file}']
        require(r['sha256'] == digest and r['pinned_sha256'] == original[file] and
                r['match'] is (digest == original[file]), f'inconsistent PSC receipt: {file}')
        psc_matches[file] = r['match']
    pse = read_json(root / PSE_DIR / 'record.json')
    require(pse['file'] == PSE and pins[f'{PSE_DIR}/{PSE}'] == original[PSE] == pse['sha256'], 'PSE pin mismatch')
    proxy = read_json(root / USGS_FETCH) if USGS_FETCH in pins else None
    if proxy:
        require(proxy['site'] == 'USGS-15300300', 'unexpected proxy site')
        capture = read_json(root / RULES / 'raw-usgs/manifest.json')
        require(capture.keys() == by_key(proxy['files'], 'file').keys(), 'incomplete USGS receipt inventory')
        for r in by_key(proxy['files'], 'file').values():
            raw = f"{RULES}/raw-usgs/{r['file']}"
            record = capture[r['file']]
            require(pins[raw] == r['sha256_original'] == record['sha256'] and
                    canonical((root / raw).read_bytes(), ['timeStamp']) == r['sha256_canonical'] == record['canonical_sha256'],
                    'USGS original pin mismatch')
            r['retrieved'] = record['retrieved']
    witness = None
    if cfg.pse_fetch:
        witness = read_json(root / cfg.pse_fetch / 'refetch.json')
        require(witness['pinned_sha256'] == original[PSE] and witness['sha256'] == pins[f'{cfg.pse_fetch}/{PSE}']
                and witness['match'] is (witness['sha256'] == original[PSE]) and witness['retrieved_at']
                and pse['doi'] in witness['publisher_citation'], 'inconsistent PSE receipt')
        witness['values'] = {}
        for row in pse_rows(root, pse, cfg.pse_fetch):
            key = row['population'], row['brood_year'], row['source_column']
            require(key not in witness['values'], f'duplicate PSE witness key: {key}')
            witness['values'][key] = row['value']
    references = References(records(root / cfg.d1[0] / 'reference_checks.csv'), records(root / cfg.rules / 'reference_independence.csv'))
    return Evidence(records(root / cfg.d1[1] / 'cells.csv'), records(root / READS / 'cells.csv'),
                    records(root / PINK_JOIN), references, refetch_versions(root / FETCH),
                    psc_matches, records(root / cfg.psc_fetch / PSC), pse, proxy, witness)


def apply_scopes(db, table, scopes, matches, field):
    """Run local predicates in an external-access-disabled connection. No statements or subqueries."""
    for r in scopes:
        if r['table'] != table:
            continue
        pred = r['predicate']
        # Permit boolean comparisons, IN lists, LIKE and parentheses over columns of this table.
        literal_free = re.sub(r"'(?:[^']|'')*'", "''", pred)
        cols = {col[0].lower() for col in db.execute(f'DESCRIBE {table}').fetchall()}
        words = {w.lower() for w in re.findall(r'[A-Za-z_]\w*', literal_free)}
        require(not re.search(r"[^\w\s'=(),.<>!-]|--", literal_free) and
                words <= cols | {'and', 'or', 'not', 'is', 'null', 'in', 'like', 'between', 'true', 'false'}, 'not a row predicate')
        query = f'SELECT row_id FROM {table} WHERE ({pred})'
        require(len(db.extract_statements(query)) == 1, 'not a single predicate')
        for (rid,) in db.execute(query).fetchall():
            matches[rid].add(r[field])


def materialize(db, table, schema, rows, evidence, mappings, held, scopes, assumptions, ids, flags=None):
    extra = (*COMMON, 'source_flags') if flags is not None else COMMON
    columns = [c for c, _ in schema] + list(extra)
    require(len(columns) == len(set(columns)), 'duplicate release column')
    ddl = ', '.join(f'"{c}" {t}' for c, t in schema) + ', ' + ', '.join(k + ' VARCHAR NOT NULL' for k in extra)
    db.execute(f'CREATE TABLE {table} ({ddl})')
    batch, disputes = [], defaultdict(set)
    for row in rows:
        rid = row_id(row, table)
        require(rid not in ids, f'row ID collision: {rid}')
        ids.add(rid)
        owner, rights = authority(row['source'])
        status, basis, citation, contested = (evidence.observation(row) if table == 'observations' else evidence.exposure(row))
        disputes[rid].update(contested)
        batch.append(tuple(row[c] for c, _ in schema) + (rid, status, basis, owner, citation, 'none', rights,
                                                         holds_for(rights, mappings, rid in held), 'none') +
                     ((flags.for_row(row),) if flags is not None else ()))
    db.executemany(f'INSERT INTO {table} VALUES ({",".join("?" * len(columns))})', batch)
    for policy, field, column, matches in [(scopes, 'question_id', 'contested_by', disputes),
                                           (assumptions, 'id', 'assumptions', defaultdict(set))]:
        apply_scopes(db, table, policy, matches, field)
        changes = [(';'.join(sorted(tokens)), rid) for rid, tokens in matches.items() if tokens]
        if changes:
            db.executemany(f'UPDATE {table} SET {column}=? WHERE row_id=?', changes)


def rows_of(db, table):
    result = db.execute(f'SELECT * FROM {table} ORDER BY row_id')
    return [d[0] for d in result.description], [str(d[1]) for d in result.description], result.fetchall()


def counts(db, registered, rights, assumptions):
    report = {}
    all_ids = set()
    for table in TABLES:
        names, _, rows = rows_of(db, table)
        extra = (*COMMON, 'source_flags') if table == 'observations' else COMMON
        require(tuple(names[-len(extra):]) == extra, 'missing/misordered common columns')
        for values in rows:
            r = dict(zip(names, values, strict=True))
            require(all(isinstance(r[c], str) and r[c].strip() for c in extra), 'null/empty common column')
            if table == 'observations':
                flags = flag_tokens(r['source_flags'])
                require(flags == ['none'] or (flags == sorted(set(flags)) and 'none' not in flags), 'invalid source flags')
                for flag in flags:
                    flag_description(flag)
            require(r['evidence_status'] in STATUS and r['rights'] in rights, 'unknown status or rights')
            require(';'.join(sorted(parse_holds(r['holds']))) == r['holds'], 'noncanonical holds')
            a = r['assumptions'].split(';')
            require(a == ['none'] or (a == sorted(set(a)) and set(a) <= assumptions.keys()), 'unknown/noncanonical assumption')
            if r.get('status') == 'proxy' or (r['source'] == PROXY and r.get('status') != 'not_applicable'):
                require('A1-kvichak-iliamna-proxy' in a, 'unlabelled proxy row')
            require(r['row_id'] == row_id(r, table) and r['row_id'] not in all_ids, 'bad/duplicate row ID')
            all_ids.add(r['row_id'])
        groups = {c: dict(db.execute(f'SELECT {c}, count(*) FROM {table} GROUP BY {c}').fetchall())
                  for c in ('evidence_status', 'rights', 'holds', 'contested_by')}
        per_id = dict(db.execute(f"SELECT token, count(*) FROM {table}, unnest(string_split(contested_by,';')) t(token) "
                                 "WHERE token <> 'none' GROUP BY token").fetchall())
        require(all(k in registered or k.startswith('check:') for k in per_id), 'unknown contested ID')
        applied = dict(db.execute(f"SELECT token, count(*) FROM {table}, unnest(string_split(assumptions,';')) t(token) GROUP BY token").fetchall())
        report[table] = dict(rows=len(rows), **groups, per_assumption={k: applied.get(k, 0) for k in assumptions},
                             per_question={k: per_id.get(k, 0) for k in registered},
                             per_check={k: v for k, v in per_id.items() if k.startswith('check:')})
    return report


def join_report(tables, scope=None):
    def dictionaries(table):
        names, _, rows = tables[table]
        return (dict(zip(names, r, strict=True)) for r in rows)
    d1 = list(dictionaries('observations'))
    d2 = list(dictionaries('exposures'))
    if scope:
        lo, hi = scope
        require(all(lo <= r['brood_year'] <= hi for r in d2), 'D2 outside declared join scope')
        outside = {path_key(r) for r in d1 if r['age_basis'] in FULL_AGES and not lo <= r['brood_year'] <= hi}
        d1 = [r for r in d1 if lo <= r['brood_year'] <= hi]
    report = _compare_admitted(d2, d1)
    if scope:
        report.update(brood_year_scope=list(scope), d1_paths_outside_scope=len(outside))
    require(report['ok'], f'D1 join mismatch: {report}')
    return report


def single_build(root, d2, out, cfg=Inputs(), rc2=False):
    pins = inventory(root, d2, cfg)
    register = read_json(root / REG)
    rights = register['rights']
    questions = sorted(by_key(register['questions'], 'id'))
    mappings = holds_map(records(root / cfg.rules / 'holds_by_rights.csv'), rights)
    scopes = list(records(root / cfg.rules / 'contested_scope.csv'))
    for r in scopes:
        require(r['table'] in TABLES and r['question_id'] in questions, 'unknown table or question ID')
    held_path = root / cfg.rules / 'held_values.csv'
    held = set(by_key(records(held_path), 'row_id')) if held_path.exists() else set()
    assumptions = by_key(records(root / cfg.rules / 'assumptions.csv'), 'id')
    statements = {k: v['statement'] for k, v in assumptions.items()}
    ruled = assumption_evidence(assumptions.values())
    require(statements.get('A1-kvichak-iliamna-proxy') == exposure_usgs.ASSUMPTION, 'A1 differs from USGS assumption')
    require(all(k != 'none' and ';' not in k and v['statement'].strip() and v['table'] in TABLES for k, v in assumptions.items()), 'bad assumption')
    evidence = evidence_inputs(root, pins, cfg)
    flags = SourceFlags(records(root / flags_source(root, pins, cfg)))
    pse = list(pse_rows(root, evidence.pse_metadata))
    d1_schema = [(RENAMES.get(c, c), D1_TYPES.get(c, 'VARCHAR')) for c in FIELDS] + [('age_european', 'VARCHAR')]
    ids = set()
    denied = policy.Abstentions()
    # Only the policy evaluator sees the SQL text, never on a connection with filesystem access.
    with duckdb.connect(config={'enable_external_access': False, 'threads': 1}) as db, duckdb.connect(config={'threads': 1}) as io:
        materialize(db, 'observations', d1_schema, [*d1_rows(root, cfg, denied), *pse], evidence, mappings, held, scopes, assumptions.values(), ids, flags)
        rel = io.read_parquet(str(root / d2))
        schema = list(zip(rel.columns, map(str, rel.types), strict=True))
        require(all(re.fullmatch('[a-z_]+', c) for c, _ in schema), 'invalid D2 column')
        materialize(db, 'exposures', schema, (dict(zip(rel.columns, r, strict=True)) for r in rel.fetchall()),
                    evidence, mappings, held, scopes, assumptions.values(), ids)
        require(held <= ids, 'unmatched held row ID')
        # Transfer typed result sets, not SQL supplied by the policy file, to the output writer.
        tables = {t: rows_of(db, t) for t in TABLES}
        for table, (names, types, rows) in tables.items():
            io.execute(f'CREATE TABLE {table} (' + ', '.join(f'"{c}" {t}' for c, t in zip(names, types, strict=True)) + ')')
            io.executemany(f'INSERT INTO {table} VALUES ({",".join("?" * len(names))})', rows)
            io.sql(f'FROM {table} ORDER BY row_id').write_parquet(str(out / f'{table}.parquet'))
        write_package(out / 'sdp', tables, rights, statements, dataset='cohort-rc2' if rc2 else 'cohort-rc1')
        cu_years = {(r['population'].split()[1], r['brood_year']) for r in pse}
        scoped = {r['question_id'] for r in scopes}
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parent, encoding='utf-8').strip()
        manifest = dict(use=USE, code_commit=commit, inputs=pins, keys=dict(observations=D1_KEY, pse=KEYS['observations'], exposures=KEYS['exposures']),
                        questions=questions, scoped_questions=sorted(scoped), outside_scope=sorted(set(questions) - scoped),
                        absent_pse_cu_years=[(cu, y) for cu in ('720', '721') for y in range(2015, 2020) if (cu, y) not in cu_years],
                        psc_refetch='match' if all(evidence.psc_matches.values()) else 'changed', usgs_refetch=evidence.proxy_result(),
                        assumptions=statements, rights=rights, join=join_report(tables, (2015, 2019) if rc2 else None), counts=counts(io, questions, rights, statements),
                        tools={pkg: version(pkg) for pkg in ('metasalmonpy', 'duckdb')}, outputs=tree(out))
    if denied:
        manifest['abstained'] = denied.report()
    if ruled:
        manifest['assumption_evidence'] = ruled
    require(inventory(root, d2, cfg) == pins, 'input changed during build')
    (out / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n', encoding='utf-8')


def check(out, other=None):
    manifest = read_json(out / 'manifest.json')
    require({k: v for k, v in tree(out).items() if k != 'manifest.json'} == manifest['outputs'], 'output hash mismatch')
    layout = manifest.get('mapping_layout', manifest.get('profile'))
    if layout in ('cohort-rc3', 'cohort-rc4', 'cohort-rc6'):
        from cohort import release_rc3, release_index, release_ersst
        verifier = {v.PROFILE: v for v in (release_rc3, release_index, release_ersst)}[layout]
        verifier.check(out, manifest)
        if other:
            require(tree(out) == tree(other), 'two builds differ')
        return
    with duckdb.connect() as db:
        for t in TABLES:
            db.read_parquet(str(out / f'{t}.parquet')).create_view(t)
        require(counts(db, manifest['questions'], manifest['rights'], manifest['assumptions']) == manifest['counts'], 'manifest count mismatch')
        tables = {t: rows_of(db, t) for t in TABLES}
        require(manifest['join'] == join_report(tables, manifest['join'].get('brood_year_scope')), 'manifest join mismatch')
        verify_package(out / 'sdp', tables)
    if other:
        require(tree(out) == tree(other), 'two builds differ')


def build(root, out, d2=D2, cfg=Inputs(), rc2=False):
    require(not out.exists(), 'choose a fresh output directory')
    require(not rc2 or cfg.pse_fetch, 'RC2 requires a PSE re-fetch')
    require(not Path(d2).is_absolute() and '..' not in Path(d2).parts, 'expected intake-relative D2 path')
    # No directory with provisional `reproduced` labels is published before the byte gate passes.
    with tempfile.TemporaryDirectory(prefix=out.name + '-stage-', dir=out.parent) as tmp:
        first, second = (Path(tmp) / n for n in ('first', 'second'))
        for dest in (first, second):
            dest.mkdir()
            single_build(root, d2, dest, cfg, rc2)
        check(first, second)
        first.rename(out)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    b = sub.add_parser('build')
    b.add_argument('intake', type=Path)
    b.add_argument('output', type=Path)
    b.add_argument('--d2', default=D2, help='intake-relative pinned D2 Parquet path')
    b.add_argument('--d1', nargs=2, default=D1, metavar=('CHILKO', 'BRISTOL'))
    b.add_argument('--rules', default=RULES)
    b.add_argument('--psc-refetch', default=PSC_FETCH)
    b.add_argument('--pse-refetch')
    b.add_argument('--rc2', action='store_true', help='RC2 package identity and declared 2015–2019 D2 scope')
    r = sub.add_parser('rc3', help='build local RC3 from a pinned view and intake-relative admission plan')
    r.add_argument('intake', type=Path)
    r.add_argument('plan')
    r.add_argument('output', type=Path)
    i = sub.add_parser('rc4', help='extend only monthly index windows over a declared population and brood range')
    i.add_argument('prior', type=Path, help='local assessed RC3 release directory')
    i.add_argument('intake', type=Path)
    i.add_argument('output', type=Path)
    i.add_argument('--trusted-manifest-sha256', required=True)
    i.add_argument('--population', required=True)
    i.add_argument('--brood-years', nargs=2, type=int, required=True, metavar=('START', 'END'))
    i.add_argument('--rules', required=True, help='intake-relative RC3-pinned release policy directory')
    i.add_argument('--d2-manifest', required=True, help='intake-relative RC3-pinned D2 manifest')
    e = sub.add_parser('rc6', help='add ERSST v5 first-summer temperatures to RC5 offline')
    for name in ('prior', 'netcdf', 'contract', 'output'):
        e.add_argument(name, type=Path)
    e.add_argument('--trusted-manifest-sha256', required=True)
    e.add_argument('--contract-sha256', required=True, help='RC5 bundle contract pin for comparison brood IDs')
    m = sub.add_parser('derive-mappings', help='apply pinned assumptions and one named recipe measure to a scored release')
    for name in ('prior', 'intake', 'output', 'assumptions', 'recipe'):
        m.add_argument(name, type=Path)
    for name in ('measure', 'profile', 'trusted-manifest-sha256', 'assumptions-sha256', 'recipe-sha256'):
        m.add_argument('--'+name, required=True)
    c = sub.add_parser('check')
    c.add_argument('output', type=Path)
    c.add_argument('other', type=Path, nargs='?')
    args = p.parse_args()
    if args.command == 'build':
        build(args.intake, args.output, args.d2, Inputs(tuple(args.d1), args.rules, args.psc_refetch, args.pse_refetch), args.rc2)
    elif args.command == 'rc3':
        from cohort import release_rc3
        release_rc3.build(args.intake, args.plan, args.output)
    elif args.command == 'rc4':
        from cohort import release_index
        release_index.build(args.prior, args.intake, args.output, args.trusted_manifest_sha256, args.population,
                            args.brood_years, args.rules, args.d2_manifest)
    elif args.command == 'rc6':
        from cohort import release_ersst
        release_ersst.build(args.prior, args.netcdf, args.contract, args.output, args.trusted_manifest_sha256,
                            args.contract_sha256)
    elif args.command == 'derive-mappings':
        from cohort import release_mappings
        release_mappings.build(args.prior, args.intake, args.output, args.assumptions, args.recipe, args.measure,
                               args.profile, args.trusted_manifest_sha256, args.assumptions_sha256, args.recipe_sha256)
    else:
        check(args.output, args.other)
    print(json.dumps(read_json(args.output / 'manifest.json')['join'], sort_keys=True))


if __name__ == '__main__':
    main()