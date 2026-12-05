"""Offline source contracts. All captures here are invented."""

import json
import os
import struct
import subprocess
from datetime import date
from pathlib import Path
from urllib.parse import quote

import pytest

from cohort import recipe_evidence
from cohort.exposure import Observation, build, hydat_unit_check, inputs, measure
from cohort.exposure_fetch import GRID, HYDAT, STATION, canonical, sha
from cohort.exposure_sources import gauge, pink_cells, temperatures
from cohort.exposure_windows import Window, needed


def capture(raw, name, body, group, url='fixture:'):
    payload = body.encode() if isinstance(body, str) else body
    (raw/name).write_bytes(payload)
    dropped = ['timeStamp'] if group == 'hydat' else []
    return {name: dict(bytes=len(payload), sha256=sha(payload), group=group, url=url,
                       canonical_sha256=canonical(payload, dropped), dropped_root_fields=dropped,
                       retrieved='2030-04-01T00:00:00Z')}


def gauge_url(start, end):
    return f'{HYDAT}/items?f=json&STATION_NUMBER={STATION}&datetime={start}%2F{end}&sortby=DATE&limit=1000'


def page(rows, total, next_url=None):
    return json.dumps(dict(features=[{'properties': row} for row in rows], numberMatched=total,
                           links=[dict(rel='next', href=next_url)] if next_url else []))


def reading(day, discharge, discharge_symbol=None, level=1, level_symbol=None):
    return dict(DATE=day, STATION_NUMBER=STATION, DISCHARGE=discharge, DISCHARGE_SYMBOL_EN=discharge_symbol,
                LEVEL=level, LEVEL_SYMBOL_EN=level_symbol)


def gauge_metadata(raw):
    return {**capture(raw, 'hydat-collection.json', '{"description":"flow", "title":"daily"}', 'hydat_metadata'),
            **capture(raw, 'hydat-station.json', '{"properties":{"site":"A"}}', 'hydat_metadata')}


def test_gauge_flags_preserve_daily_values_and_belong_to_variable_and_window(tmp_path):
    url = gauge_url('2041-05-01', '2041-05-05')
    first = [reading('2041-05-01', 4, 'Partial Day'), reading('2041-05-02', 16, 'Estimated'),
             reading('2041-05-03', 0, 'Ice Conditions', 0, 'Partial Day')]
    last = [reading('2041-05-04', 4, 'B'), reading('2041-05-05', None, 'Estimated')]
    records = {**capture(tmp_path, 'hydat-2041-05-01-0000.json', page(first, 5, url+'&offset=3'), 'hydat', url),
               **capture(tmp_path, 'hydat-2041-05-01-0001.json', page(last, 5), 'hydat', url+'&offset=3')}
    w = Window('outmigration', None, 'chilko_outlet', date(2041,5,1), date(2041,5,5))
    data = gauge(tmp_path, records, set(w.days()))
    notes = 'unit not printed by source; HYDAT symbols: A=1; B=2; E=1'
    assert [(o, n) for _, _, _, o, n in measure(w, data)] == [
        (Observation(6, .8, 4, 'covered'), notes), (Observation(16, .8, 4, 'covered'), notes),
        (Observation(.8, 1, 5, 'covered'), 'unit not printed by source; HYDAT symbols: A=1')]
    short = Window('outmigration', None, w.region, date(2041,5,4), date(2041,5,4))
    assert [n for *_, n in measure(short, data)] == ['unit not printed by source; HYDAT symbols: B=1']*2 + ['unit not printed by source']


@pytest.mark.parametrize('missing', ['first', 'next', 'truncated', 'narrow-range'])
def test_build_refuses_incomplete_hydat_capture(tmp_path, missing, monkeypatch):
    raw = tmp_path/'raw'
    raw.mkdir()
    records = gauge_metadata(raw)
    records.update(capture(raw, 'd1-test.csv', 'stock,brood_year,age,age_basis\nPSC:7 Chilko,2018,0.1,European F.O\n', 'd1'))
    monkeypatch.setattr(recipe_evidence, 'LEGACY_D1', {records['d1-test.csv']['sha256']})
    url = gauge_url('2018-09-01', '2019-05-31')
    if missing == 'narrow-range':
        url = gauge_url('2018-09-01', '2019-05-30')
    if missing != 'first':
        records.update(capture(raw, 'hydat-2018-09-01-0000.json', page([reading('2018-09-01', 3)], 1 if missing == 'narrow-range' else 2,
                               url+'&offset=1' if missing == 'next' else None), 'hydat', url))
    (raw/'manifest.json').write_text(json.dumps(records), encoding='utf-8')
    with pytest.raises(ValueError, match='wrong HYDAT page locator' if missing == 'narrow-range' else 'HYDAT page'):
        build(raw, tmp_path/'out')


