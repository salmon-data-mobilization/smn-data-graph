"""Evidence for the row's value, disputes about it, and contributor restrictions."""

import hashlib
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from cohort.exposure_fetch import SST, STATION, check, series_hash, verify

PSC = 'stock-recruit-data_summary-format.csv'
DETAIL = 'stock-recruit-data_detailed-format.csv'
HYDAT = f'HYDAT {STATION} hydrometric-daily-mean'
PDO = 'NCEI ERSST v5 PDO'
NPGO = 'NPGO monthly'
PINK = 'TR17-article Table 1 Total/Pink'
IYS = 'IYS Integrated CTD'
USGS = 'USGS daily values'
PROXY = USGS + ' 15300300'
PSE = 'dataset1_spawner_abundance.csv'
API = {HYDAT: 'hydat', SST: 'sst', PDO: 'pdo', NPGO: 'npgo'}
AUTHORITIES = {
    PSC: ('Pacific Salmon Commission', 'PSC'),
    HYDAT: ('Environment and Climate Change Canada, Water Survey of Canada', 'ECCC'),
    PDO: ('NOAA National Centers for Environmental Information', 'NOAA'),
    SST: ('NOAA National Centers for Environmental Information', 'NOAA'),
    NPGO: ('E. Di Lorenzo, o3d.org', 'O3D'),
    PINK: ('North Pacific Anadromous Fish Commission (Ruggerone et al., Technical Report 17)', 'NPAFC'),
    IYS: ('International Year of the Salmon', 'IYS'), USGS: ('U.S. Geological Survey', 'USGS'),
    PROXY: ('U.S. Geological Survey', 'USGS'), PSE: ('Pacific Salmon Foundation', 'PSE'),
}
STATUS = {
    'two_read_agree': 'Two independent reads agree on the printed source cell for this value.',
    'reference_consistent': 'This exact value matched an independent published reference within tolerance.',
    'reproduced': 'Scripted from pinned machine-readable input with matching re-fetch and byte-identical builds.',
    'single_read': 'A value is present without one of the stronger checks for this use.',
    'no_value': 'The value is missing, not applicable, or source NA.',
}
HOLDS = {'care': 'CARE and Indigenous stewardship hold.', 'local-only': 'Local use only.',
         'decision-5': 'Held value: decision 5 is open.', 'no-rehost': 'Do not rehost.',
         'redistribution-unconfirmed': 'Redistribution has not been confirmed.',
         'none': 'No hold listed for this row; not a release decision.'}
COMMON = ('row_id', 'evidence_status', 'evidence_basis', 'authority', 'citation', 'contested_by', 'rights', 'holds', 'assumptions')
KEYS = {'observations': ('population', 'brood_year', 'stage', 'estimand', 'age', 'source', 'source_record', 'source_column'),
        'exposures': ('population', 'brood_year', 'age', 'stage', 'winter_ordinal', 'variable', 'statistic')}


D1_KEY = ('source', 'source_version', 'source_record', 'source_column')
BAR = 'big_bar_flag=Affected'
EXCLUSIONS = ('exclude_SR_modelling_spawners', 'exclude_SR_modelling_recruits')
# PSC prints Include, NA, or Include/Exclude/Excluded followed by ': ' and a one-line reason (2026.05.07 has no
# multi-line reasons). Any other form, including a reason with a line break, fails closed until someone rules on it.
FLAG_FORM = re.compile(r'Include|NA|(?:Include|Exclude|Excluded): \S(?:.*\S)?')


def flag_description(code):
    if code == 'none':
        return 'No listed publisher flag applies.'
    if code == BAR:
        meaning = ('Publisher marks the return affected by the Big Bar landslide; for a parent spawner, '
                   'at least one return of this brood was affected. See concepts/big-bar-landslide.')
    else:
        field, _, value = code.partition('=')
        check(field in EXCLUSIONS and value.startswith('Exclud'), f'invalid source flag: {code}')
        meaning = f'Publisher excludes {field.split("_")[-1]} from stock-recruit modelling: {value}. See concepts/stock-recruit-exclusion-flags.'
    return 'PSC stock-recruit data documentation: ' + meaning


