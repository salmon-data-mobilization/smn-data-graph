"""Extend only the two monthly basin indices from an assessed RC3, offline."""

import shutil
import subprocess
import tempfile
from pathlib import Path

import duckdb

from cohort import exposure, release as rc, release_rc3 as rc3
from cohort.d1_join import FULL_AGES, _compare_admitted, key, records
from cohort.exposure_fetch import NPGO, PDO
from cohort.exposure_windows import SYSTEM, windows
from cohort.release_package import verify_package, write_package
from cohort.release_rules import Evidence, by_key, holds_map

PROFILE = 'cohort-rc4'
FILES = [('pdo', 'pdo.dat', PDO), ('npgo', 'npgo.txt', NPGO)]


def in_scope(row, target):
    lo, hi = target['brood_year_scope']
    return row['population'] in target['stocks'] and lo <= row['brood_year'] <= hi


def index_join(observations, exposures, target, legacy):
    """Every admitted full path needs both drivers for every marine stage/ordinal."""
    eligible = [r for r in observations if r['age_basis'] in FULL_AGES and in_scope(r, target)]
    expected = {(p, b, a, w.stage, w.ordinal, w.start, w.end, v, 'mean')
                for p, b, a in {key(r) for r in eligible} for w in windows(p, b, a)
                if w.stage in exposure.INDEX_STAGES for v in exposure.INDICES}
    rows = []
    for r in exposures:
        selected = in_scope(r, target) and r['variable'] in exposure.INDICES
        rc.require(selected or in_scope(r, legacy), 'exposure outside declared domains')
        if selected:
            rows.append(r)
    columns = ('population', 'brood_year', 'age', 'stage', 'winter_ordinal', 'window_start', 'window_end', 'variable', 'statistic')
    actual = {tuple(r[c] for c in columns) for r in rows}
    rc.require(actual == expected and len(actual) == len(rows), 'index stage-window mismatch')
    report = _compare_admitted(rows, eligible)
    rc.require(report['ok'], 'index path join mismatch')
    return dict(**report, domain=target, variables=list(exposure.INDICES), windows=len(actual))


def pinned_indices(root, pins, d2_manifest):
    """Match the RC3-pinned re-fetch to the original D2 raw-input hashes."""
    def pinned(rel):
        rc.require(rel in pins and rc.sha(root/rel) == pins[rel], f'input pin mismatch: {rel}')
        return root/rel

    original = rc.read_json(pinned(d2_manifest))['inputs']['raw']
    folder = pinned(f'{rc.FETCH}/manifest.json').parent
    receipt = rc.read_json(folder/'manifest.json')
    versions = {}
    for variable, name, url in FILES:
        path = pinned(f'{rc.FETCH}/{name}')
        r = receipt[name]
        rc.require(r['group'] == variable and r['url'] == url and r['bytes'] == path.stat().st_size
                   and original[name] == r['sha256'] == pins[f'{rc.FETCH}/{name}'], 'index original / re-fetch mismatch')
        versions[variable] = original[name], r['retrieved'][:10]
    return *exposure.index_inputs(folder, receipt), versions


def assessed(root, old, paths, rules, d2_manifest):
    data, sources, versions = pinned_indices(root, old['inputs'], d2_manifest)
    evidence = Evidence([], [], [], None, versions, {}, [], {})
    def policy(name):
        rel = f'{rules}/{name}.csv'
        rc.require(rel in old['inputs'] and rc.sha(root/rel) == old['inputs'][rel], f'policy pin mismatch: {rel}')
        return list(records(root/rel))

    holds = holds_map(policy('holds_by_rights'), old['rights'])
    held = set(by_key(policy('held_values'), 'row_id')) if f'{rules}/held_values.csv' in old['inputs'] else set()
    scopes, assumptions = policy('contested_scope'), policy('assumptions')
    rc.require({r['id']: r['statement'] for r in assumptions} == old['assumptions'], 'assumption set differs')
    schema = [tuple(col.split()) for col in exposure.FIELDS.split(',')]
    names = [name for name, _ in schema]
    rows = (dict(zip(names, row, strict=True)) for row in exposure.rows(paths, data, sources, indices_only=True))
    with duckdb.connect(config={'threads': 1, 'enable_external_access': False}) as db:
        rc.materialize(db, 'exposures', schema, rows, evidence, holds, held, scopes, assumptions, set())
        return rc.rows_of(db, 'exposures')


