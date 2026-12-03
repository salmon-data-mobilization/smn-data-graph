from fractions import Fraction

import pytest

from cohort import akenhead_compare as c, akenhead_extract as x, survival as s


def layout(*lines):
    header = ('Brood', 'E', 'S', 'R') * 2
    return '\n'.join(''.join(f'{v:^12}' for v in line) for line in (header, *lines))


def test_paired_blocks_preserve_missing_cells_precision_and_marker(tmp_path):
    first = ('2040', '0.025', '', '0.35', '2042', '0.020', '1.0', '0.53*')
    second = ('2041', '0.100', '1.5', '', '', '', '', '')
    rows = x.extract_layout(layout(first, second), range(2040, 2043))
    assert len(rows) == 9
    assert [(r['year'], r['series']) for r in rows if not r['printed_text']] == [(2040, 'S'), (2041, 'R')]
    assert rows[-1]['marker'] == '*' and rows[-1]['printed_text'] == '0.53'
    with pytest.raises(ValueError, match='duplicated'):
        x.extract_layout(layout(first, first), range(2040, 2043))
    with pytest.raises(ValueError, match='inventory'):
        x.extract_layout(layout(first), range(2040, 2043))
    with pytest.raises(ValueError, match='unparseable'):
        x.extract_layout(layout(first[:2] + ('4.0!',) + first[3:]), range(2040, 2043))
    for i in range(len(rows)):
        rows[i]['page'] = str(x.PAGE)
    p = tmp_path / 'reference.csv'
    s.write_csv(p, rows)
    assert c.published(p, range(2040, 2043))[2042]['R'][1] == '*'
    p.write_bytes(b'not the reference PDF')
    with pytest.raises(ValueError, match='SHA-256'):
        x.extract(p, tmp_path / 'output')


def test_exact_interval_bounds_and_noncomparable_rows():
    ratio = c.printed('R', '1.20').divide(c.printed('S', '4.0'))
    assert ratio.low == Fraction('1.195') / Fraction('4.05')
    assert ratio.high == Fraction('1.205') / Fraction('3.95')
    def status(value, ref=ratio, missing='', marker=''):
        return c.assess(value, ref, missing, marker, 'fixture')['status']
    assert status(ratio.low) == status(ratio.high) == 'within_rounding'
    assert status(ratio.low - Fraction(1, 10**20)) == 'miss'
    assert status(ratio.center, marker='*') == status(ratio.center, missing='test component') == 'censoring'
    assert status(None, None, missing='test component') == 'no_published_value'
    assert c.printed('R', '1.20').divide(c.printed('S', '0.0')) is None


def test_flags_and_all_age_numerator_follow_their_own_inputs():
    vals = {**dict.fromkeys(s.ALL_RECRUITS, Fraction(1000)), s.EFS: Fraction(10000),
            s.S1: Fraction(1000000), s.S2: Fraction(100000)}
    flags = {s.OLDER[0]: ['big_bar_flag=Affected']}
    brood = s.Brood(vals, flags)
    pub = {k: (c.printed(k, v), '') for k, v in [('E', '0.010'), ('S', '1.0'), ('R', '0.01')]}
    comp, rat = c.compare({2041: brood}, {2041: pub})
    assert len(comp) == len(rat) == 4
    assert {r['series_or_definition'] for r in comp if r['source_flags'] != 'none'} == {'R'}
    marine = [r for r in rat if r['series_or_definition'] == c.MARINE]
    assert all(r['source_flags'] == flags[s.OLDER[0]][0] for r in marine)
    assert marine[0]['ours'] == '0.013000000000'
    native = {r['series']: r for r in s.native({2041: brood})}
    assert native['comparison_all_recruits_age1']['value'] == marine[0]['ours']
    assert native['marine_age1']['source_flags'] == 'none'
    counts, listed = c.summary(comp, rat, native.values()).split('## Unexplained misses for review:')
    assert '| age1+age2 |' in counts and '| age1+age2 |' not in listed


@pytest.mark.parametrize('series,token,affected', [('E', '0.000', {c.PRODUCTIVITY}),
                         ('S', '0.0', {c.PRODUCTIVITY, c.MARINE}), ('R', '0.00', {c.MARINE})])
def test_rounded_zero_is_local_to_affected_ratios(series, token, affected):
    vals = dict.fromkeys((*s.ALL_RECRUITS, s.S1, s.S2, s.EFS), Fraction(10))
    tokens = dict(E='0.120', S='1.5', R='0.03')
    tokens[series] = token
    pub = {k: (c.printed(k, v), '') for k, v in tokens.items()}
    comp, ratios = c.compare({2042: s.Brood(vals)}, {2042: pub})
    assert len(comp) == len(ratios) == 4
    for r in ratios:
        assert (r['status'] == 'no_interval') == (r['series_or_definition'] in affected)
        if r['status'] == 'no_interval':
            assert r['reason'] == 'rounded_zero' and not r['published_low']