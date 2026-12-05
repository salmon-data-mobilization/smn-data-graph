"""Invented tokens, profiles, grids and daily series; no local-data outcomes."""

import json
import hashlib
import math
import struct
from collections import Counter
from datetime import date

import duckdb
import pytest

from cohort.exposure import NO_USGS, Observation, continuous, measure, point_sample, project
from cohort.exposure_fetch import canonical, sha, verify
from cohort.exposure_sources import casts, daily_box, dap_grid, monthly, pink_table
from cohort.exposure_windows import Window, paths, windows
from cohort import recipe_evidence


def test_age_paths_window_grain(tmp_path, monkeypatch):
    p = tmp_path/'paths.csv'
    p.write_text('stock,brood_year,age,age_basis\nX,2016,41,Gilbert-Rich\nX,2016,0.3,European F.O\n'
                 'Y,2016,0.3,European F.O\nX,2016,3,years rearing in freshwater\nX,2014,51,Gilbert-Rich\n')
    with pytest.raises(ValueError, match='pinned legacy D1'):
        paths([p])
    monkeypatch.setattr(recipe_evidence, 'LEGACY_D1', {hashlib.sha256(p.read_bytes()).hexdigest()})
    assert paths([p]) == [('X', 2016, '0.3'), ('Y', 2016, '0.3')]
    fresh, lake, out, summer, first, second, adult = windows('PSC:7 Chilko', 2043, '0.2')
    assert (fresh.start, fresh.end) == (date(2043,9,1), date(2044,4,30))
    assert (lake.start, lake.end) == (None,None)
    empty = list(measure(lake, {}))
    assert [(v,s) for v,s,*_ in empty] == [('discharge','mean'), ('discharge','max'), ('water_level','mean')]
    assert all(obs == Observation(None,None,None,'not_applicable','freshwater age 0') for _,_,_,obs,_ in empty)
    assert (out.start, summer.start) == (date(2044,4,1), date(2044,6,1))
    assert (first.end, second.ordinal, adult.end) == (date(2045,4,30), 2, date(2046,8,31))
    inc, lake, *_ = windows('ADF&G:Egegik District', 2043, '1.2')
    assert (inc.start, lake.end) == (date(2043,8,1), date(2045,4,30))
    assert all(stat is None and obs == Observation(None,0,0,'missing',NO_USGS) for _,stat,_,obs,_ in measure(inc, {}))


def test_continuous_equal_periods():
    series = {0:4, 1:None, 2:8, 3:0, 4:12}
    assert continuous(series, range(5), 'mean') == Observation(6, .8, 4, 'covered')
    assert continuous(series, range(5), 'max').value == 12
    partial = continuous(series, range(6), 'mean')
    assert partial == Observation(6,4/6,4,'partial','less than 80% of window covered; value from observed days only')
    assert continuous(series, [8,9], 'mean') == Observation(None,0,0,'missing','no valid observations in window')


def test_partial_window_preserves_flags_and_warns_for_observed_mean_and_max():
    w = Window('outmigration', None, 'chilko_outlet', date(2041,1,1), date(2041,1,5))
    data = {'discharge': {w.start: 0, w.end: 8}, 'water_level': {},
            'hydat_symbols': {'discharge': {w.end:'E'}, 'water_level': {}}}
    low = 'less than 80% of window covered; value from observed days only'
    note = ('unit not printed by source; HYDAT symbols: E=1; partial window: max is over observed days only; '
            'mean may be biased if gaps cluster')
    mean, maximum, empty = measure(w, data)
    assert mean[-2:] == (Observation(4,.4,2,'partial',low), note)
    assert maximum[-2:] == (Observation(8,.4,2,'partial',low), note)
    assert empty[-2].value is None and empty[-2].n == 0


def test_monthly_and_preliminary():
    p, n, update, cutoff = monthly('Index:\nYear Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec\n2040 0 99.99 -1\n',
        '# Last update 01-Jan-2041 by Mr Test\n# PRELIMINARY: Values after Dec-2039 are preliminary\n2040.0 1.0 -0.25e0\n')
    assert p == {date(2040,1,1):0., date(2040,2,1):None, date(2040,3,1):-1.}
    assert n == {date(2040,1,1):-.25} and update == 'Last update 01-Jan-2041'
    winter = next(w for w in windows('PSC:7 Chilko', 2038, '0.1') if w.stage == 'ocean_winter')
    data = dict(sst={'goa_winter':{}}, npgo=n, pdo=p, npgo_final_month=cutoff, pink_abundance={2040:'001.20'})
    summaries = {v:(obs, note) for v,_,_,obs,note in measure(winter, data)}
    assert summaries['pink_abundance'][0] == Observation(1.2,1,1,'covered')
    assert summaries['npgo'] == (Observation(-.25,.2,1,'partial','less than 80% of window covered; value from observed days only'),
        'includes preliminary NPGO months (source header); partial window: max is over observed days only; mean may be biased if gaps cluster')


