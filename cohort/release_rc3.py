"""Build a local release from an assessed RC2 and explicitly accepted, scored recipe bundles."""

import json
import shutil
import subprocess
import tempfile
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

import duckdb
import pandas as pd

from cohort import recipe_evidence as policy, release as rc
from cohort.d1_join import FULL_AGES, _compare_admitted, key, records
from cohort.exposure_windows import SYSTEM
from cohort.recipe import require
from cohort.release_package import verify_package, write_package
from cohort.release_rules import ABSENT_KEY, COMMON, DETAIL, PSC, SourceFlags, by_key, psc_cell_matches, row_id


PROFILE = 'cohort-rc3'
NATIVE = 'native_only'
PROPERTIES = ('age', 'event year', 'smolt scope')
HOLDS = {'local-only', 'redistribution-unconfirmed'}
EXTRA = ['recipe_evidence', 'censor_reason', 'value_lexical']


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n', encoding='utf-8')


class View:
    """A separately prepared local snapshot, not discovery of inputs at build time."""

    def __init__(self, root):
        self.root = root.resolve()
        self.pins = rc.read_json(root/'pins.json')
        self.verify()

    def path(self, rel):
        require(rel in self.pins, 'unlisted release input')
        path = self.root/rel
        require(not Path(rel).is_absolute() and path.resolve() == path and path.is_relative_to(self.root),
                'input outside pinned view')
        return path

    def verify(self):
        for rel, digest in self.pins.items():
            require(rc.sha(self.path(rel)) == digest, f'input pin differs: {rel}')

    def read(self, rel):
        return rc.read_json(self.path(rel))


def domain():
    return dict(stocks=sorted(SYSTEM), brood_year_scope=[2015, 2019], age_bases=sorted(FULL_AGES))


def join(observations, exposures, declared):
    """Never infer eligibility from which keys happened to occur in either build."""
    lo, hi = declared['brood_year_scope']
    stocks = set(declared['stocks'])
    outside = defaultdict(set)
    eligible = []
    for r in observations:
        if r['age_basis'] not in declared['age_bases']:
            continue
        stock = r['population']
        if stock not in stocks:
            outside[stock, 'no exposure target; station ruling required'].add(key(r))
        elif not lo <= r['brood_year'] <= hi:
            outside[stock, 'outside exposure target brood years'].add(key(r))
        else:
            eligible.append(r)
    require(all(r['population'] in stocks and lo <= r['brood_year'] <= hi for r in exposures), 'D2 outside domain')
    report = _compare_admitted(exposures, eligible)
    require(report['ok'], 'bidirectional join mismatch')
    return dict(**report, domain=declared, outside=[dict(stock=s, reason=why, paths=len(keys))
                for (s, why), keys in sorted(outside.items())])


def check_prior_domain(prior_join, report):
    reconstructed = {k: v for k, v in report.items() if k not in ('domain', 'outside')}
    reconstructed.update(brood_year_scope=report['domain']['brood_year_scope'],
                         d1_paths_outside_scope=sum(r['paths'] for r in report['outside']))
    require(reconstructed == prior_join, 'declared domain differs from RC2 join')


def checked_slots(score, code):
    require(not score['failures'] and all(r['accounted'] for r in score['cells']), 'failed oracle score')
    slots = {}
    for r in score['slots']:
        slot = r['year'], r['column'], r['age']
        require(r['stock'] == code and r['accounted'] and r['role'] == 'slot' and slot not in slots and
                r['status'] in ('matched', 'pending', 'censored') and r['excluded_reason'] is None,
                'duplicate or inadmissible oracle slot')
        slots[slot] = r
    require(Counter(r['status'] for r in slots.values()) == score['counts']['slots'], 'oracle counts differ')
    return slots


def refetched_cells(view, folder, spec):
    receipt = by_key(view.read(f'{folder}/refetch.json')['files'], 'file')
    cells, matches = {}, {}
    for name, source in spec['sources'].items():
        file = Path(source['path']).name
        path = view.path(f'{folder}/{file}')
        digest = view.pins[f'{folder}/{file}']
        r = receipt[file]
        require(r['sha256'] == digest and r['pinned_sha256'] == source['sha256'] == view.pins[source['path']]
                and r['match'] is (digest == source['sha256']), 'invalid PSC re-fetch receipt')
        cells[file] = dict(enumerate(records(path), 2))
        matches[file] = r['match']
    return cells, matches


