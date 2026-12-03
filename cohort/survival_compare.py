"""Compare exact ratios against the precision of a printed, located reference."""

import re
from decimal import Decimal
from fractions import Fraction

from cohort.d1_join import records
from cohort.exposure_fetch import check
from cohort.survival import display


def compare_published(path, resolve):
    """Resolve (series, year) under the publication's own definition and year basis."""
    seen = set()
    for row in records(path):
        check(set(row) == {'series', 'year', 'printed_text', 'page', 'row_label'} and all(row.values()),
              'expected a located published value')
        key = row['series'], int(row['year'])
        check(key not in seen, f'duplicate published value: {key}')
        seen.add(key)
        ours, partial, percent, basis = resolve(*key)
        result = compare_value(ours, row['printed_text'], partial=partial, percent=percent)
        yield dict(**row, **result, year_basis=basis, printed_unit='percent' if percent else 'ratio',
                   reason={'censoring': 'censoring', 'miss': 'unexplained'}.get(result['status'], ''))


def compare_value(ours, printed_text, *, partial, percent=False):
    """Tolerance is half a last printed unit, scaled along with the published value."""
    check(re.fullmatch(r'[+-]?\d+(?:\.\d+)?', printed_text), 'invalid printed number')
    printed = Decimal(printed_text)
    scale = 100 if percent else 1
    published = Fraction(printed) / scale
    tolerance = Fraction(1, 2 * scale * 10 ** -printed.as_tuple().exponent)
    delta = ours - published if ours is not None else None
    status = ('censoring' if partial or ours is None else
              'within_rounding' if abs(delta) <= tolerance else 'miss')
    return dict(ours=display(ours), published=display(published), difference=display(delta),
                absolute_difference=display(abs(delta) if delta is not None else None),
                relative_difference=display(delta / abs(published) if delta is not None and published else None),
                tolerance=display(tolerance), status=status)