@pytest.mark.parametrize('name, metadata', [
    ('hydat-station.json', {'properties': {'flow_unit': 'arbitrary'}}),
    ('hydat-collection.json', {'title': 'Water level in metres', 'description': 'daily series'}),
    ('hydat-collection.json', {'title': 'Flow', 'description': 'Unit: m³/s'})])
def test_hydat_unit_check_stops_a_stale_unit_note(tmp_path, name, metadata):
    gauge_metadata(tmp_path)
    hydat_unit_check(tmp_path)
    (tmp_path/name).write_text(json.dumps(metadata), encoding='utf-8')
    with pytest.raises(ValueError, match='source-printed units'):
        hydat_unit_check(tmp_path)


def grid_capture(raw, *, z=0):
    records = {}
    for dim, values in [('time', ['2019-06-01T00:00:00Z']), ('latitude', ['56']),
                        ('longitude', ['-165', '-135'])]:
        records.update(capture(raw, f'sst-{dim}.csv', '\n'.join([dim, 'unit', *values]), 'sst_metadata'))
    meta = [('time','units','seconds since 1970-01-01T00:00:00Z'),('sst','units','degree_C'),
            ('sst','valid_min','-2'),('sst','valid_max','40'),('sst','_FillValue','-99')]
    records.update(capture(raw, 'sst-info.csv', ''.join(f'attribute,{v},{k},,{t}\n' for v,k,t in meta), 'sst_metadata'))
    def pack(code, value):
        return struct.pack('>II'+code, 1, 1, value)
    descriptor = (b'Float32 sst[time = 1][zlev = 1][latitude = 1][longitude = 1];\n'
                  b'Float64 time[time = 1]; Float32 zlev[zlev = 1]; Float32 latitude[latitude = 1]; Float32 longitude[longitude = 1];\n')
    body = pack('f', 6.5)+pack('d',1559347200)+pack('f',z)+pack('f',56)+pack('f',-135)
    url = GRID+'.dods?'+quote('sst[0:1:0][0][0:1:0][1:1:1]')
    records.update(capture(raw, 'sst-bc_seak_shelf-2019-06-01.dods', descriptor+b'Data:\n'+body, 'sst', url))
    return records


def test_temperatures_binds_subset_locator_and_returned_grid(tmp_path):
    days = needed([('PSC:7 Chilko', 2018, '0.1')])
    records = grid_capture(tmp_path)
    assert temperatures(tmp_path, records, days) == {'bc_seak_shelf': {date(2019,6,1): 6.5}}
    name = 'sst-bc_seak_shelf-2019-06-01.dods'
    with pytest.raises(ValueError, match='subset locator'):
        temperatures(tmp_path, {**records, name:{**records[name], 'url': GRID}}, days)
    with pytest.raises(ValueError, match='grid coordinates'):
        temperatures(tmp_path, grid_capture(tmp_path, z=12), days)


def pdf_pages(monkeypatch, pdf, *, unit_line=46):
    first = ['stub']*55
    first[unit_line-1] = 'reported in millions of fish (Table 1)'
    second = ['Table 1. Total abundance of pink, chum, and sockeye salmon', 'Asia North America Total',
              'Year Pink Chum Sockeye Pink Chum Sockeye Pink Chum Sockeye Total',
              *[f'{y} 1 2 3 4 5 6 00{y}.120 8 9 10' for y in range(2016,2021)], 'Table 2. Ignore']
    original = subprocess.check_output
    def pdftotext(args, **kwargs):
        if args[0] != 'pdftotext':
            return original(args, **kwargs)
        n = args[3]
        assert args == ['pdftotext', '-layout', '-f', n, '-l', n, str(pdf), '-']
        return '\n'.join({'1':first, '2':second}[n]).encode()
    monkeypatch.setattr('subprocess.check_output', pdftotext)


def test_pink_cells_preserve_printed_precision_and_empty_unit(tmp_path, monkeypatch):
    pdf, out = tmp_path/'pink.pdf', tmp_path/'cells.csv'
    pdf_pages(monkeypatch, pdf)
    assert pink_cells(pdf, out)[2017] == '002017.120'
    assert out.read_bytes().splitlines()[2] == b'TR17-article:2:2017:Total/Pink,2017,002017.120,'
    pdf_pages(monkeypatch, pdf, unit_line=50)
    with pytest.raises(ValueError, match='unit locator'):
        pink_cells(pdf, tmp_path/'changed.csv')