def assessed(row, cells, matches, flags):
    source, record, column = row['source'], row['source_record'], row['source_column']
    require(source in cells, 'unknown PSC recipe source')
    cell = f'record {record}, {column}' if record is not None else f'absent source row, {column}'
    citation = f"{source}, {row['source_version']}, {cell}"
    status, basis = 'no_value', citation
    if row['value'] is not None:
        matched = psc_cell_matches(row, cells[source].get(record, {}).get(column), matches)
        status = 'reproduced' if matched else 'single_read'
        basis = ('psc-refetch/refetch.json ' if matched else 'observations.csv: ') + citation
    return dict(evidence_status=status, evidence_basis=basis, authority='Pacific Salmon Commission', citation=citation,
                contested_by='none', rights='PSC', holds=';'.join(sorted(HOLDS)), assumptions='none',
                source_flags=flags.for_row(row))


def project(entry, export, target, score, previous, cells, matches, flags):
    """Join score, native D1 and paired proof before any comparable projection."""
    code = entry['code']
    stock = f"PSC:{code} {target['name']}"
    slots = checked_slots(score, code)
    source_counts = Counter(row['status'] for row, _ in export.pairs)
    rows, native = [], []
    for raw, proof in export.pairs:
        require(raw['stock'] == stock and proof['rights'] == 'PSC' and set(proof['holds']) == HOLDS,
                'stock or rights differ from admission')
        _, year, column, age = policy.slot(raw)
        oracle = slots.pop((year, column, age), None)
        require(oracle and (raw['stage'], raw['estimand']) == (oracle['stage'], oracle['estimand']),
                'recipe row outside scored slots')
        reason = target['censor'].get(str(year))
        require(reason == oracle['censor_reason'] and proof['censored'] is bool(reason)
                and (oracle['status'] == 'censored') == bool(reason), 'censor reason differs')
        blocked = policy.reasons(proof, *PROPERTIES)
        row = rc.typed_d1(raw, comparable=not blocked)
        rid = row_id(row, 'observations')
        if previous is not None:
            old = previous.pop(rid, None)
            require(old and all(old[k] == v for k, v in row.items()), 'prior PSC native D1 fields differ')
            require(not blocked, 'prior comparable row blocked')
            row.update({k: old[k] for k in (*COMMON, 'source_flags')})
        else:
            row.update(assessed(row, cells, matches, flags), row_id=rid)
        row.update(recipe_evidence=json.dumps(proof, sort_keys=True, separators=(',', ':')), censor_reason=reason,
                   value_lexical=raw['value'] or None)
        require(row['rights'] == 'PSC' and HOLDS <= set(row['holds'].split(';')), 'PSC release holds missing')
        (native if blocked else rows).append(row)
    require(not slots and not previous, 'missing scored or prior row')
    require(Counter(r['source_status'] for r in rows + native) == source_counts, 'source counts differ')
    return rows, native, dict(source_counts)


def values(table):
    names, _, rows = table
    return [dict(zip(names, r, strict=True)) for r in rows]


def parquet(out, name):
    with duckdb.connect() as db:
        db.read_parquet(str(out/f'{name}.parquet')).create_view(name)
        return rc.rows_of(db, name)


def write_observations(out, table, template, rows):
    names, types, _ = template
    pos = names.index('row_id')
    names = names[:pos] + EXTRA + names[pos:]
    types = types[:pos] + ['VARCHAR'] * len(EXTRA) + types[pos:]
    # An explicitly typed projection also handles a completely empty native-only table.
    frame = pd.DataFrame.from_records(rows, columns=names)
    # Avoid sampling Decimal precision or converting nullable integer locators to doubles.
    frame['value'] = frame['value'].map(lambda v: str(v) if pd.notna(v) else None)
    for n, t in zip(names, types, strict=True):
        if t in ('INTEGER', 'BIGINT'):
            frame[n] = frame[n].astype('Int64')
    with duckdb.connect(config={'threads': 1}) as db:
        db.register('batch', frame)
        columns = ', '.join(f'CAST("{n}" AS {t}) AS "{n}"' for n, t in zip(names, types, strict=True))
        db.sql(f'SELECT {columns} FROM batch ORDER BY row_id').write_parquet(str(out/f'{table}.parquet'))


