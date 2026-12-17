"""RC6 adds one regional, source-native first-summer series to pinned RC5."""

import hashlib
import json
import math
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path
from statistics import fmean

import duckdb

from cohort import exposure, release as rc, release_index as index, release_rc3 as rc3
from cohort.d1_join import FULL_AGES, key
from cohort.exposure_fetch import check as require
from cohort.exposure_windows import BOXES, windows
from cohort.release_package import verify_package, write_package
from cohort.release_rules import row_id

PROFILE = 'cohort-rc6'
VARIABLE = 'sst_ersstv5'
STOCK = 'PSC:7 Chilko'
REGION = 'bc_seak_shelf'
SOURCE = 'NOAA NCEI ERSST v5 via PSL'
AUTHORITY = 'NOAA National Centers for Environmental Information'
URL = 'https://downloads.psl.noaa.gov/Datasets/noaa.ersst.v5/sst.mnmean.nc'
PIN = '1ec6ff9f7ec0d3ca07c2993724de9d3d9a68791ae280637816ae1c8423ca5574'
CITATION = 'Huang et al. (2017), https://doi.org/10.1175/JCLI-D-16-0836.1'
RIGHTS = 'NOAA-ERSSTv5'
LICENSE = 'No constraints on data access or use'
NOTE = ('Reconstructed regional SST, not fish locations. Equal monthly means June through October. '
        'Valid cells weighted by cos(latitude), halved independently at the north and east edges.')
COPIED = ('observations.parquet', 'native_only.parquet', 'inventory.json')


def ocean_cell(y, x):
    south, north, west, east = BOXES[REGION]
    require(south <= y <= north and west <= x <= east, 'cell outside ERSST box')
    weight = math.cos(math.radians(y))
    edge = (.5 if y == north else 1) * (.5 if x == east else 1)
    return dict(lat=y, lon=x, half=weight*edge, full=weight)


def grid_means(grid, months):
    """Return both monthly means and the fixed ocean mask with unnormalized weights."""
    from netCDF4 import num2date

    v, t = grid['sst'], grid['time']
    require(v.dimensions == ('time', 'lat', 'lon') and v.units == 'degC' and
            grid.license == LICENSE, 'unexpected ERSST metadata')
    south, north, west, east = BOXES[REGION]
    lat = [(i, float(y)) for i, y in enumerate(grid['lat'][:]) if south <= y <= north]
    lon = [(j, (float(x)+180) % 360-180) for j, x in enumerate(grid['lon'][:])]
    lon = [(j, x) for j, x in lon if west <= x <= east]
    require(lat and lon, 'empty ERSST box')
    dates = num2date(t[:], t.units, calendar=getattr(t, 'calendar', 'standard'))
    series, cells = {}, None
    for k, stamp in enumerate(dates):
        month = date(stamp.year, stamp.month, 1)
        if month not in months:
            continue
        require(month not in series, 'duplicate ERSST month')
        # netCDF4 masks the source missing_value and valid_range before weighting.
        field = v[k, [i for i, _ in lat], [j for j, _ in lon]].astype('f8').filled(math.nan)
        valid, values = [], []
        for i, (_, y) in enumerate(lat):
            for j, (_, x) in enumerate(lon):
                value = float(field[i, j])
                if not -1.8 <= value <= 45:
                    continue
                valid.append(ocean_cell(y, x))
                values.append(value)
        require(valid and (cells is None or valid == cells), 'empty or changing ERSST ocean mask')
        cells = valid
        series[month] = {rule: fmean(values, weights=[c[rule] for c in cells]) for rule in ('half', 'full')}
    require(series.keys() == months, 'incomplete ERSST calendar')
    return series, cells


def summers(observations):
    paths = {key(r) for r in observations if r['population'] == STOCK and r['age_basis'] in FULL_AGES
             and 1952 <= r['brood_year'] <= 2017}
    selected = {p: w for p in sorted(paths) if p[2].startswith('1.') for w in windows(*p)
                if w.stage == 'first_marine_summer'}
    require(selected, 'no admitted age-1 Chilko smolt paths')
    return selected


def month_keys(window):
    return [d for d in window.days() if d.day == 1]


