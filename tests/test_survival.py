from fractions import Fraction

import pytest

from cohort import survival as s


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
    assert r['bound'] == 'lower' and rows['freshwater_all']['bound'] == ''
    brood[s.S2], brood[s.S1] = Fraction(2), None
    rows = {r['series']: r for r in s.native({2040: s.Brood(brood)})}
    assert rows['marine_all']['bound'] == 'none' and rows['marine_all']['value']
    brood[s.R1[-1]] = Fraction(1)
    rows = {r['series']: r for r in s.native({2040: s.Brood(brood)})}
    assert rows['marine_all']['bound'] == 'upper' and Fraction(rows['marine_all']['value']) > 1
    brood[s.S1] = brood[s.S2] = None
    rows = {r['series']: r for r in s.native({2040: s.Brood(brood)})}
    assert rows['marine_all']['null_reason'] == 'missing denominator' and rows['freshwater_age1']['null_reason'] == 'missing numerator'
    del brood[s.EFS]
    with pytest.raises(KeyError):
        list(s.native({2040: s.Brood(brood)}))