def test_sst_xdr_and_equal_days():
    descriptor = ('Float32 sst[time = 2][zlev = 1][latitude = 2][longitude = 2];\n'
                  'Float64 time[time = 2]; Float32 zlev[zlev = 1]; Float32 latitude[latitude = 2]; Float32 longitude[longitude = 2];\n')
    def pack(code, values):
        return struct.pack('>II'+code*len(values), len(values), len(values), *values)
    blob = (descriptor.encode() + b'Data:\n' + pack('f', [0,0,6,-99, 12,-99,-99,-99]) +
            pack('d',[0,86400])+pack('f',[0])+pack('f',[0,60])+pack('f',[1,2]))
    cells, (_,_,lat,lon) = dap_grid(blob)
    series = {i:daily_box(cells[i*4:i*4+4], lat, lon, -5, 40, -99) for i in range(2)}
    # Latitude weights 1 and 1/2; second day has just one valid cell.
    assert math.isclose(continuous(series, range(2),'mean').value, ((3/2.5)+12)/2)
    assert daily_box([-99]*4, lat, lon, -5, 40, -99) is None
    with pytest.raises(ValueError):
        dap_grid(blob+b'extra')


def test_ctd_casts_not_depth_rows_or_distinct_days(tmp_path):
    def row(k,depth,temp,lat=50,month=2):
        return dict(station_event_id=k, cruise_name='Winter 2022', event_date=f'2022-{month:02}-02T12:00:00Z',
                    latitude_start_decdeg=lat, longitude_start_decdeg=-140, sampling_depth_meters=depth, sea_water_temperature_degC=temp)
    events = casts([row('a',0,0), row('a',10,10), row('a',11,90), row('b',3,15), row('c',0,2,lat=45),
                    row('d',1,3,month=5), row('e',2,'NA'), row('e',20,12), row('f',11,99,month=5)])
    winter = next(w for w in windows('PSC:7 Chilko',2020,'0.1') if w.ordinal == 1)
    series = dict(casts=events, sst={'goa_winter':{}}, npgo={}, pdo={}, npgo_final_month=winter.end, pink_abundance={})
    *_, obs, note = list(measure(winter, series))[-1]
    assert obs == Observation(10,1/len(list(winter.days())),2,'point_sample')
    assert note == 'casts without 0-10 m value: 1'
    assert point_sample([r for r in events if r.event_id == 'a'], winter)[1] is None
    assert point_sample([r for r in events if r.event_id == 'e'], winter) == (
        Observation(None,0,0,'missing','no qualifying CTD cast in box and window'), note)

    # Move the row to May only. The inventory must not independently assume Dec–Apr.
    may = Window(winter.stage, 1, winter.region, date(2022,5,1), date(2022,5,31))
    var, stat, region, obs, note = list(measure(may, series))[-1]
    assert (obs, note) == (Observation(3,1/31,1,'point_sample'), 'casts without 0-10 m value: 1')
    project(tmp_path, [(stock, 2020, '0.1', may.stage, 1, may.start, may.end, region, var, stat, obs.value,
                        '°C','CTD','test',obs.fraction,obs.n,obs.status,obs.reason,note) for stock in ('X','Y')], events)
    report = (tmp_path/'coverage.md').read_text(encoding='utf-8')
    assert '| 2022-05-01 | 2022-05-31 | goa_winter | 2 | 0 | 3 | 1 |' in report
    assert 'Distinct in-box, in-window casts without 0-10 m value: 1' in report


def test_pink_column_tokens():
    lines = ['Table 1. Total abundance of pink, chum, and sockeye salmon', 'Asia North America Total',
             'Year Pink Chum Sockeye Pink Chum Sockeye Pink Chum Sockeye Total']
    text = '\n'.join(lines+[f'{y} 10 20 30 40 50 60 007.50 80 90 99' for y in range(2016,2021)]+['Table 2. Ignore'])
    assert set(pink_table(text).values()) == {'007.50'}
    with pytest.raises(ValueError):
        pink_table(text.replace('Sockeye Total','Pink Total'))


def test_pin_verification(tmp_path):
    data = b'{"features":[{"timeStamp":1}],"timeStamp":2}'
    dropped = ['timeStamp']
    digest = canonical(data,dropped)
    assert canonical(data.replace(b':2',b':9'),dropped) == digest
    assert canonical(data.replace(b':1',b':9'),dropped) != digest
    record = dict(bytes=len(data), sha256=sha(data), canonical_sha256=digest, dropped_root_fields=dropped)
    (tmp_path/'body').write_bytes(data)
    (tmp_path/'manifest.json').write_text(json.dumps({'body':record}))
    assert verify(tmp_path) == {'body':record}
    (tmp_path/'body').write_bytes(data.replace(b':2',b':9'))
    with pytest.raises(ValueError, match='pin mismatch'):
        verify(tmp_path)


def test_parquet_grains_and_determinism(tmp_path):
    prefix = ('X',2040,'1.2','outmigration',None,date(2042,4,1),date(2042,5,31),'test','discharge')
    suffix = ('unit','source','version',1.,61,'covered',None,None)
    rows = [(*prefix, stat, value, *suffix) for stat,value in (('max',9.),('mean',6.))]
    for name, order in [('a', rows),('b',rows[::-1])]:
        out = tmp_path/name
        out.mkdir()
        project(out, order, Counter())
    for p in (tmp_path/'a').iterdir():
        assert p.read_bytes() == (tmp_path/'b'/p.name).read_bytes()
    with duckdb.connect() as db:
        assert db.execute('FROM read_parquet(?)', [str(tmp_path/'a/coverage.parquet')]).fetchall() == [
            ('X',2040,'1.2','outmigration',None,'discharge',1.,61,'covered',None)]