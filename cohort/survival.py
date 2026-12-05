"""Exact descriptive ratios from released Chilko observations (no source re-extraction)."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from cohort.chilko import write_csv
from cohort.d1_join import records
from cohort.exposure_fetch import check
from cohort.release import read_json, sha
from cohort.release_rules import PSC, flag_tokens
from cohort import recipe_evidence as policy
from cohort.slice import FIELDS

EFS = 'total_broodyr_EFS'
S1, S2 = (f'total_broodyr_age{i}_smolt' for i in (1, 2))
POPULATION = 'PSC:7 Chilko'


def recruits(ages):
    return tuple('recruits_age' + age for age in ages.split())


R1, R2 = recruits('32 42 52 62 72'), recruits('43 53 63')
FRY, OLDER = recruits('21 31 41 51'), recruits('64')
ALL_RECRUITS = tuple(sorted(R1 + R2 + FRY + OLDER))
DEFINITIONS = {
    'freshwater_all': ((S1, S2), (EFS,)), 'freshwater_age1': ((S1,), (EFS,)),
    'marine_age1': (R1, (S1,)), 'marine_age2': (R2, (S2,)),
    'marine_all': (R1 + R2, (S1, S2)),
    'comparison_all_recruits_age1': (ALL_RECRUITS, (S1,)),
    'comparison_all_recruits_all': (ALL_RECRUITS, (S1, S2)),
}


@dataclass
class Brood:
    values: dict = field(default_factory=dict)
    flags: dict = field(default_factory=dict)

    def source_flags(self, fields):
        tokens = {flag for f in fields for flag in self.flags.get(f, ()) if flag != 'none'}
        return ';'.join(sorted(tokens)) or 'none'


def brood_cells(rows):
    cells = defaultdict(Brood)
    for row in rows:
        if row['population'] != POPULATION or row['source'] != PSC:
            continue
        year, col = row['brood_year'], row['source_column']
        check(col not in cells[year].values and row['unit'] == 'fish', f'duplicate or non-fish component: {year} {col}')
        val = row['value']
        cells[year].values[col] = None if val is None else Fraction(val)
        cells[year].flags[col] = flag_tokens(row['source_flags'])
    check(cells, 'no Chilko observations')
    return cells


def total(cells, fields):
    """A missing observation row is structural corruption; a null cell is censoring."""
    used = [f for f in fields if cells[f] is not None]
    return (sum((cells[f] for f in used), Fraction()) if used else None,
            used, [f for f in fields if cells[f] is None])


def display(value):
    return '' if value is None else format(value, '.12f')


def bound(n_missing, d_missing, null_reason):
    if null_reason or not (n_missing or d_missing):
        return ''  # No numeric bound on a null, and no censoring on a complete estimate.
    if n_missing and d_missing:
        return 'none'
    return 'upper' if d_missing else 'lower'


def ratio(brood, year, series):
    """Calculate one named estimand from exactly its required fields."""
    nums, dens = DEFINITIONS[series]
    n, n_used, n_missing = total(brood.values, nums)
    d, d_used, d_missing = total(brood.values, dens)
    reason = ('missing denominator' if d is None else 'zero denominator' if d == 0 else
              'missing numerator' if n is None else '')
    return dict(series=series, brood_year=year, numerator=n, denominator=d,
                value=None if reason else n / d, numerator_used=n_used,
                denominator_used=d_used, components_missing=n_missing + d_missing,
                completeness='partial' if n_missing or d_missing else 'complete', null_reason=reason,
                bound=bound(n_missing, d_missing, reason), source_flags=brood.source_flags(nums + dens))


def native(cells):
    for year, brood in sorted(cells.items()):
        for series in DEFINITIONS:
            row = ratio(brood, year, series)
            for name in ('numerator', 'denominator', 'value'):
                row[name] = display(row[name])
            for name in ('numerator_used', 'denominator_used', 'components_missing'):
                row[name] = ';'.join(row[name])
            for name, fields in [('sea_type', FRY), ('age3', OLDER)]:
                value, _, missing = total(brood.values, fields)
                row[f'excluded_{name}_recruits'] = display(value) if series.startswith('marine') else ''
                row[f'excluded_{name}_missing'] = ';'.join(missing) if series.startswith('marine') else ''
            yield row


def release_cells(folder, recipe_export=None):
    obs = folder / 'observations.parquet'
    manifest = read_json(folder / 'manifest.json')
    pin = sha(obs)
    check(pin == manifest['outputs'][obs.name], 'release observations pin mismatch')
    if recipe_export is None and policy.legacy_release(pin, manifest):
        return brood_cells(records(obs))
    check(recipe_export is not None, 'recipe component evidence required')
    export = policy.Export(recipe_export)
    export.check_release_inputs(manifest)
    index = export.components(FIELDS)
    selected = [r for r in records(obs) if r['population'] == POPULATION and r['source'] == PSC]
    denied = policy.Abstentions()
    for row in selected:
        denied.blocked(row['population'], policy.component(row, index), 'age', 'smolt scope')
    # These historical comparison contracts cannot encode a withheld component.
    # Refuse the calculation, never turn withheld into a partial numeric ratio.
    check(not denied, 'survival abstained: ' + json.dumps(denied.report()))
    return brood_cells(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--recipe-export', type=Path)
    args = parser.parse_args()
    write_csv(args.output, list(native(release_cells(args.release, args.recipe_export))))


if __name__ == '__main__':
    main()