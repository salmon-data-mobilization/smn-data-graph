"""Decode pinned D2 source formats. Grids retain their returned coordinate maps."""

import array
import csv
import json
import math
import re
import struct
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import fmean

from cohort.exposure_fetch import STATION, axis, check, gauge_pages, grid_plan
from cohort.exposure_windows import BOXES


def finite(token):
    if token in (None, '', 'NA'):
        return None
    x = float(token)
    return x if math.isfinite(x) else None


def unique(rows, key, value):
    check(key not in rows, 'duplicate source observation')
    rows[key] = value


def gauge(raw, records, days):
    values = {'discharge': {}, 'water_level': {}}
    symbols = {var: {} for var in values}
    codes = {'Estimated': 'E', 'Ice Conditions': 'B', 'Partial Day': 'A'}
    planned = set()

    def read(name, url):
        check(name in records and records[name]['group'] == 'hydat', 'missing HYDAT page: ' + name)
        check(records[name]['url'] == url, 'wrong HYDAT page locator: ' + name)
        planned.add(name)
        return (raw/name).read_bytes()

    for page in gauge_pages(days, read):
        for feature in page['features']:
            row = feature['properties']
            check(row['STATION_NUMBER'] == STATION, 'wrong HYDAT station')
            d = date.fromisoformat(row['DATE'])
            for var, field in [('discharge', 'DISCHARGE'), ('water_level', 'LEVEL')]:
                unique(values[var], d, finite(row[field]))
                label = row[field + '_SYMBOL_EN']
                if label and values[var][d] is not None:
                    code = codes.get(label, label)
                    check(re.fullmatch('[A-Z]', code), 'inspect unknown HYDAT symbol: ' + label)
                    symbols[var][d] = code
    check(planned == {k for k, r in records.items() if r['group'] == 'hydat'}, 'unplanned HYDAT page')
    return {**values, 'hydat_symbols': symbols}


