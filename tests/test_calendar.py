import pytest

from cohort.calendar import Age


@pytest.mark.parametrize(('gr', 'eu'), list(zip(
    '21 31 32 41 42 43 51 52 53 62 63 64 72'.split(),
    '0.1 0.2 1.1 0.3 1.2 2.1 0.4 1.3 2.2 1.4 2.3 3.2 1.5'.split(), strict=True)))
def test_crosswalk(gr, eu):
    a = Age.parse(eu)
    assert (a, a.european, a.gilbert_rich) == (Age.parse(gr), eu, gr)
    s = 2080 + int(gr[1])
    r = 2080 + int(gr[0])
    assert (a.smolt_year(2080), a.return_year(2080), a.brood_year(r)) == (s, r, 2080)
    assert a.ocean_winters(2080) == tuple(range(s + 1, r + 1))


@pytest.mark.parametrize(('winter', 'broods'), [(2019, (2016, 2015, 2014)),
                                               (2020, (2017, 2016, 2015)),
                                               (2022, (2019, 2018, 2017))])
def test_expedition_calendar(winter, broods):
    for ordinal, brood in enumerate(broods, 1):
        a = Age(1, ordinal)
        for month in (2, 3, 4, 6):
            assert a.at_capture(winter, month) == (brood, ordinal)
        for month in (7, 12):
            assert a.at_capture(winter - 1, month) == (brood, ordinal)
        assert a.ocean_winters(brood)[-1] == winter
        assert Age(2, ordinal).at_capture(winter, 2) == (brood - 1, ordinal)
    # Unlike the inferred alternative in §2, a 2014 brood returning as 1.3
    # returns only in 2019. If it remains to 2020, it returns as 1.4.
    assert Age.parse('1.3').return_year(2014) == 2019
    assert Age.parse('1.4').return_year(2014) == 2020


@pytest.mark.parametrize('bad', ['02', '23', '2', '2.11', ' 42', 'Age .2', '1.9', 4.2])
def test_invalid_age(bad):
    with pytest.raises(ValueError):
        Age.parse(bad)


def test_no_silent_rounding_or_winter_zero():
    a = Age.parse('2.3')
    with pytest.raises(ValueError):
        a.return_year(2020.5)
    with pytest.raises(ValueError):
        a.at_capture(2020, 13)
    with pytest.raises(ValueError):
        Age(1, 0).at_capture(2020, 2)