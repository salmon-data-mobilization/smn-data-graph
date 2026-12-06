"""D2 stage-window exposures. Fetch once; build offline from verified pins."""

import argparse
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean

import duckdb

from cohort import exposure_usgs as usgs
from cohort.exposure_fetch import SST, STATION, check, fetch, refetch, series_hash, verify_build_pins
from cohort.exposure_sources import casts, gauge, monthly, pink_cells, temperatures
from cohort.exposure_windows import needed, paths, windows

NO_USGS = "no USGS daily series at the population's outlet in window (targets §6)"
NO_PINK = 'no printed total abundance found (targets §6)'
PINK_NOTE = 'unit from article text; Table 1 prints none (p.1, layout lines 46-49)'
PARTIAL_REASON = 'less than 80% of window covered; value from observed days only'
PARTIAL_NOTE = 'partial window: max is over observed days only; mean may be biased if gaps cluster'
STATUSES = ('covered', 'partial', 'missing', 'not_applicable', 'point_sample', 'proxy')
FIELDS = ('population VARCHAR, brood_year INTEGER, age VARCHAR, stage VARCHAR, winter_ordinal INTEGER, '
          'window_start DATE, window_end DATE, region VARCHAR, variable VARCHAR, statistic VARCHAR, '
          'value DOUBLE, unit VARCHAR, source VARCHAR, source_version VARCHAR, coverage_fraction DOUBLE, '
          'n_obs INTEGER, status VARCHAR, reason VARCHAR, note VARCHAR')
COVER = 'population, brood_year, age, stage, winter_ordinal, variable, coverage_fraction, n_obs, status, reason'
INDEX_STAGES = {'first_marine_summer', 'ocean_winter', 'return_migration'}
INDICES = ('pdo', 'npgo')


@dataclass(frozen=True)
class Observation:
    value: float | None
    fraction: float | None
    n: int | None
    status: str
    reason: str | None = None


def continuous(series, keys, statistic):
    values = [series[k] for k in keys if series.get(k) is not None]
    n = len(values)
    fraction = n/len(keys)
    if not n:
        return Observation(None, 0, 0, 'missing', 'no valid observations in window')
    value = {'mean': fmean, 'max': max}[statistic](values)
    if fraction < 0.8:
        return Observation(value, fraction, n, 'partial', PARTIAL_REASON)
    return Observation(value, fraction, n, 'covered')


def point_sample(events, w):
    in_window = [c for c in events if w.start <= c.day <= w.end and c.in_box(w.region)]
    samples = [c for c in in_window if c.temperature is not None]
    excluded = len(in_window) - len(samples)
    note = f'casts without 0-10 m value: {excluded}' if excluded else None
    if not samples:
        return Observation(None, 0, 0, 'missing', 'no qualifying CTD cast in box and window'), note
    fraction = len({c.day for c in samples})/((w.end - w.start).days+1)
    return Observation(fmean(c.temperature for c in samples), fraction, len(samples), 'point_sample'), note


def measure(w, data, *, indices_only=False):
    """Yield variable, statistic, region, summary and optional source note."""
    statistics = index_statistics if indices_only else window_statistics
    for variable, statistic, region, result, note in statistics(w, data):
        if result.status == 'partial' or (result.status == 'proxy' and result.fraction < .8):
            note = note + '; ' + PARTIAL_NOTE if note else PARTIAL_NOTE
        yield variable, statistic, region, result, note


def index_statistics(w, data):
    if w.stage in INDEX_STAGES:
        months = [d for d in w.days() if d.day == 1]
        for variable in INDICES:
            note = None
            if variable == 'npgo' and months[-1] > data['npgo_final_month']:
                note = 'includes preliminary NPGO months (source header)'
            yield variable, 'mean', 'north_pacific', continuous(data[variable], months, 'mean'), note