def new_rows(paths, series):
    half = {d: pair['half'] for d, pair in series.items()}
    for (stock, brood, age), w in paths.items():
        summary = exposure.continuous(half, month_keys(w), 'mean')
        require(summary.n == 5 and summary.fraction == 1, 'incomplete first summer')
        row = dict(population=stock, brood_year=brood, age=age, stage=w.stage, winter_ordinal=w.ordinal,
                   window_start=w.start, window_end=w.end, region=w.region, variable=VARIABLE, statistic='mean',
                   value=summary.value, unit='°C', source=SOURCE, source_version='sha256:' + PIN,
                   coverage_fraction=summary.fraction, n_obs=summary.n, status=summary.status,
                   reason=summary.reason, note=NOTE, evidence_status='single_read',
                   evidence_basis=f'sst(time,lat,lon) {w.start}/{w.end}, {REGION}, ersst.json',
                   authority=AUTHORITY, citation=f'{SOURCE}, {URL}, {CITATION}',
                   contested_by='none', rights=RIGHTS, holds='local-only;redistribution-unconfirmed',
                   assumptions='A3-calendar-month-windows')
        yield dict(row, row_id=row_id(row, 'exposures'))


def comparison(series, broods):
    require(broods and all(type(b) is int for b in broods) and sorted(set(broods)) == broods, 'invalid comparison broods')
    differences = []
    for brood in broods:
        dates = [date(brood+2, m, 1) for m in range(6, 11)]
        require(all(d in series for d in dates), 'comparison brood missing')
        differences.append(fmean(series[d]['half'] for d in dates) - fmean(series[d]['full'] for d in dates))
    return dict(broods=broods, half_minus_full_mean_degC=fmean(differences),
                max_absolute_difference_degC=max(map(abs, differences)))


def provenance(series, cells, broods):
    require(cells and len({(c['lat'], c['lon']) for c in cells}) == len(cells) and
            cells == [ocean_cell(c['lat'], c['lon']) for c in cells], 'invalid ERSST grid weights')
    require(all(set(pair) == {'half', 'full'} and all(-1.8 <= v <= 45 for v in pair.values())
                for pair in series.values()), 'invalid monthly ERSST means')
    return dict(source=SOURCE, publisher=AUTHORITY, url=URL, sha256=PIN, retrieved='2026-12-17T04:16:16Z', license=LICENSE,
                metadata='sst.mnmean.nc global attributes and sst variable attributes',
                original_format='https://doi.org/10.7289/V5T72FNM (NetCDF metadata_link)',
                relations='No typed relations in file. Registry records not checked offline. Check before reuse.',
                citation=CITATION, variable='sst(time,lat,lon)', units='degC', region=REGION,
                south_north_west_east=list(BOXES[REGION]), cells=cells, method=NOTE,
                mask='Exclude missing_value and values outside valid_range [-1.8,45] degC.',
                ontology='Source-native. Insufficient evidence for a whole-variable mapping.',
                monthly={d.isoformat(): pair for d, pair in series.items()},
                summers={str(y): {rule: fmean(series[date(y, m, 1)][rule] for m in range(6, 11))
                                  for rule in ('half', 'full')} for y in sorted({d.year for d in series})},
                comparison=comparison(series, broods))


def inherited(out, table):
    """Fingerprint complete inherited rows, including flags, holds, and exact SDP bytes."""
    names, types, rows = table
    pos = names.index('variable')
    kept = [row for row in rows if row[pos] != VARIABLE]
    digest = hashlib.sha256(json.dumps([names, types, kept], default=str, allow_nan=False).encode()).hexdigest()
    # RC5 exposures have one physical line per row in row_id order. Fail closed if this changes.
    with (out/'sdp/data/exposures.csv').open('rb') as fp:
        raw = hashlib.sha256(next(fp))
        for line, row in zip(fp, rows, strict=True):
            if row[pos] != VARIABLE:
                raw.update(line)
    return dict(exposure_rows=len(kept), exposure_rows_sha256=digest, exposure_csv_sha256=raw.hexdigest(),
                files={name: rc.sha(out/name) for name in (*COPIED, 'sdp/data/observations.csv', 'sdp/data/native_only.csv')})


def audit(out, tables, prior, evidence):
    require(inherited(out, tables['exposures']) == prior, 'inherited RC5 rows or files changed')
    paths = summers(rc3.values(tables['observations']))
    series = {date.fromisoformat(k): v for k, v in evidence['monthly'].items()}
    require(series.keys() == {d for w in paths.values() for d in month_keys(w)}, 'ERSST month domain differs')
    broods = evidence['comparison']['broods']
    require(evidence == provenance(series, evidence['cells'], broods), 'ERSST provenance differs')
    expected = sorted(new_rows(paths, series), key=lambda r: r['row_id'])
    actual = [r for r in rc3.values(tables['exposures']) if r['variable'] == VARIABLE]
    require(actual == expected, 'ERSST stage, coverage or value mismatch')
    require(all((STOCK, b, '1.2') in paths for b in broods), 'comparison age path missing')
    return dict(ok=True, inherited=prior, variable=VARIABLE, matched=len(actual),
                comparison_broods=len(broods), complete_months=len(series))


def rights_statement():
    return f'{SOURCE}. NetCDF license: {LICENSE}. {CITATION}.'


