"""Local provisional comparison with printed components, not printed survival ratios."""

import argparse
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from cohort.akenhead_extract import DECIMALS, PAGE, YEARS
from cohort.chilko import write_csv
from cohort.d1_join import records
from cohort.exposure_fetch import check
from cohort.survival import ALL_RECRUITS, EFS, S1, S2, display, native, release_cells, total

SMOLTS = {'age1': (S1,), 'age1+age2': (S1, S2)}
PRODUCTIVITY = 'smolts per effective female spawner'
MARINE = 'all-ages recruits per smolt (comparison only)'
PRELIM = '“Preliminary estimates for R have an asterisk and were not used.” (Table 1, printed p. 393)'
NO_SMOLTS = '“Smolts were not counted for brood year 1989.” (Table 1 caption, printed p. 393)'
UNEXPLAINED = 'publication 2016, data from DFO Fraser Stock Assessment (printed p. 394); PSC 2026.05.07 may differ'
STATUSES = ('within_rounding', 'miss', 'censoring', 'no_published_value', 'no_interval')
REFERENCE = 'https://doi.org/10.23849/npafcb6/391.414'
REFERENCE_LOCATOR = 'Table 1, printed p. 393'
REFERENCE_LINEAGE = 'dependent'
MARINE_COMPARISON_DEFINITIONS = ('comparison_all_recruits_age1', 'comparison_all_recruits_all')


@dataclass(frozen=True)
class Interval:
    center: Fraction
    low: Fraction
    high: Fraction

    def divide(self, den):
        if den.low <= 0 or self.low <= 0:
            return None
        return Interval(self.center / den.center, self.low / den.high, self.high / den.low)


def printed(series, token):
    if not token:
        return None
    d = DECIMALS[series]
    check(re.fullmatch(rf'\d+\.\d{{{d}}}', token), 'unexpected precision in extracted cell')
    center, h = Fraction(token), Fraction(1, 2 * 10**d)
    return Interval(center, max(Fraction(), center-h), center+h)


def published(path, years=YEARS):
    data = defaultdict(dict)
    for row in records(path):
        check(set(row) == {'series', 'year', 'printed_text', 'marker', 'page', 'row_label'}, 'unexpected extract header')
        year, series = int(row['year']), row['series']
        check(series in DECIMALS and series not in data[year] and row['page'] == str(PAGE)
              and row['row_label'] == str(year), 'bad reference key or locator')
        marker = row['marker']
        check(not marker or (series == 'R' and marker == '*' and row['printed_text']), 'unruled publication marker')
        data[year][series] = printed(series, row['printed_text']), marker
    check(set(data) == set(years) and all(set(r) == DECIMALS.keys() for r in data.values()), 'incomplete published reference')
    return data


def assess(ours, ref, missing, marker, locator):
    if ref is None:
        status, reason, note = 'no_published_value', 'blank', locator
    elif marker or missing or ours is None:
        status, reason = 'censoring', 'censoring'
        note = '; '.join(x for x in [PRELIM if marker else '',
                          f'PSC 2026.05.07, {missing}' if missing else '', 'zero denominator' if ours is None and not missing else ''] if x)
    elif ref.low <= ours <= ref.high:
        status, reason, note = 'within_rounding', '', ''
    else:
        status, reason, note = 'miss', 'unexplained', UNEXPLAINED
    delta = ours - ref.center if ours is not None and ref is not None else None
    return dict(ours=display(ours), published_center=display(ref.center if ref else None),
                published_low=display(ref.low if ref else None), published_high=display(ref.high if ref else None),
                difference=display(delta), absolute_difference=display(abs(delta) if delta is not None else None),
                relative_difference=display(delta / abs(ref.center) if delta is not None and ref.center else None),
                marker=marker, status=status, reason=reason, note=note, reference_locator=locator)


