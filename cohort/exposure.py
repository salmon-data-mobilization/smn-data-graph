"""D2 stage-window exposures. Fetch once; build offline from verified pins."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean

import duckdb

from cohort.exposure_fetch import SST, STATION, check, fetch, refetch, series_hash, verify
from cohort.exposure_sources import casts, gauge, monthly, pink_cells, temperatures
from cohort.exposure_windows import needed, paths, windows

NO_USGS = "no USGS daily series at the population's outlet in window (targets §6)"
NO_PINK = 'no printed total abundance found (targets §6)'
PINK_NOTE = 'unit from article text; Table 1 prints none (p.1, layout lines 46-49)'
STATUSES = ('covered', 'partial', 'missing', 'not_applicable', 'point_sample')
FIELDS = ('population VARCHAR, brood_year INTEGER, age VARCHAR, stage VARCHAR, winter_ordinal INTEGER, '
          'window_start DATE, window_end DATE, region VARCHAR, variable VARCHAR, statistic VARCHAR, '
          'value DOUBLE, unit VARCHAR, source VARCHAR, source_version VARCHAR, coverage_fraction DOUBLE, '
          'n_obs INTEGER, status VARCHAR, reason VARCHAR, note VARCHAR')
COVER = 'population, brood_year, age, stage, winter_ordinal, variable, coverage_fraction, n_obs, status, reason'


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
    if fraction < 0.8:
        return Observation(None, fraction, n, 'partial', 'less than 80% of window covered')
    return Observation({'mean': fmean, 'max': max}[statistic](values), fraction, n, 'covered')


def point_sample(points, w):
    samples = [(d, v) for d, v in points if w.start <= d <= w.end]
    if not samples:
        return Observation(None, 0, 0, 'missing', 'no qualifying CTD cast in box and window')
    fraction = len({d for d, _ in samples})/((w.end - w.start).days+1)
    return Observation(fmean(v for _, v in samples), fraction, len(samples), 'point_sample')


def measure(w, data):
    """Yield variable, statistic, region, summary and optional source note."""
    days = list(w.days())
    empty = Observation(None, None, None, 'not_applicable', 'freshwater age 0')
    if w.region == 'chilko_outlet':
        for variable, statistic in [('discharge', 'mean'), ('discharge', 'max'), ('water_level', 'mean')]:
            result = continuous(data[variable], days, statistic) if days else empty
            yield variable, statistic, w.region, result, 'unit not printed by source'
    elif w.region == 'bristol_bay_freshwater':
        for variable in ('flow', 'water_temperature'):
            yield variable, None, w.region, Observation(None, 0, 0, 'missing', NO_USGS) if days else empty, None
    else:
        months = [d for d in days if d.day == 1]
        yield 'sst', 'mean', w.region, continuous(data['sst'][w.region], days, 'mean'), None
        for variable in ('pdo', 'npgo'):
            note = None
            if variable == 'npgo' and months[-1] > data['npgo_final_month']:
                note = 'includes preliminary NPGO months (source header)'
            yield variable, 'mean', 'north_pacific', continuous(data[variable], months, 'mean'), note
        if w.stage in ('ocean_winter', 'return_migration'):
            token = data['pink_abundance'].get(w.end.year)
            result = Observation(float(token), 1, 1, 'covered') if token is not None else Observation(None, 0, 0, 'missing', NO_PINK)
            yield 'pink_abundance', 'annual_value', 'north_pacific', result, PINK_NOTE
        if w.stage == 'ocean_winter' and w.end.year in (2019, 2020, 2022):
            yield 'sea_temperature_ctd', 'mean_of_cast_means', w.region, point_sample(data['casts'], w), None


def hydat_unit_check(raw):
    """Do not carry forward the 'not printed' note if unit metadata appears."""
    collection = json.loads((raw/'hydat-collection.json').read_bytes())
    station = json.loads((raw/'hydat-station.json').read_bytes())['properties']
    metadata = json.dumps([collection['description'], collection['title'], station], ensure_ascii=False)
    check(not re.search(r'\bunits?\s*[:=]|_unit|m[³3]/s|cubic met|\bmet(?:er|re)s?\b', metadata, re.I),
          'inspect updated HYDAT metadata for source-printed units')


def inputs(raw, records, cohorts, output):
    hydat_unit_check(raw)
    discharge, level = gauge(raw, records)
    pdo, npgo, update, cutoff = monthly((raw/'pdo.dat').read_text(encoding='utf-8'), (raw/'npgo.txt').read_text(encoding='utf-8'))
    with (raw/'ctd.csv').open(newline='', encoding='utf-8-sig') as fp:
        points, cast_counts = casts(csv.DictReader(fp))
    data = dict(discharge=discharge, water_level=level, pdo=pdo, npgo=npgo, npgo_final_month=cutoff,
                casts=points, sst=temperatures(raw, records, needed(cohorts)), pink_abundance=pink_cells(raw/'pink.pdf', output/'pink_cells.csv'))
    def pin(name):
        return 'sha256:' + records[name]['sha256']
    # A canonical series pin binds every page, in stable filename order.
    retrieved = max(r['retrieved'][:10] for r in records.values() if r['group'] == 'hydat')
    gauge_version = f'api.weather.gc.ca hydrometric-daily-mean; retrieved {retrieved}; canonical sha256:{series_hash(records, "hydat")}'
    wsc = (None, f'HYDAT {STATION} hydrometric-daily-mean', gauge_version)
    usgs = (None, 'USGS daily values', None)
    sources = dict(discharge=wsc, water_level=wsc, flow=usgs, water_temperature=usgs,
                   pdo=('index', 'NCEI ERSST v5 PDO', pin('pdo.dat')), npgo=('index', 'NPGO monthly', update+'; '+pin('npgo.txt')),
                   sst=('°C', SST, 'OISST v2.1; sha256:'+series_hash(records, 'sst')),
                   pink_abundance=('millions of fish', 'TR17-article Table 1 Total/Pink', pin('pink.pdf')),
                   sea_temperature_ctd=('°C', 'IYS Integrated CTD', 'v4; '+pin('ctd.csv')))
    return data, sources, cast_counts


def rows(cohorts, data, sources):
    for stock, year, age in cohorts:
        for w in windows(stock, year, age):
            for variable, statistic, region, result, note in measure(w, data):
                unit, source, version = sources[variable]
                yield (stock, year, age, w.stage, w.ordinal, w.start, w.end, region, variable, statistic,
                       result.value, unit, source, version, result.fraction, result.n, result.status, result.reason, note)


def report(coverage, cast_counts):
    groups, reasons = defaultdict(Counter), defaultdict(set)
    for pop, year, _, stage, _, _, _, _, status, reason in coverage:
        groups[pop, year, stage][status] += 1
        if reason:
            reasons[pop, year, stage].add(reason)
    lines = ['# D2 coverage', '', 'Counts are age paths × winter ordinals × variables; shared statistics count once.', '',
             '| Population | Brood | Stage | ' + ' | '.join(STATUSES) + ' | Reasons |', '|'+'---|'*9]
    for key, counts in sorted(groups.items()):
        cells = [*key, *(counts[s] for s in STATUSES), '; '.join(sorted(reasons[key]))]
        lines.append('| '+' | '.join(map(str,cells))+' |')
    lines += ['', '## Bristol Bay freshwater', '', 'Available, not used: tributary gauge.', '',
              '- Iliamna R (15300300): available, not used: tributary gauge',
              '- Chulitna R (15298040): available, not used: tributary gauge',
              '- Bear C (15300100): available, not used: tributary gauge',
              '- Upper Talarik C (15300250): available, not used: tributary gauge', '',
              '## IYS cast inventory', '', 'Distinct profile events before the upper-layer validity test. '
              'Events without profile rows are not casts in this inventory.', '',
              '| Expedition winter | In box, in window | Outside box, in window | In box, outside window | Outside both |',
              '|---|---:|---:|---:|---:|']
    for yr in sorted({y for y, _, _ in cast_counts}):
        counts = [cast_counts[yr,b,t] for b,t in ((True,True), (False,True), (True,False), (False,False))]
        lines.append('| '+' | '.join(map(str, [yr, *counts]))+' |')
    return '\n'.join(lines)+'\n'


def project(out, measurements, cast_counts):
    with duckdb.connect(':memory:', config={'threads':'1'}) as db:
        db.execute('CREATE TABLE d2 (' + FIELDS + ')')
        db.executemany('INSERT INTO d2 VALUES ('+','.join('?'*len(FIELDS.split(',')))+')', list(measurements))
        db.execute(f'CREATE VIEW coverage AS SELECT DISTINCT {COVER} FROM d2')
        for name, key in [('d2', 'population, brood_year, age, stage, winter_ordinal, variable, statistic'),
                          ('coverage', 'population, brood_year, age, stage, winter_ordinal, variable')]:
            check(not db.execute(f'SELECT 1 FROM {name} GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1').fetchone(),
                  'duplicate key or inconsistent statistics coverage')
            db.execute(f'COPY (SELECT * FROM {name} ORDER BY {key}) TO ? (FORMAT PARQUET)', [str(out/f'{name}.parquet')])
        (out/'coverage.md').write_text(report(db.execute('FROM coverage').fetchall(), cast_counts), encoding='utf-8')


def build(raw, out):
    check(not out.exists(), 'build requires a new output directory')
    records = verify(raw)
    cohorts = paths(raw.glob('d1-*.csv'))
    out.mkdir()
    data, sources, counts = inputs(raw, records, cohorts, out)
    project(out, rows(cohorts, data, sources), counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    acquire = sub.add_parser('fetch')
    acquire.add_argument('raw', type=Path)
    acquire.add_argument('--intake', type=Path, default=Path('data/intake'))
    for cmd in ('build', 'refetch'):
        p = sub.add_parser(cmd)
        p.add_argument('raw', type=Path)
        p.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.cmd == 'fetch':
        fetch(args.raw, args.intake)
    elif args.cmd == 'build':
        build(args.raw, args.output)
    else:
        refetch(args.raw, args.output)


if __name__ == '__main__':
    main()