def check(out, manifest):
    require(manifest['profile'] == PROFILE, 'expected RC6 profile')
    require(manifest['inputs']['sst.mnmean.nc'] == PIN and manifest['rights'][RIGHTS] == rights_statement(),
            'RC6 source pin or rights differ')
    tables = index.tables_at(out)
    # Recheck the predecessor's domains independently of the saved row fingerprints.
    names, types, rows = tables['exposures']
    pos = names.index('variable')
    prior = dict(tables, exposures=(names, types, [r for r in rows if r[pos] != VARIABLE]))
    previous, withheld = index.audit(out, prior, manifest['index_domain'], rc3.domain())
    require(previous['ok'] and withheld == manifest['native_only'], 'RC6 inherited admission differs')
    joined = previous | audit(out, tables, manifest['join']['inherited'], rc.read_json(out/'ersst.json'))
    require(joined == manifest['join'] == rc.read_json(out/'join.json'), 'RC6 join differs')
    require(index.counts(out, manifest) == manifest['counts'], 'RC6 counts differ')
    verify_package(out/'sdp', tables)


def build(prior, raw, contract, out, digest, contract_pin):
    from netCDF4 import Dataset

    require(not out.exists() and not out.resolve().is_relative_to(prior.resolve()), 'choose fresh output outside RC5')

    def verify():
        require(rc.sha(prior/'manifest.json') == digest, 'RC5 manifest pin mismatch')
        old = rc.read_json(prior/'manifest.json')
        require(old['profile'] == 'cohort-rc5' and old['mapping_layout'] == index.PROFILE, 'expected RC5')
        require(rc.tree(prior) == dict(old['outputs'], **{'manifest.json': digest}), 'RC5 output pin mismatch')
        require(rc.sha(raw) == PIN and rc.sha(contract) == contract_pin, 'ERSST or comparison contract pin mismatch')
        return old

    old = verify()
    comparison_contract = rc.read_json(contract)
    release = comparison_contract.get('release', {})
    require(release.get('manifest_sha256') == digest, 'comparison contract requires same RC5')
    require(comparison_contract.get('stock') == STOCK and comparison_contract.get('format') == 'model-input-bundle/1',
            'comparison contract stock or format differs')
    pins = {name: old['outputs'][name] for name in ('observations.parquet', 'exposures.parquet')}
    require(release.get('tables') == pins, 'comparison contract table pins differ from RC5')
    broods = [b for part in ('search_train', 'search_validation', 'sealed_test') for b in comparison_contract['split'][part]]
    paths = summers(rc3.values(rc3.parquet(prior, 'observations')))
    with Dataset(raw) as grid:
        series, cells = grid_means(grid, {d for w in paths.values() for d in month_keys(w)})
    evidence = provenance(series, cells, broods)
    previous = rc3.parquet(prior, 'exposures')
    require(all(r[previous[0].index('variable')] != VARIABLE for r in previous[2]), 'RC5 already contains ERSST')
    before = inherited(prior, previous)
    with tempfile.TemporaryDirectory(prefix=out.name+'-stage-', dir=out.parent) as tmp:
        stage = Path(tmp)/'release'
        stage.mkdir()
        for name in COPIED:
            shutil.copyfile(prior/name, stage/name)
        with duckdb.connect(config={'threads': 1}) as db:
            db.read_parquet(str(prior/'exposures.parquet')).create('exposures')
            names = previous[0]
            db.executemany(f'INSERT INTO exposures VALUES ({",".join("?" * len(names))})',
                           [tuple(r[n] for n in names) for r in new_rows(paths, series)])
            db.sql('FROM exposures ORDER BY row_id').write_parquet(str(stage/'exposures.parquet'))
        tables = index.tables_at(stage)
        rights = old['rights'] | {RIGHTS: rights_statement()}
        write_package(stage/'sdp', tables, rights, old['assumptions'], dataset=PROFILE)
        joined = old['join'] | audit(stage, tables, before, evidence)
        rc3.write_json(stage/'ersst.json', evidence)
        rc3.write_json(stage/'join.json', joined)
        manifest = {k: old[k] for k in ('use', 'keys', 'assumptions', 'assumption_evidence', 'questions',
                                        'native_only', 'index_domain', 'measure_id')}
        manifest.update(profile=PROFILE, prior_manifest_sha256=digest, rights=rights, join=joined,
                        inputs={'sst.mnmean.nc': PIN, 'model_contract.json': contract_pin},
                        code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).parent,
                                                            encoding='utf-8').strip(),
                        outputs=rc.tree(stage))
        manifest['counts'] = index.counts(stage, manifest)
        rc3.write_json(stage/'manifest.json', manifest)
        rc.check(stage)
        verify()
        stage.rename(out)
