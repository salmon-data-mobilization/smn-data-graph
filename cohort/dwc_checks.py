"""Edition-specific acceptance facts belong in a separately pinned local packet, not in a recipe."""
from collections import Counter, defaultdict
from fractions import Fraction

from .dwc_io import SCHEMA, header, pinned_json
from .dwc_rules import DURATION_UNIT, exact
from .recipe import require


def census(directory):
    """One streaming pass over scored TSV bytes. Keep the native arithmetic exact."""
    facts = defaultdict(Counter)
    for table, spec in SCHEMA.items():
        seen = set()
        with (directory / (table + '.tsv')).open(encoding='utf-8', newline='') as stream:
            cols = stream.readline().removesuffix('\n').split('\t')
            require(cols == list(header(table)), 'wrong build header')
            for line in stream:
                require(line.endswith('\n'), 'missing terminal newline')
                row = dict(zip(cols, line[:-1].split('\t'), strict=True))
                key = tuple(row[c] for c in spec['key'])
                require(key not in seen, 'duplicate product key: ' + table)
                seen.add(key)
                archive = row.get('archive', row.get('target_archive', ''))
                def add(check, *parts, amount=1):
                    facts[check]['|'.join(parts)] += amount
                add('rows', table)
                if row['labels']:
                    add('K16.label_sets', table, row['labels'])
                    for label in row['labels'].split(';'):
                        add('K16.labels', table, archive, label)
                if table == 'haul':
                    add('K1.hauls', archive)
                    if row['sampleSizeUnit'] == DURATION_UNIT and row['sampleSizeValue_state'] == row['duration_minutes_state'] == 'value':
                        add('K6.sample_size', archive)
                    add('K7.interval', 'nonpositive' if Fraction(row['interval_minutes']) <= 0 else 'positive')
                    add('K13.duration', archive, row['duration_minutes_state'])
                elif table == 'catch':
                    add('K2.classes', archive, 'catch')
                    add('K5.count_agreement', archive)  # only emitted after exact/declared-NA check
                    add('K14.standardized', archive, row['std_count_60_reason'] or 'value')
                    if row['species_state'] == 'value' and row['individualCount_state'] == 'value':
                        add('K12.raw', archive, amount=Fraction(row['individualCount']))
                elif table == 'specimen':
                    add('K2.classes', archive, row['class'])
                    require((row['class'] == 'orphan') == (row['parent_catch_state'] == 'null'), 'orphan parent')
                elif table == 'measurement':
                    add('K4.levels', archive, row['level'])
                    if row['repeat_group_state'] == 'value' and row['repeat_group'].split(';')[0] == row['record']:
                        add('K8.groups', archive, 'equal' if 'L11' in row['labels'].split(';') else 'conflict')
                elif table == 'relationship':
                    add('K9.agrees', archive, row['agrees'])
                elif table == 'gsi':
                    add('K10.routes', archive, row['route'], row['specimen_state'])
                elif table == 'scale_age':
                    add('K11.joins', archive, row['specimen_state'])
                elif table == 'catch_by_haul_species':
                    add('K15.grid', archive, row['disposition'])
                    require(row['disposition'] != 'unknown' or (row['n_rows'] == '0' and
                            row['raw_count_sum_state'] == row['std_count_60_sum_state'] == 'null'), 'filled unknown cell')
                elif table == 'raw_cell':
                    add('K19.raw_cells', 'total')
                    if row['labels'] == 'L22':
                        add('K17.unheaded', row['file'], row['column'])
    if 'K12.raw' in facts:
        facts['K12.raw'] = {k: exact(v) for k, v in facts['K12.raw'].items()}
    return dict(facts)


def compare(counters, expected):
    """Compare complete named histograms (including absence of extra bins)."""
    require(expected, 'empty acceptance packet')
    for key, bins in expected.items():
        require(key in counters and dict(counters[key]) == bins, 'edition acceptance differs: ' + key)


def check(directory, intake, packet=None, negatives=None):
    facts = census(directory)
    facts['K18.negatives'] = negatives or {}
    if packet is None:
        return {'status': 'not supplied', 'sha256': None, 'matched_checks': []}
    expected = pinned_json(intake, packet, 'acceptance packet')
    compare(facts, expected)
    return {'status': 'compared', 'sha256': packet['sha256'], 'matched_checks': sorted(expected)}