def flag_tokens(flags):
    # Reasons are publisher text and may themselves contain punctuation, including semicolons.
    return re.split(r';(?=(?:big_bar_flag|exclude_SR_modelling_spawners|exclude_SR_modelling_recruits)=)', flags)


class SourceFlags:
    def __init__(self, detailed):
        self.rows, self.parents = {}, defaultdict(set)
        for line, row in enumerate(detailed, 2):
            brood = (f"PSC:{row['production_stock_code']} {row['production_stock_name']}", int(row['broodyr']))
            flags = {BAR} if row['big_bar_flag'] == 'Affected' else set()
            for field in EXCLUSIONS:
                value = row[field]
                check(FLAG_FORM.fullmatch(value), f'unexpected {field}: {value}')
                if value.startswith('Exclud'):
                    flags.add(f'{field}={value}')
            self.rows[line] = (brood, row['age'], flags)
            self.parents[brood].update(flags)

    def for_row(self, row):
        flags = set()
        if row['source'] in (PSC, DETAIL):
            brood = row['population'], row['brood_year']
            if row['detailed_recruit_record'] is not None:
                source_brood, age, flags = self.rows[row['detailed_recruit_record']]
                check(source_brood == brood and age == row['age'], 'PSC detailed record identity mismatch')
            elif row['stage'] == 'parent spawner':
                check(brood in self.parents, 'no detailed PSC brood records')
                flags = self.parents[brood]
        return ';'.join(sorted(flags)) or 'none'


def row_id(row, table):
    key = D1_KEY if table == 'observations' and row['source'] != PSE else KEYS[table]
    if table == 'observations' and row.get('source_status') == 'source row absent':
        check(row['source_record'] is None, 'absent slot with physical record')
        key = ABSENT_KEY
    parts = ['' if row[k] is None else str(row[k]) for k in key]
    check(all('\x1f' not in p for p in parts), 'reserved row key separator')
    return hashlib.sha256('\x1f'.join(parts).encode()).hexdigest()[:16]


ABSENT_KEY = ('population', 'brood_year', 'source', 'source_column', 'age')


def by_key(rows, field):
    found = {}
    for row in rows:
        key = row[field]
        check(key and key not in found, f'empty or duplicate {field}: {key}')
        found[key] = row
    return found


def authority(source):
    if re.fullmatch(r'FMR[\w-]+\.pdf', source):
        return 'Alaska Department of Fish and Game', 'AK'
    check(source in AUTHORITIES, f'unknown source: {source}')
    return AUTHORITIES[source]


def parse_holds(value):
    tokens = set(value.split(';'))
    check(tokens <= HOLDS.keys() and ('none' not in tokens or len(tokens) == 1), f'invalid holds: {value}')
    return tokens


def holds_map(rows, rights):
    mapped = by_key(rows, 'rights')
    check(mapped.keys() <= rights.keys(), 'unknown rights key in holds map')
    return {k: parse_holds(v['holds']) for k, v in mapped.items()}


def holds_for(right, mappings, held):
    check(right in mappings, f'unmapped rights key: {right}')
    tokens = mappings[right]
    if held:
        tokens = tokens - {'none'} | {'decision-5'}
    return ';'.join(sorted(tokens))


