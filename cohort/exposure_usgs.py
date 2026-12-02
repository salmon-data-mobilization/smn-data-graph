"""Pinned OGC daily means for the explicitly assumed Kvichak stand-in."""

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from cohort.exposure_fetch import Capture, check, verify, verify_build_pins
from cohort.exposure_sources import finite, unique

SITE = 'USGS-15300300'
REGION = 'USGS 15300300 Iliamna R nr Pedro Bay (proxy for Kvichak)'
SOURCE = 'USGS daily values 15300300'
NOTE = ('ASSUMPTION A1-kvichak-iliamna-proxy: tributary inflow gauge used as a stand-in; '
        'not conditions at spawning sites, lake or outlet')
# Duplicates assumptions.csv; checking these texts for drift is a next-round follow-up.
ASSUMPTION = ('Kvichak freshwater exposure (incubation, lake rearing, outmigration) is indexed by USGS 15300300 '
              'Iliamna River near Pedro Bay: an inflow tributary at the northeast end of Iliamna Lake, about 125 km '
              'from the Kvichak outlet at Igiugig. It is assumed to track year-to-year variation in basin flow and '
              'water temperature. It does not measure conditions at spawning sites, in Iliamna Lake or at the outlet, '
              'and its absolute values are not what the fish met. It is weakest for outmigration, which follows lake-outlet temperature.')
PARAMETERS = {'00060': ('flow', 'ft^3/s'), '00010': ('water_temperature', 'degC')}
DAILY = 'https://api.waterdata.usgs.gov/ogcapi/v1/collections/daily/items?'
LEGACY = 'waterservices.usgs.gov/nwis/dv'
START, END = date(2015, 1, 1), date(2022, 12, 31)


@dataclass
class DailySeries:
    values: dict[date, float | None]
    provisional: set[date]
    qualifiers: dict[date, frozenset[str]]


def plan():
    # One unique daily value per series/date: the limit exceeds the entire calendar span.
    for p in PARAMETERS:
        url = DAILY + urlencode(dict(f='json', monitoring_location_id=SITE, parameter_code=p, statistic_id='00003',
                                     datetime=f'{START}/{END}', sortby='time', limit=10000, skipGeometry='true'))
        yield p, f'usgs-{p}-00003.json', url


def fetch_usgs(raw):
    cap = Capture(raw)
    for _, name, url in plan():
        cap.get(name, url, 'usgs', True)
    cap.finish()


def features(raw, name, parameter):
    page = json.loads((raw/name).read_bytes())
    check(page['numberReturned'] == len(page['features']) and not any(l['rel'] == 'next' for l in page['links']),
          'incomplete USGS daily response')
    for feature in page['features']:
        row = feature['properties']
        check((row['monitoring_location_id'], row['parameter_code'], row['statistic_id']) == (SITE, parameter, '00003'),
              'wrong USGS daily series')
        check(row['unit_of_measure'] == PARAMETERS[parameter][1], 'USGS unit changed')
        check(START <= date.fromisoformat(row['time']) <= END, 'unplanned USGS date')
        check(row['approval_status'] in ('Provisional', 'Approved'), 'inspect USGS approval status')
        yield row


def usgs_inputs(raw, days):
    check(all(START <= d <= END for d in days), f'Kvichak window outside pinned USGS range {START}/{END}')
    records = verify_build_pins(raw)
    check(set(records) == {name for _, name, _ in plan()}, 'incomplete USGS pin set')
    series, sources = {}, {}
    for p, name, url in plan():
        r = records[name]
        check(r['url'] == url and r['group'] == 'usgs' and r['dropped_root_fields'] == ['timeStamp'], 'wrong USGS pin')
        daily = DailySeries({}, set(), {})
        var, unit = PARAMETERS[p]
        for row in features(raw, name, p):
            day = date.fromisoformat(row['time'])
            unique(daily.values, day, finite(row['value']))
            if daily.values[day] is None:
                continue
            if row['approval_status'] == 'Provisional':
                daily.provisional.add(day)
            flags = row['qualifier']
            if flags is not None:
                check(isinstance(flags, list) and all(isinstance(q, str) and q for q in flags), 'inspect USGS qualifiers')
                daily.qualifiers[day] = frozenset(flags)
        series[var] = daily
        sources[var] = unit, SOURCE, r['retrieved']
    return series, sources


def refetch_usgs(raw, new):
    """Leave both reads intact even on disagreement. Never replace a pin or receipt."""
    check(not (raw/'refetch.json').exists() and not new.exists(), 'USGS refetch needs fresh destinations')
    original = verify(raw)
    cap = Capture(new)
    entries = []
    for p, name, url in plan():
        r = original[name]
        check(r['url'] == url, 'wrong original USGS request')
        cap.get(name, url, 'usgs', True)
        digest = cap.records[name]['canonical_sha256']
        entries.append(dict(file=name, parameter=p, statistic='00003', sha256_original=r['sha256'],
                            sha256_canonical=r['canonical_sha256'], refetch_sha256_canonical=digest,
                            match=digest == r['canonical_sha256']))

    # Deterministic second-route sample: first numeric daily discharge in the original sorted response.
    p, name, _ = next(plan())
    row = next(r for r in features(raw, name, p) if finite(r['value']) is not None)
    day = row['time']
    url = 'https://' + LEGACY + '/?' + urlencode(dict(format='json', sites=SITE.removeprefix('USGS-'),
                                                       startDT=day, endDT=day, parameterCd=p, statCd='00003'))
    response = json.loads(cap.get('nwis-dv.json', url, 'second_route'))
    series, = response['value']['timeSeries']
    check(series['name'] == f'USGS:{SITE[5:]}:{p}:00003', 'wrong NWIS series')
    group, = series['values']
    sample, = group['value']
    check(sample['dateTime'][:10] == day, 'wrong NWIS date')
    cap.finish()
    value_check = dict(route=LEGACY, date=day, parameter=p, api_value=row['value'], route_value=sample['value'],
                       match=Decimal(row['value']) == Decimal(sample['value']))
    receipt = dict(site=SITE, retrieved_at=max(r['retrieved'] for r in original.values()),
                   refetched_at=max(r['retrieved'] for r in cap.records.values()), files=entries, value_check=value_check)
    with (raw/'refetch.json').open('x', encoding='utf-8') as fp:
        json.dump(receipt, fp, indent=2)
        fp.write('\n')
    check(all(e['match'] for e in entries) and value_check['match'], 'USGS re-fetch or second-route mismatch')