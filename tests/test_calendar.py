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
            assert a.at_capture(winter, month, winter_ordinal=ordinal) == (brood, ordinal)
        for month in (7, 12):
            assert a.at_capture(winter - 1, month, winter_ordinal=ordinal) == (brood, ordinal)
        assert a.ocean_winters(brood)[-1] == winter
        assert Age(2, ordinal).at_capture(winter, 2, winter_ordinal=ordinal) == (brood - 1, ordinal)
    # One additional winter at sea advances both the ocean age and return year.
    assert Age.parse('1.3').return_year(2014) == 2019
    assert Age.parse('1.4').return_year(2014) == 2020


@pytest.mark.parametrize('bad', ['02', '23', '2', '2.11', ' 42', 'Age .2', '1.9', 4.2])
def test_invalid_age(bad):
    with pytest.raises(ValueError):
        Age.parse(bad)


def test_post_smolt_and_approaching_winter():
    adult = Age.parse('1.3')
    assert adult.at_capture(2042, 6, winter_ordinal=0) == (2040, 0)
    assert adult.at_capture(2042, 7, winter_ordinal=1) == (2040, 1)
    assert adult.at_capture(2043, 12, winter_ordinal=2) == (2040, 2)
    with pytest.raises(TypeError):
        adult.at_capture(2042, 6)  # final age alone cannot distinguish entry from a later winter
    with pytest.raises(ValueError):
        adult.at_capture(2042, 12, winter_ordinal=0)


def test_no_silent_rounding_or_impossible_winter():
    a = Age.parse('2.3')
    with pytest.raises(ValueError):
        a.return_year(2020.5)
    with pytest.raises(ValueError):
        a.at_capture(2020, 13, winter_ordinal=1)
    with pytest.raises(ValueError):
        Age(1, 0).at_capture(2020, 2, winter_ordinal=1)