class References:
    """A summary cell can match exactly. Members of an aggregate can inherit a dispute only."""

    def __init__(self, rows, rulings):
        self.matches = defaultdict(list)
        self.disputes = defaultdict(set)
        independence = by_key(rulings, 'slot')
        for slot, r in by_key(rows, 'slot').items():
            check(slot in independence, f'missing reference independence ruling: {slot}')
            ruling = independence[slot]['independent']
            check(ruling in {'true', 'false'}, f'invalid reference independence ruling: {slot}')
            source, record, column = r['source_cells'].split(':')
            value, reference, tolerance = (Decimal(r[k]) for k in ('psc', 'printed', 'relative_tolerance'))
            delta = value - reference
            agrees = abs(delta) <= abs(reference) * tolerance
            check(tolerance >= 0 and delta == Decimal(r['difference']) and r['comparison'] == (
                'within tolerance' if agrees else 'outside tolerance; unresolved'), f'inconsistent check {slot}')
            if source == PSC and record.isdecimal():
                cell = (source, int(record), column)
                if agrees:
                    self.matches[cell].append((value, slot, ruling == 'true'))
                else:
                    self.disputes[cell].add('check:' + slot)
            elif source == DETAIL and column == 'num_recruits' and re.fullmatch(r'records \d+(,\d+)*', record):
                if not agrees:
                    for n in record.removeprefix('records ').split(','):
                        self.disputes[source, int(n), column].add('check:' + slot)
            else:
                raise ValueError(f'unknown reference locator: {r["source_cells"]}')

    def assess(self, row):
        cell = (row['source'], row['source_record'], row['source_column'])
        disputes = self.disputes[cell].copy()
        if row['source'] == PSC and row['stage'] == 'recruit' and row['detailed_recruit_record']:
            disputes.update(self.disputes[DETAIL, row['detailed_recruit_record'], 'num_recruits'])
        independent, dependent = [], []
        for value, slot, ruled_independent in self.matches[cell]:
            if value == row['value']:
                (independent if ruled_independent else dependent).append(slot)
        return sorted(independent), sorted(dependent), disputes


def bristol_agrees(row, first, second):
    cell_id = row['method_detail'].partition(';')[0]
    a, b = first.get(cell_id), second.get(cell_id)
    if not a or not b:
        return None
    locator = ', '.join(a[k] for k in ('table_label', 'row_label', 'column_label'))
    if (row['source'] == a['pdf_file'] == Path(b['pdf_file']).name
            and str(row['source_record']) == a['pdf_page_physical'] == b['pdf_page_physical']
            and locator == row['source_column'] and row['unit'] == a['unit']
            and a['value_as_printed'] == b['value_as_printed']
            and Decimal(a['value_as_printed'].replace(',', '')) == row['value']):
        return cell_id
    return None


def refetch_versions(folder):
    """Verify actual re-fetched bytes; the D2 row carries the original (series or file) pin."""
    files = verify(folder)
    result = {}
    for group in API.values():
        batch = {k: v for k, v in files.items() if v['group'] == group}
        if batch:
            if group in {'pdo', 'npgo'}:
                record, = batch.values()
                digest = record['sha256']
            else:
                digest = series_hash(batch, group)
            result[group] = (digest, max(v['retrieved'][:10] for v in batch.values()))
    return result


def proxy_file_matches(record):
    return record['match'] is True and record['sha256_canonical'] == record['refetch_sha256_canonical']