def monthly(pdo_text, npgo_text):
    pdo, npgo = {}, {}
    lines = pdo_text.splitlines()
    check(lines[1].split() == 'Year Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(), 'PDO format changed')
    for line in lines[2:]:
        if line.strip():
            year, *tokens = line.split()
            check(0 < len(tokens) <= 12, 'PDO row width')
            for m, t in enumerate(tokens, 1):
                unique(pdo, date(int(year), m, 1), None if float(t) == 99.99 else finite(t))
    update = re.search(r'^#\s+(Last update [\dA-Za-z-]+)', npgo_text, re.M)[1]
    cutoff = re.search(r'^#\s+PRELIMINARY: Values after ([A-Za-z]+-\d+) are preliminary', npgo_text, re.M)[1]
    for line in npgo_text.splitlines():
        if line.strip() and not line.startswith('#'):
            y, m, t = line.split()
            check(float(y).is_integer() and float(m).is_integer(), 'invalid NPGO month')
            unique(npgo, date(int(float(y)), int(float(m)), 1), finite(t))
    return pdo, npgo, update, datetime.strptime(cutoff, '%b-%Y').date()


def dap_grid(blob):
    """Read the numeric DAP2 Grid only. XDR arrays each carry two length words."""
    descriptor, sep, body = blob.partition(b'Data:\n')
    check(sep, 'missing DAP2 separator')
    dims = ('time', 'zlev', 'latitude', 'longitude')
    pattern = r'Float32 sst' + ''.join(r'\[' + dim + r' = (\d+)\]' for dim in dims) + ';'
    match = re.search(pattern, descriptor.decode('ascii'))
    check(match, 'unexpected SST array descriptor')
    shape = tuple(map(int, match.groups()))
    offset = 0

    def unpack(n, code):
        nonlocal offset
        check(struct.unpack_from('>II', body, offset) == (n, n), 'DAP2 array/map count mismatch')
        offset += 8
        a = array.array(code)
        end = offset + n * a.itemsize
        a.frombytes(memoryview(body)[offset:end])
        if sys.byteorder == 'little':
            a.byteswap()
        offset = end
        return a

    cells = unpack(math.prod(shape), 'f')
    axes = []
    for dim, size, code in zip(dims, shape, 'dfff', strict=True):
        dtype = 'Float64' if code == 'd' else 'Float32'
        check(f'{dtype} {dim}[{dim} = {size}];'.encode() in descriptor, 'unexpected SST coordinate descriptor')
        axes.append(unpack(size, code))
    check(offset == len(body), 'unexpected DAP2 payload length')
    return cells, axes


def daily_box(cells, lat, lon, lo, hi, fill):
    """Each valid cell contributes its latitude weight, renormalized *per day*."""
    weighted, weights = [], []
    for j, latitude in enumerate(lat):
        row = cells[j * len(lon):(j+1) * len(lon)]
        valid = [v for v in row if lo <= v <= hi and v != fill]
        if valid:
            weight = math.cos(math.radians(latitude))
            weights.append(weight * len(valid))
            weighted.append(weight * math.fsum(valid))
    return math.fsum(weighted) / math.fsum(weights) if weights else None


def temperatures(raw, records, days):
    with (raw/'sst-info.csv').open(newline='', encoding='utf-8') as fp:
        meta = {(r[1], r[2]): r[4] for r in csv.reader(fp) if r[0] == 'attribute'}
    check(meta['time','units'] == 'seconds since 1970-01-01T00:00:00Z' and meta['sst','units'] == 'degree_C', 'unsupported grid units')
    lo, hi, fill = (array.array('f', [float(meta['sst', k])])[0] for k in ('valid_min', 'valid_max', '_FillValue'))
    axes = {dim: axis((raw/f'sst-{dim}.csv').read_bytes()) for dim in ('time', 'latitude', 'longitude')}
    result = defaultdict(dict)
    expected = set()
    for name, url, region, ti, yi, xi in grid_plan(days, axes):
        check(records[name]['url'] == url, 'wrong SST subset locator')
        expected.add(name)
        data, (time, z, lat, lon) = dap_grid((raw/name).read_bytes())
        check(list(z) == [0] and list(lat) == [float(axes['latitude'][i]) for i in yi] and
              list(lon) == [float(axes['longitude'][i]) for i in xi], 'wrong SST grid coordinates')
        moments = [datetime.fromtimestamp(sec, UTC) for sec in time]
        check(moments == [datetime.fromisoformat(axes['time'][i]) for i in ti], 'wrong SST time coordinates')
        stride = len(lat)*len(lon)
        for i, moment in enumerate(moments):
            block = data[i*stride:(i+1)*stride]
            unique(result[region], moment.date(), daily_box(block, lat, lon, lo, hi, fill))
    check(expected == {k for k, r in records.items() if r['group'] == 'sst'}, 'unplanned SST subset')
    return result


def pink_table(text):
    after = text.split('Table 1. Total abundance of pink, chum, and sockeye salmon', 1)[1].split('Table 2.', 1)[0]
    lines = [line.split() for line in after.splitlines() if line.strip()]
    i = lines.index(['Asia', 'North', 'America', 'Total'])
    labels = ['Pink', 'Chum', 'Sockeye']
    check(lines[i+1] == ['Year', *labels, *labels, *labels, 'Total'], 'wrong pink column headings')
    totals = {}
    for cells in lines[i+2:]:
        check(len(cells) == len(lines[i+1]) and all(re.fullmatch(r'\d+(\.\d+)?', t) for t in cells), 'invalid pink table row')
        unique(totals, int(cells[0]), cells[1+2*len(labels)])
    check(set(totals) == set(range(2016, 2021)), 'wrong pink table years')
    return totals


def pink_cells(pdf, output):
    def page(n):
        return subprocess.check_output(['pdftotext', '-layout', '-f', n, '-l', n, str(pdf), '-']).decode()
    para = ' '.join(page('1').splitlines()[45:49])
    check('million' in para and 'fish' in para and '(Table 1)' in para, 'pink unit locator changed')
    tokens = pink_table(page('2'))
    with output.open('x', newline='', encoding='utf-8') as fp:
        w = csv.writer(fp, lineterminator='\n')
        w.writerow(['cell_id', 'year', 'printed_token', 'unit_as_printed'])
        for year, token in sorted(tokens.items()):
            w.writerow([f'TR17-article:2:{year}:Total/Pink', year, token, ''])
    return tokens


@dataclass(frozen=True)
class Cast:
    event_id: str
    survey: int
    day: date
    latitude: float
    longitude: float
    temperature: float | None

    def in_box(self, region):
        s, n, w, e = BOXES[region]
        return s <= self.latitude <= n and w <= self.longitude <= e


def casts(rows):
    """Group depths by cast first; station sampling is not catch or cohort weight."""
    events, layers = {}, defaultdict(list)
    for r in rows:
        k = r['station_event_id']
        survey = int(re.search(r'\d{4}', r['cruise_name'])[0])
        moment = datetime.fromisoformat(r['event_date'])
        check(moment.utcoffset() is not None, 'CTD timestamp lacks zone')
        meta = (survey, moment.astimezone(UTC), float(r['latitude_start_decdeg']), float(r['longitude_start_decdeg']))
        check(k and events.setdefault(k, meta) == meta, 'inconsistent CTD event metadata')
        depth, temp = finite(r['sampling_depth_meters']), finite(r['sea_water_temperature_degC'])
        if depth is not None and 0 <= depth <= 10 and temp is not None:
            layers[k].append(temp)
    return [Cast(k, survey, moment.date(), lat, lon, fmean(layers[k]) if layers[k] else None)
            for k, (survey, moment, lat, lon) in sorted(events.items())]