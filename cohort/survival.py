"""Exact descriptive ratios from released Chilko observations (no source re-extraction)."""

import argparse
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from cohort.chilko import write_csv
from cohort.d1_join import records
from cohort.exposure_fetch import check
from cohort.release import read_json, sha
from cohort.release_rules import PSC

EFS = 'total_broodyr_EFS'
S1, S2 = (f'total_broodyr_age{i}_smolt' for i in (1, 2))


def recruits(ages):
    return tuple('recruits_age' + age for age in ages.split())


R1, R2 = recruits('32 42 52 62 72'), recruits('43 53 63')
FRY, OLDER = recruits('21 31 41 51'), recruits('64')
DEFINITIONS = {
    'freshwater_all': ((S1, S2), (EFS,)), 'freshwater_age1': ((S1,), (EFS,)),
    'marine_age1': (R1, (S1,)), 'marine_age2': (R2, (S2,)),
    'marine_all': (R1 + R2, (S1, S2)),
}


def brood_cells(rows):
    cells = defaultdict(dict)
    for row in rows:
        if row['population'] != 'PSC:7 Chilko' or row['source'] != PSC:
            continue
        year, col = row['brood_year'], row['source_column']
        check(col not in cells[year] and row['unit'] == 'fish', f'duplicate or non-fish component: {year} {col}')
        val = row['value']
        cells[year][col] = None if val is None else Fraction(val)
    check(cells, 'no Chilko observations')
    return cells


def total(cells, fields):
    """A missing observation row is structural corruption; a null cell is censoring."""
    used = [f for f in fields if cells[f] is not None]
    return (sum((cells[f] for f in used), Fraction()) if used else None,
            used, [f for f in fields if cells[f] is None])


def display(value):
    return '' if value is None else format(value, '.12f')


def native(cells):
    for year, brood in sorted(cells.items()):
        for series, (nums, dens) in DEFINITIONS.items():
            n, n_used, n_missing = total(brood, nums)
            d, d_used, d_missing = total(brood, dens)
            reason = ('missing denominator' if d is None else 'zero denominator' if d == 0 else
                      'missing numerator' if n is None else '')
            row = dict(series=series, brood_year=year, numerator=display(n), denominator=display(d),
                       value=display(None if reason else n / d), numerator_used=';'.join(n_used),
                       denominator_used=';'.join(d_used), components_missing=';'.join(n_missing + d_missing),
                       completeness='partial' if n_missing or d_missing else 'complete', null_reason=reason)
            for name, fields in [('sea_type', FRY), ('age3', OLDER)]:
                value, _, missing = total(brood, fields)
                row[f'excluded_{name}_recruits'] = display(value) if series.startswith('marine') else ''
                row[f'excluded_{name}_missing'] = ';'.join(missing) if series.startswith('marine') else ''
            yield row


def release_cells(folder):
    obs = folder / 'observations.parquet'
    check(sha(obs) == read_json(folder / 'manifest.json')['outputs'][obs.name], 'release observations pin mismatch')
    return brood_cells(records(obs))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    write_csv(args.output, list(native(release_cells(args.release))))


if __name__ == '__main__':
    main()