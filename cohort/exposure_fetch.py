"""Capture the evidence for an offline D2 build. No measurements are transcribed."""

import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import urlopen

from cohort.exposure_windows import BOXES, DAY, needed, paths

HYDAT = 'https://api.weather.gc.ca/collections/hydrometric-daily-mean'
STATION = '08MA002'
ERDDAP = 'https://coastwatch.pfeg.noaa.gov/erddap/'
SST = 'ncdcOisst21Agg_LonPM180'
GRID = ERDDAP + 'griddap/' + SST
PDO = 'https://www.ncei.noaa.gov/pub/data/cmb/ersst/v5/index/ersst.v5.pdo.dat'
NPGO = 'https://www.o3d.org/npgo/data/NPGO.txt'
PINK = 'https://npafc.org/wp-content/uploads/technical-reports/Tech-Report-17-DOI/25_Ruggerone-et-al.pdf'
D1 = ('chilko-d1', 'round6-d1/build')
CTD = 'iys/raw/integrated-81jn-6p63/x/IYS-Integrated-Data-Collection-4/output_datasets/IYS_CTD.csv'


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stable(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def canonical(raw, drop):
    if not drop:
        return sha(raw)
    check(drop == ['timeStamp'], 'unexpected canonical exclusion')
    obj = json.loads(raw)
    obj.pop('timeStamp', None)
    return sha(stable(obj))


class Capture:
    """A partial capture may resume only at already-verified files and URLs."""

    def __init__(self, folder):
        folder.mkdir(exist_ok=True)
        self.folder = folder
        self.log = folder / 'in-progress.json'
        check(not (folder / 'manifest.json').exists(), 'capture already complete')
        self.records = json.loads(self.log.read_bytes()) if self.log.exists() else {}
        check(set(p.name for p in folder.iterdir()) <= set(self.records) | {self.log.name}, 'unknown files in raw directory')
        self.seen = set()

    def get(self, name, url, group, drop=False):
        self.seen.add(name)
        path = self.folder / name
        if name in self.records:
            record = self.records[name]
            data = path.read_bytes()
            check(record['url'] == url and sha(data) == record['sha256'], 'changed partial capture')
            return data
        with urlopen(url, timeout=120) as response:
            raw = response.read()
            modified = response.headers.get('Last-Modified')
        exclusions = ['timeStamp'] if drop else []
        self.records[name] = dict(url=url, group=group, retrieved=datetime.now(UTC).isoformat(),
                                  sha256=sha(raw), bytes=len(raw), last_modified=modified,
                                  canonical_sha256=canonical(raw, exclusions), dropped_root_fields=exclusions)
        path.write_bytes(raw)
        self.log.write_bytes(stable(self.records))
        return raw

    def finish(self):
        check(self.seen == self.records.keys(), 'capture has unplanned responses')
        self.log.rename(self.folder / 'manifest.json')


def runs(days, max_length=None):
    start = last = None
    for d in sorted(days):
        if start is not None and (d != last + DAY or (max_length and (d-start).days >= max_length)):
            yield start, last
            start = None
        if start is None:
            start = d
        last = d
    if start is not None:
        yield start, last


def gauge_pages(days, read):
    """Run the same range/next-link plan against a capture or its offline manifest."""
    for start, end in runs(days):
        query = dict(f='json', STATION_NUMBER=STATION, datetime=f'{start}/{end}', sortby='DATE', limit='1000')
        url = HYDAT + '/items?' + urlencode(query)
        page = count = 0
        visited = set()
        while url:
            parts = urlsplit(url)
            params = parse_qs(parts.query)
            check(url not in visited and 'https://' + parts.netloc + parts.path == HYDAT + '/items' and
                  parts.scheme == 'https' and all(params.get(k) == [v] for k, v in query.items()), 'invalid HYDAT pagination')
            visited.add(url)
            obj = json.loads(read(f'hydat-{start}-{page:04}.json', url))
            count += len(obj['features'])
            yield obj
            links = [l['href'] for l in obj['links'] if l['rel'] == 'next']
            check(len(links) <= 1, 'ambiguous next page')
            url = next(iter(links), None)
            if url and 'f' not in parse_qs(urlsplit(url).query):
                url += '&f=json'
            page += 1
        check(count == obj['numberMatched'], 'incomplete HYDAT page set')


def fetch_gauge(cap, days):
    cap.get('hydat-collection.json', HYDAT + '?f=json', 'hydat_metadata', True)
    cap.get('hydat-station.json', HYDAT.replace('daily-mean', 'stations') + '/items/' + STATION + '?f=json', 'hydat_metadata', True)
    for _ in gauge_pages(days, lambda name, url: cap.get(name, url, 'hydat', True)):
        pass


def axis(data):
    return [r[0] for r in list(csv.reader(io.StringIO(data.decode())))[2:]]


def grid_axes(cap):
    return {name: axis(cap.get('sst-' + name + '.csv', GRID + '.csv?' + name, 'sst_metadata'))
            for name in ('time', 'latitude', 'longitude')}


def grid_plan(days, axes):
    times = {date.fromisoformat(s[:10]): i for i, s in enumerate(axes['time'])}
    check(len(times) == len(axes['time']), 'nonunique SST days')
    for region, (s,n,w,e) in BOXES.items():
        yi = [i for i, x in enumerate(axes['latitude']) if s <= float(x) <= n]
        xi = [i for i, x in enumerate(axes['longitude']) if w <= float(x) <= e]
        check(yi and xi, 'SST region outside axes')
        for start, end in runs(days[region], 153):
            indices = sorted(times[d] for d in times if start <= d <= end)
            if not indices:
                continue
            check(indices == list(range(indices[0], indices[-1]+1)), 'unordered SST time axis')
            subset = f'sst[{indices[0]}:1:{indices[-1]}][0][{yi[0]}:1:{yi[-1]}][{xi[0]}:1:{xi[-1]}]'
            yield f'sst-{region}-{start}.dods', GRID + '.dods?' + quote(subset), region, indices, yi, xi


def fetch(folder, intake):
    cap = Capture(folder)
    for i, rel in enumerate(D1):
        src = (intake / rel).resolve()
        meta = cap.get(f'd1-{i}-manifest.json', (src / 'manifest.json').as_uri(), 'd1')
        data = cap.get(f'd1-{i}.csv', (src / 'observations.csv').as_uri(), 'd1')
        check(sha(data) == json.loads(meta)['outputs']['observations.csv'], 'D1 source hash mismatch')
    days = needed(paths(folder.glob('d1-*.csv')))
    cap.get('ctd.csv', (intake / CTD).resolve().as_uri(), 'ctd')
    cap.get('pink.pdf', PINK, 'pink')
    cap.get('pdo.dat', PDO, 'pdo')
    cap.get('npgo.txt', NPGO, 'npgo')
    fetch_gauge(cap, days['chilko_outlet'])
    cap.get('sst-info.csv', ERDDAP + 'info/' + SST + '/index.csv', 'sst_metadata')
    for name, url, *_ in grid_plan(days, grid_axes(cap)):
        cap.get(name, url, 'sst')
    cap.finish()


def verify(folder, *, sidecars=frozenset()):
    records = json.loads((folder / 'manifest.json').read_bytes())
    for name, r in records.items():
        check(Path(name).name == name, 'invalid response filename')
        raw = (folder / name).read_bytes()
        check(len(raw) == r['bytes'] and sha(raw) == r['sha256'] and
              canonical(raw, r['dropped_root_fields']) == r['canonical_sha256'], 'response pin mismatch: ' + name)
    extra = {p.name for p in folder.iterdir()} - set(records) - {'manifest.json'}
    check(extra <= sidecars, 'unmanifested files')
    return records


def series_hash(records, group):
    return sha(stable({k: r['canonical_sha256'] for k, r in records.items() if r['group'] == group}))


def verify_build_pins(folder):
    records = verify(folder, sidecars={'refetch.json'})
    receipt = folder / 'refetch.json'
    if receipt.exists():
        result = json.loads(receipt.read_bytes())
        for entry in result['files']:
            check(entry['match'] is True, 'recorded re-fetch mismatch: ' + entry['file'])
        if 'value_check' in result:
            check(result['value_check']['match'] is True, 'recorded second-route mismatch')
    return records


def refetch(folder, new):
    first = verify(folder)
    cap = Capture(new)
    groups = ('hydat', 'sst', 'pdo', 'npgo')
    for name, r in sorted(first.items()):
        if r['group'] in groups:
            cap.get(name, r['url'], r['group'], bool(r['dropped_root_fields']))
    cap.finish()
    mismatches = []
    for group in groups:
        before, after = (series_hash(records, group) for records in (first, cap.records))
        names = [k for k, r in first.items() if r['group'] == group]
        changed = [k for k in names if cap.records[k]['canonical_sha256'] != first[k]['canonical_sha256']]
        mismatches.extend(changed)
        print(group, len(names), before, after, 'match' if not changed else 'DIFFERS: '+', '.join(changed))
    check(not mismatches, 'source content changed on independent re-fetch')