def window_statistics(w, data):
    days = list(w.days())
    empty = Observation(None, None, None, 'not_applicable', 'freshwater age 0')
    if w.region == 'chilko_outlet':
        for variable, statistic in [('discharge', 'mean'), ('discharge', 'max'), ('water_level', 'mean')]:
            result = continuous(data[variable], days, statistic) if days else empty
            note = 'unit not printed by source'
            if days:
                symbols = data['hydat_symbols'][variable]
                counts = Counter(symbols[d] for d in days if d in symbols)
                if counts:
                    note += '; HYDAT symbols: ' + '; '.join(f'{s}={counts[s]}' for s in sorted(counts))
            yield variable, statistic, w.region, result, note
    elif w.region == 'kvichak_freshwater':
        for variable in ('flow', 'water_temperature'):
            for statistic in ('mean', 'max'):
                if not days:
                    yield variable, statistic, w.region, empty, None
                    continue
                series = data['proxy'][variable]
                daily = continuous(series.values, days, statistic)
                if daily.n:
                    reason = 'proxy; ' + PARTIAL_REASON if daily.fraction < .8 else None
                    result = Observation(daily.value, daily.fraction, daily.n, 'proxy', reason)
                else:
                    result = Observation(None, 0, 0, 'missing', 'proxy source has no valid observations in window')
                n = len(series.provisional.intersection(days))
                note = usgs.NOTE + (f'; provisional days: {n}' if n else '')
                counts = Counter(q for d in days for q in series.qualifiers.get(d, ()))
                if counts:
                    note += '; USGS qualifiers: ' + '; '.join(f'{q}={counts[q]}' for q in sorted(counts))
                note += '; ' + usgs.ASSUMPTION
                yield variable, statistic, usgs.REGION, result, note
    elif w.region == 'bristol_bay_freshwater':
        for variable in ('flow', 'water_temperature'):
            yield variable, None, w.region, Observation(None, 0, 0, 'missing', NO_USGS) if days else empty, None
    else:
        yield 'sst', 'mean', w.region, continuous(data['sst'][w.region], days, 'mean'), None
        yield from index_statistics(w, data)
        if w.stage in ('ocean_winter', 'return_migration'):
            token = data['pink_abundance'].get(w.end.year)
            result = Observation(float(token), 1, 1, 'covered') if token is not None else Observation(None, 0, 0, 'missing', NO_PINK)
            yield 'pink_abundance', 'annual_value', 'north_pacific', result, PINK_NOTE
        if w.stage == 'ocean_winter' and w.end.year in (2019, 2020, 2022):
            yield 'sea_temperature_ctd', 'mean_of_cast_means', w.region, *point_sample(data['casts'], w)


def hydat_unit_check(raw):
    """Do not carry forward the 'not printed' note if unit metadata appears."""
    collection = json.loads((raw/'hydat-collection.json').read_bytes())
    station = json.loads((raw/'hydat-station.json').read_bytes())['properties']
    metadata = json.dumps([collection['description'], collection['title'], station], ensure_ascii=False)
    check(not re.search(r'\bunits?\s*[:=]|_unit|m[³3]/s|cubic met|\bmet(?:er|re)s?\b', metadata, re.I),
          'inspect updated HYDAT metadata for source-printed units')


def index_inputs(raw, records):
    pdo, npgo, update, cutoff = monthly((raw/'pdo.dat').read_text(encoding='utf-8'), (raw/'npgo.txt').read_text(encoding='utf-8'))
    return dict(pdo=pdo, npgo=npgo, npgo_final_month=cutoff), dict(
        pdo=('index', 'NCEI ERSST v5 PDO', 'sha256:' + records['pdo.dat']['sha256']),
        npgo=('index', 'NPGO monthly', update+'; sha256:' + records['npgo.txt']['sha256']))