def source_capture(raw):
    page_name = 'hydat-2018-09-01-0000.json'
    url = gauge_url('2018-09-01', '2019-05-31')
    ctd = ('station_event_id,cruise_name,event_date,latitude_start_decdeg,longitude_start_decdeg,'
           'sampling_depth_meters,sea_water_temperature_degC\na,Winter 2020,2020-01-01T00:00:00Z,57,-150,6,7.5\n')
    return {**gauge_metadata(raw), **grid_capture(raw),
               **capture(raw, page_name, page([reading('2018-12-01', 37)], 1), 'hydat', url),
               **capture(raw, 'pdo.dat', 'PDO\nYear Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec\n2020 2\n', 'pdo'),
               **capture(raw, 'npgo.txt', '# Last update 01-Jan-2041\n# PRELIMINARY: Values after Dec-2039 are preliminary\n2020 1 -3\n', 'npgo'),
               **capture(raw, 'ctd.csv', ctd, 'ctd'), **capture(raw, 'pink.pdf', 'synthetic PDF boundary', 'pink')}


def test_inputs_bind_values_to_their_source_versions(tmp_path, monkeypatch):
    raw, out = tmp_path/'raw', tmp_path/'output'
    raw.mkdir()
    out.mkdir()
    records = source_capture(raw)
    pdf_pages(monkeypatch, raw/'pink.pdf')
    data, sources = inputs(raw, records, [('PSC:7 Chilko',2018,'0.1')], out)
    assert data['discharge'][date(2018,12,1)] == 37
    assert data['pdo'][date(2020,1,1)] == 2 and data['npgo'][date(2020,1,1)] == -3
    assert data['casts'][0].temperature == 7.5 and data['pink_abundance'][2016] == '002016.120'
    assert data['sst']['bc_seak_shelf'][date(2019,6,1)] == 6.5
    assert sources['pdo'][2] == 'sha256:'+records['pdo.dat']['sha256']
    assert sources['npgo'][2] == 'Last update 01-Jan-2041; sha256:'+records['npgo.txt']['sha256']
    assert sources['sea_temperature_ctd'][2] == 'v4; sha256:'+records['ctd.csv']['sha256']
    assert sources['discharge'] == sources['water_level']
    assert 'retrieved 2030-04-01; canonical sha256:' in sources['discharge'][2]


def test_build_manifest_pins_inputs_receipt_outputs_and_commit(tmp_path, monkeypatch):
    raw = tmp_path/'raw'
    raw.mkdir()
    records = source_capture(raw)
    records.update(capture(raw, 'd1-test.csv', 'stock,brood_year,age,age_basis\nPSC:7 Chilko,2018,0.1,European F.O\n', 'd1'))
    monkeypatch.setattr(recipe_evidence, 'LEGACY_D1', {records['d1-test.csv']['sha256']})
    (raw/'manifest.json').write_text(json.dumps(records), encoding='utf-8')
    receipt = {'files': [{'file': 'ctd.csv', 'match': False}]}
    (raw/'refetch.json').write_text(json.dumps(receipt), encoding='utf-8')
    with pytest.raises(ValueError, match='recorded re-fetch mismatch: ctd.csv'):
        build(raw, tmp_path/'out')
    receipt['files'][0]['match'] = True
    (raw/'refetch.json').write_text(json.dumps(receipt), encoding='utf-8')
    pdf_pages(monkeypatch, raw/'pink.pdf')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD']).decode().strip()
    monkeypatch.chdir(tmp_path)  # Code provenance does not depend on the invocation directory.
    for out in (tmp_path/'a', tmp_path/'b'):
        build(raw, out)
        outputs = ['d2.parquet', 'coverage.parquet', 'coverage.md', 'pink_cells.csv']
        assert json.loads((out/'manifest.json').read_bytes()) == {
            'code_commit': commit, 'inputs': {'raw': {p.name:sha(p.read_bytes()) for p in raw.iterdir()}},
            'outputs': {name:sha((out/name).read_bytes()) for name in outputs}}
    assert (tmp_path/'a/manifest.json').read_bytes() == (tmp_path/'b/manifest.json').read_bytes()


@pytest.mark.skipif(not os.environ.get('COHORT_EXPOSURE_RAW'), reason='optional pinned exposure inputs not configured')
def test_local_exposure_rebuild_is_byte_identical(tmp_path):
    raw = Path(os.environ['COHORT_EXPOSURE_RAW'])
    usgs = Path(os.environ.get('COHORT_USGS_RAW', raw.parent/'raw-usgs'))
    a, b = tmp_path/'first', tmp_path/'second'
    for out in (a,b):
        build(raw, out, usgs)
    assert {p.name for p in a.iterdir()} == {p.name for p in b.iterdir()} == {
        'd2.parquet', 'coverage.parquet', 'coverage.md', 'pink_cells.csv', 'manifest.json'}
    manifest = json.loads((a/'manifest.json').read_bytes())
    assert manifest['inputs']['usgs_raw'] == {p.name:sha(p.read_bytes()) for p in usgs.iterdir()}
    for p in a.iterdir():
        assert p.read_bytes() == (b/p.name).read_bytes()