def prior_coverage(previous, current):
    found = by_key(current, 'row_id')
    for old in previous:
        new = found.get(old['row_id'])
        require(new and all(new[k] == v for k, v in old.items()), 'prior observation changed or missing')


def audit(tables, inventory, declared):
    comparable, native = (values(tables[t]) for t in ('observations', NATIVE))
    by_key(comparable + native, 'row_id')  # no duplicate across the two resources
    counts, restrictions = defaultdict(Counter), policy.Abstentions()
    for table, rows in [('observations', comparable), (NATIVE, native)]:
        for row in rows:
            if row['rights'] != 'PSC':
                require(table != NATIVE and row['recipe_evidence'] is None, 'unexpected non-PSC recipe row')
                continue
            p = json.loads(row['recipe_evidence'])
            require((p['stock'], p['year'], p['column'], p['age']) ==
                    (row['population'], row['brood_year'], row['source_column'], row['age'] or ''), 'unpaired release evidence')
            require(p['state'] == policy.STATES[row['source_status']] and p['censored'] is bool(row['censor_reason'])
                    and p['rights'] == row['rights'] and set(p['holds']) == HOLDS <= set(row['holds'].split(';')),
                    'release policy differs')
            require(row['row_id'] == row_id(row, 'observations'), 'invalid recipe row key')
            blocked = restrictions.blocked(row['population'], p, *PROPERTIES)
            require(blocked == (table == NATIVE) and (not blocked or row['age_european'] is None), 'unsafe derived projection')
            counts[row['population']][row['source_status']] += 1
    expected = {e['stock']: e['rows_by_source_status'] for e in inventory if e['status'] == 'accepted'}
    require(dict(counts) == expected, 'inventory differs from recipe source counts')
    return (join(comparable, values(tables['exposures']), declared),
            dict(resource=NATIVE, rows=len(native), by_stock_and_reason=restrictions.report()))