def inputs(raw, records, cohorts, output, usgs_raw=None):
    days = needed(cohorts)
    data, proxies = {}, {}
    if 'kvichak_freshwater' in days:
        check(usgs_raw is not None, 'Kvichak requires a pinned --usgs-raw directory')
        data['proxy'], proxies = usgs.usgs_inputs(usgs_raw, days['kvichak_freshwater'])
    hydat_unit_check(raw)
    hydat = gauge(raw, records, days['chilko_outlet'])
    indices, index_sources = index_inputs(raw, records)
    with (raw/'ctd.csv').open(newline='', encoding='utf-8-sig') as fp:
        points = casts(csv.DictReader(fp))
    data.update(**hydat, **indices,
                casts=points, sst=temperatures(raw, records, days), pink_abundance=pink_cells(raw/'pink.pdf', output/'pink_cells.csv'))
    def pin(name):
        return 'sha256:' + records[name]['sha256']
    # A canonical series pin binds every page, in stable filename order.
    retrieved = max(r['retrieved'][:10] for r in records.values() if r['group'] == 'hydat')
    gauge_version = f'api.weather.gc.ca hydrometric-daily-mean; retrieved {retrieved}; canonical sha256:{series_hash(records, "hydat")}'
    wsc = (None, f'HYDAT {STATION} hydrometric-daily-mean', gauge_version)
    no_gauge = (None, 'USGS daily values', None)
    sources = dict(discharge=wsc, water_level=wsc, flow=no_gauge, water_temperature=no_gauge,
                   **index_sources,
                   sst=('°C', SST, 'OISST v2.1; sha256:'+series_hash(records, 'sst')),
                   pink_abundance=('millions of fish', 'TR17-article Table 1 Total/Pink', pin('pink.pdf')),
                   sea_temperature_ctd=('°C', 'IYS Integrated CTD', 'v4; '+pin('ctd.csv')))
    sources.update({(usgs.REGION, var): s for var, s in proxies.items()})
    return data, sources


def rows(cohorts, data, sources, *, indices_only=False):
    for stock, year, age in cohorts:
        for w in windows(stock, year, age):
            for variable, statistic, region, result, note in measure(w, data, indices_only=indices_only):
                unit, source, version = sources.get((region, variable), sources[variable])
                yield (stock, year, age, w.stage, w.ordinal, w.start, w.end, region, variable, statistic,
                       result.value, unit, source, version, result.fraction, result.n, result.status, result.reason, note)


def report(coverage, events, cast_windows):
    groups, reasons = defaultdict(Counter), defaultdict(set)
    for pop, year, _, stage, _, _, _, _, status, reason in coverage:
        groups[pop, year, stage][status] += 1
        if reason:
            reasons[pop, year, stage].add(reason)
    lines = ['# D2 coverage', '', 'Counts are age paths × winter ordinals × variables; shared statistics count once.', '',
             '| Population | Brood | Stage | ' + ' | '.join(STATUSES) + ' | Reasons |', '|'+'---|'*(4+len(STATUSES))]
    for key, counts in sorted(groups.items()):
        cells = [*key, *(counts[s] for s in STATUSES), '; '.join(sorted(reasons[key]))]
        lines.append('| '+' | '.join(map(str,cells))+' |')
    lines += ['', '## ' + usgs.ASSUMPTION, '', 'Proxy coverage rows (shared statistics counted once).', '',
              '| Population | Brood | Age | Stage | Variable | Valid days | Coverage fraction |', '|---|---:|---|---|---|---:|---:|']
    for pop, year, age, stage, _, var, fraction, n, status, _ in sorted(coverage):
        if status == 'proxy':
            lines.append('| '+' | '.join(map(str, [pop, year, age, stage, var, n, fraction]))+' |')
    lines += ['', '## Bristol Bay freshwater', '', 'Other available tributary gauges, not used:', '',
              '- Chulitna R (15298040): available, not used: tributary gauge',
              '- Bear C (15300100): available, not used: tributary gauge',
              '- Upper Talarik C (15300250): available, not used: tributary gauge', '',
              '## IYS cast inventory', '', 'Distinct profile events before the upper-layer validity test. '
              'Events without profile rows are not casts in this inventory.', '',
              '| Window start | Window end | Region | In box, in window | Outside box, in window | In box, outside window | Outside both |',
              '|---|---|---|---:|---:|---:|---:|']
    excluded = set()
    for start, end, region in cast_windows:
        counts = Counter()
        for c in events:
            in_time = start <= c.day <= end
            if c.survey == end.year or in_time:
                in_box = c.in_box(region)
                counts[in_box, in_time] += 1
                if in_box and in_time and c.temperature is None:
                    excluded.add(c.event_id)
        cells = [counts[b,t] for b,t in ((True,True), (False,True), (True,False), (False,False))]
        lines.append('| '+' | '.join(map(str, [start, end, region, *cells]))+' |')
    lines += ['', f'Distinct in-box, in-window casts without 0-10 m value: {len(excluded)}']
    return '\n'.join(lines)+'\n'


