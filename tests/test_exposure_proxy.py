"""Invented proxy inputs: plentiful observations do not turn a tributary into the outlet."""

import io
import json
from datetime import date

import pytest

from cohort.exposure import NO_USGS, Observation, measure
from cohort.exposure_fetch import verify
from cohort.exposure_usgs import ASSUMPTION, NOTE, REGION, SITE, fetch_usgs, plan, refetch_usgs, usgs_inputs
from cohort.exposure_windows import Window, windows


def test_proxy_mean_and_max_of_daily_means_share_coverage_and_assumption():
    inc, lake, *_ = windows('ADF&G:Kvichak River', 2018, '0.1')
    w = Window(inc.stage, None, inc.region, date(2018,8,1), date(2018,8,5))
    a, b, c, d, e = w.days()
    data = {'proxy': {'flow': ({a:2, b:6, d:0, e:8}, {b}), 'water_temperature': ({c:3}, set())}}
    assert [(v,s,r,o,n) for v,s,r,o,n in measure(w, data)] == [
        ('flow', 'mean', REGION, Observation(4,.8,4,'proxy'), NOTE+'; provisional days: 1; '+ASSUMPTION),
        ('flow', 'max', REGION, Observation(8,.8,4,'proxy'), NOTE+'; provisional days: 1; '+ASSUMPTION),
        *[('water_temperature', s, REGION, Observation(3,.2,1,'proxy','proxy; less than 80% of window covered; value from observed days only'),
           NOTE+'; '+ASSUMPTION+'; partial window: max is over observed days only; mean may be biased if gaps cluster') for s in ('mean','max')]]
    data['proxy']['water_temperature'] = {}, set()
    assert list(measure(w, data))[-1][-2].value is None
    assert all(o == Observation(None,None,None,'not_applicable','freshwater age 0') and n is None
               for _,_,_,o,n in measure(lake, data))
    for key in ('ADF&G:Egegik District','ADF&G:Egegik River'):
        inc, *_ = windows(key, 2018, '0.1')
        assert all(s is None and o == Observation(None,0,0,'missing',NO_USGS) and n is None
                   for _,s,_,o,n in measure(inc, data))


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
                       unit_of_measure=unit, value=value, approval_status='Provisional')
            if different and phase == 'second' and p == '00010':
                row['approval_status'] = 'Approved'
            payload = dict(features=[{'properties': row}], links=[], numberReturned=1, timeStamp=phase)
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
    series, sources = usgs_inputs(raw)
    assert sources['flow'] == ('ft^3/s', 'USGS daily values 15300300', pins['usgs-00060-00003.json']['retrieved'])
    assert series['water_temperature'] == ({date(2016,2,29):1.5}, {date(2016,2,29)})