def single(view, plan, out):
    declared = domain()
    spec = view.read(plan['spec'])
    entries = by_key(plan['stocks'], 'code')
    require(entries.keys() == spec['stocks'].keys(), 'incomplete stock inventory')
    prior_rel = plan['prior']
    prior = view.path(f'{prior_rel}/manifest.json').parent
    old = rc.read_json(prior/'manifest.json')
    require({k: v for k, v in rc.tree(prior).items() if k != 'manifest.json'} == old['outputs'] and
            all(view.pins.get(f'{prior_rel}/{k}') == v for k, v in old['outputs'].items()), 'prior package pin mismatch')
    template = parquet(prior, 'observations')
    previous = values(template)
    d2 = parquet(prior, 'exposures')
    check_prior_domain(old['join'], join(previous, values(d2), declared))
    # No legacy parser for PSC. Only non-PSC prior rows can seed the new table.
    rows = [r for r in previous if r['rights'] != 'PSC']
    prior_psc = defaultdict(dict)
    for r in previous:
        if r['rights'] == 'PSC':
            prior_psc[r['population']][r['row_id']] = r
    cells, matches = refetched_cells(view, plan['psc_refetch'], spec)
    flags = SourceFlags(records(view.path(spec['sources']['detail']['path'])))
    register = view.read(rc.REG)
    questions = by_key(register['questions'], 'id')
    native, inventory = [], []
    for code, entry in sorted(entries.items(), key=lambda item: int(item[0])):
        target = spec['stocks'][code]
        stock = f"PSC:{code} {target['name']}"
        require(set(entry['questions']) <= questions.keys() and all(entry[k] for k in
                ('recipe', 'pr', 'reason', 'owner_role', 'reopen', 't8_note')), 'incomplete stock decision')
        item = dict(entry, stock=stock, rows_by_source_status={}, native_only_rows=0, use_restrictions=[])
        inventory.append(item)
        if entry['status'] != 'accepted':
            require(entry['status'] in ('partial', 'gap'), 'unknown inventory status')
            continue
        bundle = entry['bundle']
        for member in policy.MEMBERS:
            view.path(f'{bundle}/{member}')
        export = policy.Export(view.root/bundle)
        require(export.pins == entry['scored_bundle'] and view.pins[entry['score']] == entry['score_sha256'],
                'accepted score or scored bundle changed')
        declaration = tomllib.loads(view.path(f'{bundle}/recipe.toml').read_text(encoding='utf-8'))
        require(declaration['identity']['code'] == code and declaration['identity']['name'] == target['name'] and
                all(export.sources[Path(s['path']).name] == s['sha256'] for s in spec['sources'].values()), 'wrong recipe identity or edition')
        score = view.read(entry['score'])
        admitted, restricted, counts = project(entry, export, target, score, prior_psc.pop(stock, None), cells, matches, flags)
        item.update(rows_by_source_status=counts, native_only_rows=len(restricted), oracle_counts=score['counts'],
                    use_restrictions=sorted({reason for r in restricted for reason in policy.reasons(json.loads(r['recipe_evidence']), *PROPERTIES)}))
        rows.extend(admitted)
        native.extend(restricted)
    require(not prior_psc, 'prior PSC stock omitted')
    prior_coverage(previous, rows)
    write_observations(out, 'observations', template, rows)
    write_observations(out, NATIVE, template, native)
    shutil.copyfile(prior/'exposures.parquet', out/'exposures.parquet')
    tables = {t: parquet(out, t) for t in ('observations', NATIVE)}
    tables['exposures'] = d2
    prior_coverage(previous, values(tables['observations']))
    joined, withheld = audit(tables, inventory, declared)
    write_package(out/'sdp', tables, register['rights'], old['assumptions'], dataset=PROFILE)
    write_json(out/'inventory.json', inventory)
    write_json(out/'join.json', joined)
    with duckdb.connect() as db:
        for t in rc.TABLES:
            db.read_parquet(str(out/f'{t}.parquet')).create_view(t)
        counts = rc.counts(db, sorted(questions), register['rights'], old['assumptions'])
    manifest = dict(profile=PROFILE, use=rc.USE, code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'],
                    cwd=Path(__file__).parent, encoding='utf-8').strip(), inputs=view.pins, oracle_spec_sha256=view.pins[plan['spec']],
                    prior_manifest_sha256=view.pins[f'{prior_rel}/manifest.json'], rights=register['rights'], questions=sorted(questions),
                    assumptions=old['assumptions'], keys=dict(old['keys'], absent_slot=ABSENT_KEY), counts=counts,
                    native_only=withheld, join=joined, outputs=rc.tree(out))
    if 'assumption_evidence' in old:
        manifest['assumption_evidence'] = old['assumption_evidence']
    write_json(out/'manifest.json', manifest)


def check(out, manifest):
    tables = {t: parquet(out, t) for t in (*rc.TABLES, NATIVE)}
    joined, withheld = audit(tables, rc.read_json(out/'inventory.json'), domain())
    require(joined == manifest['join'] == rc.read_json(out/'join.json') and withheld == manifest['native_only'],
            'RC3 admission or join report differs')
    with duckdb.connect() as db:
        for t in rc.TABLES:
            db.read_parquet(str(out/f'{t}.parquet')).create_view(t)
        require(rc.counts(db, manifest['questions'], manifest['rights'], manifest['assumptions']) == manifest['counts'],
                'RC3 counts differ')
    verify_package(out/'sdp', tables)


def build(root, plan_path, out):
    require(not out.exists(), 'choose a fresh output directory')
    view = View(root)
    plan = view.read(plan_path)
    with tempfile.TemporaryDirectory(prefix=out.name+'-stage-', dir=out.parent) as tmp:
        stage = Path(tmp)/'release'
        stage.mkdir()
        single(view, plan, stage)
        view.verify()
        rc.check(stage)
        stage.rename(out)