def compare(broods, reference):
    components, ratios = [], []
    for year, pub in sorted(reference.items()):
        brood = broods[year]
        def emit(target, name, reading, fields, ours, ref, missing, marker, letters, unit, zero_interval=False):
            loc = f'Akenhead et al. 2016, Table 1, printed p. 393 (physical 403), brood {year}, {letters}'
            result = assess(ours, ref, ';'.join(missing), marker, loc)
            if zero_interval:
                result.update(status='no_interval', reason='rounded_zero', note=f'{loc}: printed component rounds to zero')
            if year == 1989 and 'S' in letters and pub['S'][0] is None:
                result['note'] = NO_SMOLTS
                missing_smolts = [f for f in missing if f in (S1, S2)]
                if missing_smolts:
                    result['note'] += '; PSC 2026.05.07 also lacks ' + ';'.join(missing_smolts)
            target.append(dict(brood_year=year, series_or_definition=name, smolt_reading=reading,
                               comparison='derived ratio (not printed)' if target is ratios else 'printed component',
                               unit=unit, **result, components_missing=';'.join(missing),
                               source_flags=brood.source_flags(fields), provisional='true'))
        for reading, smolts in SMOLTS.items():
            parts = {'E': (EFS,), 'R': ALL_RECRUITS, 'S': smolts}
            values = {s: total(brood.values, fs) for s, fs in parts.items()}
            for s, (value, _, missing) in values.items():
                if s != 'S' and reading != 'age1':  # E and R do not depend on the smolt reading.
                    continue
                emit(components, s, reading if s == 'S' else 'not applicable', parts[s],
                     value / 10**6 if value is not None else None, pub[s][0], missing, pub[s][1], s, 'million fish')
            for name, n, d in [(PRODUCTIVITY, 'S', 'E'), (MARINE, 'R', 'S')]:
                num, _, nmiss = values[n]
                den, _, dmiss = values[d]
                ref = pub[n][0].divide(pub[d][0]) if pub[n][0] and pub[d][0] else None
                emit(ratios, name, reading, parts[n]+parts[d], num / den if num is not None and den else None,
                     ref, nmiss+dmiss, pub[n][1]+pub[d][1], f'{n}/{d}', name,
                     zero_interval=pub[n][0] is not None and pub[d][0] is not None and ref is None)
    return components, ratios


def summary(components, ratios, native_rows):
    lines = ['# Provisional component and derived-ratio check', '',
             'Dependent reference: Akenhead et al. 2016, Table 1, printed p. 393. No annual ratio was printed. '
             'Component values are millions of fish. Ratio centers divide the printed components; the inclusive '
             'limits propagate both rounding intervals. Differences are from the center; relative difference is signed '
             'and divided by the absolute center (blank when zero). Partial or preliminary estimates are not matches or misses.', '']
    rows = components + ratios
    grouped = defaultdict(Counter)
    for r in rows:
        key = r['series_or_definition'], r['smolt_reading']
        grouped[key][r['source_flags'] != 'none', r['status']] += 1
    lines += ['| Component or derived ratio | Smolt reading | PSC flags | ' + ' | '.join(STATUSES) + ' |', '|---|---|---|' + '---:|' * len(STATUSES)]
    for (name, reading), counts in sorted(grouped.items()):
        for flagged in [False, True]:
            lines.append('| ' + ' | '.join([name, reading, 'flagged' if flagged else 'unflagged',
                                           *(str(counts[flagged, s]) for s in STATUSES)]) + ' |')
    valued = [r for r in native_rows if r['value']]
    bounds = Counter(r['bound'] for r in valued if r['completeness'] == 'partial')
    above = Counter(r['bound'] or 'complete' for r in valued if r['series'].startswith(('marine_', 'comparison_'))
                    and Fraction(r['numerator']) > Fraction(r['denominator']))
    lines += ['', '## Non-null partial ratios (all native.csv definitions)', '',
              'Partial values: ' + ', '.join(f'{bounds[k]} {k}' for k in ('upper', 'lower', 'none')) + '.',
              f'Recruits per smolt above one across all definitions: {above.total()} (' +
              ', '.join(f'{above[k]} {k}' for k in ('upper', 'lower', 'none', 'complete')) + ').', '',
              '## Unexplained misses for review: shared components and age-1 reading', '',
              'The age-1 plus age-2 alternative is counted above, not listed here.', '',
              '| Check | Smolt reading | Decade | Count | Brood years |', '|---|---|---:|---:|---|']
    misses = defaultdict(list)
    for r in rows:
        if r['status'] == 'miss' and r['smolt_reading'] != 'age1+age2':
            misses[r['series_or_definition'], r['smolt_reading'], 10*(r['brood_year']//10)].append(r['brood_year'])
    for (name, reading, band), years in sorted(misses.items()):
        lines.append(f"| {name} | {reading} | {band}s | {len(years)} | {', '.join(map(str, years))} |")
    return '\n'.join(lines) + '\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('release', type=Path)
    p.add_argument('published_csv', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--recipe-export', type=Path)
    a = p.parse_args()
    broods = release_cells(a.release, a.recipe_export)
    components, ratios = compare(broods, published(a.published_csv))
    a.output.mkdir(exist_ok=True, parents=True)
    write_csv(a.output / 'compare-components.csv', components)
    write_csv(a.output / 'compare-ratios.csv', ratios)
    (a.output / 'summary.md').write_text(summary(components, ratios, native(broods)), encoding='utf-8')


if __name__ == '__main__':
    main()