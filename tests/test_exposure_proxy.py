"""Invented proxy inputs: plentiful observations do not turn a tributary into the outlet."""

import io
import json
from datetime import date

import pytest

from cohort import recipe_evidence
from cohort.exposure import NO_USGS, Observation, build, measure
from cohort.exposure_fetch import sha, verify
from cohort.exposure_usgs import ASSUMPTION, NOTE, REGION, SITE, DailySeries, fetch_usgs, plan, refetch_usgs, usgs_inputs
from cohort.exposure_windows import Window, windows


def test_proxy_mean_and_max_of_daily_means_share_coverage_and_assumption():
    inc, lake, *_ = windows('ADF&G:Kvichak River', 2018, '0.1')
    w = Window(inc.stage, None, inc.region, date(2018,8,1), date(2018,8,5))
    a, b, c, d, e = w.days()
    flow = DailySeries({a:2, b:6, d:0, e:8}, {b}, {a:{'ICE','ESTIMATED'}, d:{'ESTIMATED'}, date(2018,9,1):{'ICE'}})
    data = {'proxy': {'flow': flow, 'water_temperature': DailySeries({c:3}, set(), {})}}
    flow_note = NOTE+'; provisional days: 1; USGS qualifiers: ESTIMATED=2; ICE=1; '+ASSUMPTION
    assert [(v,s,r,o,n) for v,s,r,o,n in measure(w, data)] == [
        ('flow', 'mean', REGION, Observation(4,.8,4,'proxy'), flow_note),
        ('flow', 'max', REGION, Observation(8,.8,4,'proxy'), flow_note),
        *[('water_temperature', s, REGION, Observation(3,.2,1,'proxy','proxy; less than 80% of window covered; value from observed days only'),
           NOTE+'; '+ASSUMPTION+'; partial window: max is over observed days only; mean may be biased if gaps cluster') for s in ('mean','max')]]
    data['proxy']['water_temperature'] = DailySeries({c:None}, set(), {})
    missing = Observation(None, 0, 0, 'missing', 'proxy source has no valid observations in window')
    assert list(measure(w, data))[-2:] == [
        ('water_temperature', s, REGION, missing, NOTE+'; '+ASSUMPTION) for s in ('mean', 'max')]
    assert all(o == Observation(None,None,None,'not_applicable','freshwater age 0') and n is None
               for _,_,_,o,n in measure(lake, data))
    for key in ('ADF&G:Egegik District','ADF&G:Egegik River'):
        inc, *_ = windows(key, 2018, '0.1')
        assert all(s is None and o == Observation(None,0,0,'missing',NO_USGS) and n is None
                   for _,s,_,o,n in measure(inc, data))


def kvichak_raw(raw, brood, age, monkeypatch):
    raw.mkdir()
    body = f'stock,brood_year,age,age_basis\nADF&G:Kvichak River,{brood},{age},European F.O\n'.encode()
    (raw/'d1-test.csv').write_bytes(body)
    record = dict(bytes=len(body), sha256=sha(body), canonical_sha256=sha(body), dropped_root_fields=[])
    monkeypatch.setattr(recipe_evidence, 'LEGACY_D1', {sha(body)})
    (raw/'manifest.json').write_text(json.dumps({'d1-test.csv': record}), encoding='utf-8')
    return raw


def test_build_rejects_kvichak_rearing_past_fetch_range(tmp_path, monkeypatch):
    raw = kvichak_raw(tmp_path/'raw', 2019, '3.1', monkeypatch)  # Smolt year 2023; request ends 2022.
    with pytest.raises(ValueError, match='window outside pinned USGS range'):
        build(raw, tmp_path/'out', tmp_path/'usgs')


@pytest.mark.parametrize('different', [False, True])
def test_proxy_pin_refetch_and_independent_route(tmp_path, monkeypatch, different):
    # Substitute the HTTP transport only. Capture/verify/decode and the two request formats are real.
    phase = 'original'
    requests = {url:p for p, _, url in plan()}
    legacy = ('https://waterservices.usgs.gov/nwis/dv/?format=json&sites=15300300&startDT=2016-02-29'
              '&endDT=2016-02-29&parameterCd=00060&statCd=00003')
    def respond(url, timeout):
        if url == legacy:
            sample = {'value':'13.000', 'dateTime':'2016-02-29T00:00:00.000'}
            payload = {'value':{'timeSeries':[{'name':'USGS:15300300:00060:00003', 'values':[{'value':[sample]}]}]}}
        else:
            p = requests[url]
            unit, value = ('ft^3/s','13') if p == '00060' else ('degC','1.5')
            row = dict(monitoring_location_id=SITE, parameter_code=p, statistic_id='00003', time='2016-02-29',
                       unit_of_measure=unit, value=value, approval_status='Provisional', qualifier=['ESTIMATED'])
            if different and phase == 'second' and p == '00010':
                row['approval_status'] = 'Approved'
            gap = dict(row, time='2016-03-01', value=None, qualifier=['ICE'])
            payload = dict(features=[{'properties': row}, {'properties': gap}], links=[], numberReturned=2, timeStamp=phase)
        response = io.BytesIO(json.dumps(payload).encode())
        response.headers = {}
        return response
    monkeypatch.setattr('cohort.exposure_fetch.urlopen', respond)
    raw = tmp_path/'raw'
    fetch_usgs(raw)
    pins = verify(raw)
    phase = 'second'
    if different:
        with pytest.raises(ValueError, match='mismatch'):
            refetch_usgs(raw, tmp_path/'second')
    else:
        refetch_usgs(raw, tmp_path/'second')
    receipt = json.loads((raw/'refetch.json').read_bytes())
    assert {item['parameter']:item['match'] for item in receipt['files']} == {'00060':True, '00010':not different}
    assert receipt['value_check'] == dict(route='waterservices.usgs.gov/nwis/dv', date='2016-02-29', parameter='00060',
                                          api_value='13', route_value='13.000', match=True)
    if different:
        with pytest.raises(ValueError, match='recorded re-fetch mismatch: usgs-00010-00003.json'):
            build(kvichak_raw(tmp_path/'main', 2018, '0.1', monkeypatch), tmp_path/'out', raw)
        return
    leap = date(2016,2,29)
    series, sources = usgs_inputs(raw, {leap})
    assert sources['flow'] == ('ft^3/s', 'USGS daily values 15300300', pins['usgs-00060-00003.json']['retrieved'])
    assert series['water_temperature'] == DailySeries({leap:1.5, date(2016,3,1):None}, {leap}, {leap:{'ESTIMATED'}})