def extend(prior, out, indices, legacy):
    names, types, rows = indices
    previous = rc3.parquet(prior, 'exposures')
    rc.require(previous[:2] == (names, types), 'exposure schema differs')
    i = names.index('row_id')
    old = {r[i]: r for r in previous[2]}
    new = []
    for r in rows:
        if r[i] in old:
            rc.require(old[r[i]] == r, 'recomputed prior exposure differs')
        else:
            row = dict(zip(names, r, strict=True))
            rc.require(not in_scope(row, legacy), 'missing index row in predecessor domain')
            if row['value'] is None:
                # The new window is not a record in the legacy D2 parquet.
                row['evidence_basis'] = f"{row['citation']}: {row['reason']}"
            new.append(tuple(row.values()))
    with duckdb.connect(config={'threads': 1}) as db:
        db.read_parquet(str(prior/'exposures.parquet')).create('exposures')
        if new:
            db.executemany(f'INSERT INTO exposures VALUES ({",".join("?" * len(names))})', new)
        db.sql('FROM exposures ORDER BY row_id').write_parquet(str(out/'exposures.parquet'))


def tables_at(out):
    # Keep the predecessor's resource and column-dictionary order.
    return {t: rc3.parquet(out, t) for t in ('observations', rc3.NATIVE, 'exposures')}


def audit(out, tables, target, legacy):
    exp = rc3.values(tables['exposures'])
    idx = index_join(rc3.values(tables['observations']), exp, target, legacy)
    names, types, rows = tables['exposures']
    subset = [row for row, r in zip(rows, exp, strict=True) if in_scope(r, legacy)]
    report, withheld = rc3.audit(dict(tables, exposures=(names, types, subset)), rc.read_json(out/'inventory.json'), legacy)
    return dict(ok=report['ok'] and idx['ok'], legacy=report, indices=idx), withheld


def counts(out, manifest):
    with duckdb.connect() as db:
        for t in rc.TABLES:
            db.read_parquet(str(out/f'{t}.parquet')).create_view(t)
        return rc.counts(db, manifest['questions'], manifest['rights'], manifest['assumptions'])


def check(out, manifest):
    tables = tables_at(out)
    joined, withheld = audit(out, tables, manifest['index_domain'], rc3.domain())
    rc.require(joined == manifest['join'] == rc.read_json(out/'join.json') and withheld == manifest['native_only'],
               'RC4 admission or join differs')
    rc.require(counts(out, manifest) == manifest['counts'], 'RC4 counts differ')
    verify_package(out/'sdp', tables)


def build(prior, root, out, digest, population, years, rules, d2_manifest):
    rc.require(not out.exists(), 'choose a fresh output directory')
    rc.require(population in SYSTEM and years[0] <= years[1], 'unknown population or inverted year range')
    rc.require(rc.sha(prior/'manifest.json') == digest, 'RC3 manifest pin mismatch')
    old = rc.read_json(prior/'manifest.json')
    rc.require(old['profile'] == rc3.PROFILE and old['join']['domain'] == rc3.domain(), 'expected assessed RC3 domain')
    prior_files = dict(old['outputs'], **{'manifest.json': digest})
    rc.require(rc.tree(prior) == prior_files, 'RC3 output pin mismatch')
    target = dict(stocks=[population], brood_year_scope=list(years), age_bases=sorted(FULL_AGES))
    paths = sorted({key(r) for r in records(prior/'observations.parquet') if r['age_basis'] in FULL_AGES and in_scope(r, target)})
    rc.require(paths, 'no admitted full age paths in scope')
    with tempfile.TemporaryDirectory(prefix=out.name+'-stage-', dir=out.parent) as tmp:
        stage = Path(tmp)/'release'
        stage.mkdir()
        for name in ('observations.parquet', 'native_only.parquet', 'inventory.json'):
            shutil.copyfile(prior/name, stage/name)
        extend(prior, stage, assessed(root, old, paths, rules, d2_manifest), rc3.domain())
        tables = tables_at(stage)
        joined, withheld = audit(stage, tables, target, rc3.domain())
        rc.require(joined['legacy'] == old['join'] and withheld == old['native_only'], 'prior admission differs')
        write_package(stage/'sdp', tables, old['rights'], old['assumptions'], dataset=PROFILE)
        rc3.write_json(stage/'join.json', joined)
        manifest = {k: old[k] for k in ('use', 'keys', 'rights', 'assumptions', 'questions', 'native_only')}
        if 'assumption_evidence' in old:
            manifest['assumption_evidence'] = old['assumption_evidence']
        sources = [f'{rc.FETCH}/{name}' for name in ('manifest.json', *(n for _, n, _ in FILES))]
        sources += [f'{rules}/{n}.csv' for n in ('assumptions', 'contested_scope', 'holds_by_rights', 'held_values')
                    if f'{rules}/{n}.csv' in old['inputs']]
        manifest.update(profile=PROFILE, prior_manifest_sha256=digest, index_domain=target,
                        inputs={k: old['inputs'][k] for k in [d2_manifest, *sources]},
                        code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).parent,
                                                            encoding='utf-8').strip(),
                        join=joined, counts=counts(stage, old), outputs=rc.tree(stage))
        rc3.write_json(stage/'manifest.json', manifest)
        rc.require(rc.tree(prior) == prior_files and all(rc.sha(root/k) == v for k, v in manifest['inputs'].items()),
                   'input changed during build')
        stage.rename(out)