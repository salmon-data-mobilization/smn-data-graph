from fractions import Fraction

import pytest

from cohort import survival as s
from cohort.survival_compare import compare_published, compare_value


def test_comparer_requires_a_unique_printed_locator(tmp_path):
    p = tmp_path / 'reference.csv'
    ref = dict(series='fictional', year='2041', printed_text='1.00', page='p. 2', row_label='year 2041')
    def resolve(series, year):
        assert (series, year) == ('fictional', 2041)
        return Fraction(2), False, False, 'brood year'
    s.write_csv(p, [ref])
    row, = compare_published(p, resolve)
    assert row['printed_text'] == '1.00' and row['page'] == 'p. 2' and row['reason'] == 'unexplained'
    s.write_csv(p, [ref, ref])
    with pytest.raises(ValueError, match='duplicate'):
        list(compare_published(p, resolve))


def test_tolerance_uses_the_printed_scale_and_exact_operands():
    # 5.20 percent has a half-last-place tolerance of 0.00005 in ratio units.
    half = Fraction('0.05205')
    assert compare_value(half, '5.20', partial=False, percent=True)['status'] == 'within_rounding'
    assert compare_value(half + Fraction(1, 10**20), '5.20', partial=False, percent=True)['status'] == 'miss'
    assert compare_value(half, '5.20', partial=True, percent=True)['status'] == 'censoring'
    assert compare_value(None, '2', partial=True)['ours'] == ''
    assert compare_value(Fraction(1), '0', partial=False)['relative_difference'] == ''


def test_native_exclusions_partial_and_null_are_distinct():
    brood = dict.fromkeys(s.R1 + s.R2 + s.FRY + s.OLDER, Fraction(2))
    brood.update({s.S1: Fraction(120), s.S2: Fraction(0), s.EFS: Fraction(11), s.R1[-1]: None})
    rows = {r['series']: r for r in s.native({2040: s.Brood(brood)})}
    r = rows['marine_age1']
    assert r['value'] == '0.066666666667' and r['components_missing'] == s.R1[-1] and r['completeness'] == 'partial'
    assert r['excluded_sea_type_recruits'] == '8.000000000000' and r['excluded_age3_recruits'] == '2.000000000000'
    assert rows['marine_all']['numerator'] == '14.000000000000'
    assert rows['freshwater_all']['value'] == '10.909090909091' and rows['freshwater_all']['completeness'] == 'complete'
    assert rows['marine_age2']['value'] == '' and rows['marine_age2']['null_reason'] == 'zero denominator'
    brood[s.S1] = brood[s.S2] = None
    rows = {r['series']: r for r in s.native({2040: s.Brood(brood)})}
    assert rows['marine_all']['null_reason'] == 'missing denominator' and rows['freshwater_age1']['null_reason'] == 'missing numerator'
    del brood[s.EFS]
    with pytest.raises(KeyError):
        list(s.native({2040: s.Brood(brood)}))