class Evidence:
    def __init__(self, cells, reads, pink, references, versions, psc_matches, psc_records, pse_metadata, proxy=None, pse_witness=None):
        self.cells, self.reads, self.pink = (by_key(r, 'cell_id') for r in (cells, reads, pink))
        self.references = references
        self.versions = versions
        self.psc_matches = psc_matches
        self.psc_records = dict(enumerate(psc_records, 2))
        self.pse_metadata = pse_metadata
        self.proxy = proxy
        self.pse_witness = pse_witness

    def psc_cell_matches(self, row):
        token = self.psc_records.get(row['source_record'], {}).get(row['source_column'])
        return psc_cell_matches(row, token, self.psc_matches)

    def proxy_result(self):
        if self.proxy is None:
            return 'absent'
        if (self.proxy.get('value_check', {}).get('match') is True and self.proxy['files']
                and all(proxy_file_matches(r) for r in self.proxy['files'])):
            return 'match'
        return 'mismatch'

    def observation(self, row):
        source = row['source']
        page = 'record' if source in {PSC, PSE} else 'PDF page'
        cell = f"{page} {row['source_record']}, {row['source_column']}"
        citation = f"{source}, {row['source_version']}, {cell}"
        if source == PSE:
            m = self.pse_metadata
            citation = (f"Pacific Salmon Foundation, {m['name']}, DOI {m['doi']}, {m['updatedon']}, "
                        f"downloaded {m['downloaded']}, {source}, {cell}")
            if self.pse_witness:
                citation = (f"{self.pse_witness['publisher_citation']}; dataset {m['datasetid']}, updated {m['updatedon']}, "
                            f"downloaded {m['downloaded']}, {source}, {cell}")
        matches, dependent, disputes = self.references.assess(row)
        status, basis = 'single_read', f'observations.csv: {source}, {cell}'
        if row['value'] is None:
            status = 'no_value'
        elif source not in {PSC, PSE} and (key := bristol_agrees(row, self.cells, self.reads)):
            status, basis = 'two_read_agree', f'round6 build/cells.csv + read-fable/cells.csv: {key}'
        elif matches:
            status, basis = 'reference_consistent', 'reference_checks.csv slot=' + ';'.join(matches)
        elif source == PSC and self.psc_cell_matches(row):
            status, basis = 'reproduced', f'psc-refetch/refetch.json {source}, {cell}'
        elif source == PSE and self.pse_witness:
            w = self.pse_witness
            k = row['population'], row['brood_year'], row['source_column']
            fresh = w['values'].get(k)
            basis = f"pse-refetch/refetch.json {k}: original {w['pinned_sha256']}, re-fetch {w['sha256']}"
            if fresh == row['value']:
                status = 'reproduced'
            else:
                basis += f"; original value {row['value']}, re-fetch value {fresh}"
        for slot in dependent:
            basis += f'; consistent with dependent reference {slot}'
        return status, basis, citation, disputes

    def exposure(self, row):
        source, version = row['source'], row['source_version']
        window = (f"{row['window_start']}/{row['window_end']}" if row['window_start'] is not None else 'no applicable window')
        loc = f"{row['variable']}, {row['region']}, {window}"
        status, basis = 'single_read', 'd2.parquet row_id=' + row_id(row, 'exposures')
        if source in API:
            group = API[source]
            if group in self.versions:
                digest, date = self.versions[group]
                loc += f', re-fetched {date}'
                if version and version.endswith('sha256:' + digest):
                    status, basis = 'reproduced', f'refetch/manifest.json {group} sha256:{digest}'
        elif source == PINK:
            year = row['window_end'].year
            cell_id = f'TR17-article:2:{year}:Total/Pink'
            r = self.pink.get(cell_id)
            loc = f'PDF p.2, Table 1, row {year}, Total/Pink'
            if row['value'] is None and not r:
                loc = f'PDF p.2, Table 1 prints no row for {year}'
            if r and r['agree'] == 'True' and r['builder_token'] == r['reader_token'] and float(r['reader_token']) == row['value']:
                status, basis = 'two_read_agree', f'pink_join.csv cell_id={cell_id}'
        elif source == IYS:
            loc += ', IYS_CTD.csv sea_water_temperature_degC, 0–10 m, grouped by station_event_id'
        elif source == USGS:
            if row['population'].startswith('ADF&G:Egegik'):
                loc += ', no series at Egegik-system sites in 2015-01-01..2022-12-31; search of 2026-12-01 (round 7 targets §6)'
            else:
                loc += ', no outlet series in window'
        elif source == PROXY:
            param = {'flow': '00060', 'water_temperature': '00010'}[row['variable']]
            statistic = '00003'  # Both window statistics summarize reported daily means.
            loc += f', site 15300300, parameter {param}, statistic {statistic}'
            if self.proxy and self.proxy.get('value_check', {}).get('match') is True:
                files = [r for r in self.proxy['files'] if (param, statistic) == (r['parameter'], r['statistic'])]
                if files and version == max(r['retrieved'] for r in files) and all(proxy_file_matches(r) for r in files):
                    status, basis = 'reproduced', f'raw-usgs/refetch.json 15300300 {param}/{statistic}'
        if row['value'] is None:
            status, basis = 'no_value', f"d2.parquet row_id={row_id(row, 'exposures')}: {row['status']}"
        return status, basis, f"{source}, {version or 'no edition (no series)'}, {loc}", set()


def psc_cell_matches(row, token, refetched):
    if not refetched[row['source']] or (row.get('detailed_recruit_record') and not refetched[DETAIL]) or token is None:
        return False
    try:
        return Decimal(token) == row['value']
    except InvalidOperation:
        return False  # Source NA or not a numeric cell.