def project(out, measurements, events):
    with duckdb.connect(':memory:', config={'threads':'1'}) as db:
        db.execute('CREATE TABLE d2 (' + FIELDS + ')')
        db.executemany('INSERT INTO d2 VALUES ('+','.join('?'*len(FIELDS.split(',')))+')', list(measurements))
        db.execute(f'CREATE VIEW coverage AS SELECT DISTINCT {COVER} FROM d2')
        for name, key in [('d2', 'population, brood_year, age, stage, winter_ordinal, variable, statistic'),
                          ('coverage', 'population, brood_year, age, stage, winter_ordinal, variable')]:
            check(not db.execute(f'SELECT 1 FROM {name} GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1').fetchone(),
                  'duplicate key or inconsistent statistics coverage')
            db.execute(f'COPY (SELECT * FROM {name} ORDER BY {key}) TO ? (FORMAT PARQUET)', [str(out/f'{name}.parquet')])
        cast_windows = db.execute("SELECT DISTINCT window_start, window_end, region FROM d2 "
                                  "WHERE variable='sea_temperature_ctd' ORDER BY ALL").fetchall()
        (out/'coverage.md').write_text(report(db.execute('FROM coverage').fetchall(), events, cast_windows), encoding='utf-8')


def write_manifest(out, input_dirs):
    def hashes(folder):
        result = {}
        for path in folder.iterdir():
            with path.open('rb') as fp:
                result[path.name] = hashlib.file_digest(fp, 'sha256').hexdigest()
        return result

    # Bind the checkout containing this module, not the caller's working directory.
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parent).decode('ascii').strip()
    manifest = dict(code_commit=commit, inputs={label: hashes(path) for label, path in input_dirs.items()},
                    outputs=hashes(out))  # The manifest cannot hash itself.
    (out/'manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n', encoding='utf-8')


def build(raw, out, usgs_raw=None):
    check(not out.exists(), 'build requires a new output directory')
    records = verify_build_pins(raw)
    cohorts = paths(raw.glob('d1-*.csv'))
    out.mkdir()
    data, sources = inputs(raw, records, cohorts, out, usgs_raw)
    project(out, rows(cohorts, data, sources), data['casts'])
    input_dirs = {'raw': raw}
    if 'proxy' in data:
        input_dirs['usgs_raw'] = usgs_raw
    write_manifest(out, input_dirs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    acquire = sub.add_parser('fetch')
    acquire.add_argument('raw', type=Path)
    acquire.add_argument('--intake', type=Path, default=Path('data/intake'))
    sub.add_parser('fetch-usgs').add_argument('raw', type=Path)
    for cmd in ('build', 'refetch', 'refetch-usgs'):
        p = sub.add_parser(cmd)
        p.add_argument('raw', type=Path)
        p.add_argument('output', type=Path)
        if cmd == 'build':
            p.add_argument('--usgs-raw', type=Path, help='verified proxy pin directory (required for Kvichak)')
    args = parser.parse_args()
    if args.cmd == 'fetch':
        fetch(args.raw, args.intake)
    elif args.cmd == 'build':
        build(args.raw, args.output, args.usgs_raw)
    elif args.cmd == 'fetch-usgs':
        usgs.fetch_usgs(args.raw)
    elif args.cmd == 'refetch-usgs':
        usgs.refetch_usgs(args.raw, args.output)
    else:
        refetch(args.raw, args.output)


if __name__ == '__main__':
    main()