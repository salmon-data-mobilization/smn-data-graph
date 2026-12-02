"""Only invented table values; no report extracts in the repository."""

import pytest

from cohort import bristol_bay as bb


def test_number_row_and_calendar_scope():
    labels = ['1.2', '2.2', '2-Ocean', 'Total']
    grid = lambda lead, cols: f'{lead:<25}' + ''.join(f'{col:>12}' for col in cols)
    lines = ['Inshore run in thousands of fish', grid('System', labels), 'Kvichak River',
             grid('Number', ['9,876', '83', '17', '81']), grid('Percent', ['33'] * 4),
             'EGEGIK', 'DISTRICT', grid('Number', ['0', '71', '53', '91']), grid('Percent', ['55'] * 4)]
    meta = dict(table_label='Table Z', pdf_page_physical=77, page_label_printed='ix',
                pdf_file='invented.pdf', report='test')
    cells = list(bb.set_a(meta, lines, 2021))
    assert len(cells) == 8
    subtotal = next(c for c in cells if c['cell_id'] == 'A:2021:kvichak:2-Ocean')
    assert subtotal['value_as_printed'] == '17' and 'differs from sum' in subtotal['note']
    obs = list(bb.observations(cells))
    assert len(obs) == 4
    assert {(o['brood_year'], o['age']) for o in obs} == {(2017, '1.2'), (2016, '2.2')}
    zero = next(o for o in obs if o['value'] == '0')
    assert 'district row; no river row printed' in zero['method_detail']
    assert zero['stock'] == 'ADF&G:Egegik District'
    egegik = next(r for r in bb.coverage(cells, obs) if r['river'] == 'egegik' and r['brood_year'] == 2017)
    assert egegik['district_only_ages'] == '1.2' and egegik['ages_present'] == ''
    assert '1.2' in egegik['missing_within_window'].split()
    assert zero['unit'] == 'thousands of fish'
    assert next(o['value'] for o in obs if '9,876' in o['method_detail']) == '9876'


def test_blank_tie_and_muted_cells():
    assert bb.align('   7       8', [4, 8, 12]) == ['7', 'not printed', '8']
    assert bb.align('     7     8', [4, 8, 12]) == ['illegible', 'illegible', '8']
    assert list(bb.observations([dict(return_year_or_spawning_year=2019, value_as_printed='illegible')])) == []


def test_appendix_year_and_unit():
    lines = ['Counts by river in thousands of fish', '     Kvichak River            Naknek River',
             'Year   Lower Upper Actual   Lower Upper Actual', '2091       9    32     17      12    43     21',
             '     Egegik River             Ugashik River', 'Year   Lower Upper Actual   Lower Upper Actual',
             '2091       7    28     14      13    45     29']
    rows = list(bb.set_b2({}, lines, 2091))
    assert [(c['cell_id'], c['value_as_printed'], c['unit']) for c in rows] == [
        ('B2:2091:egegik', '14', 'thousands of fish'), ('B2:2091:kvichak', '17', 'thousands of fish')]


@pytest.mark.parametrize(('title_scale', 'unit', 'implicit'), [('', 'fish', True),
                         ('in numbers of fish', 'fish', False), ('in thousands of fish', 'thousands of fish', False)])
def test_historical_appendix_scale(title_scale, unit, implicit):
    lines = ['Escapement by river', title_scale, 'River a', 'Year      Kvichak     Egegik']
    lines.extend(f'{year}           23         34' for year in bb.BROODS)
    rows = list(bb.set_b1({}, lines))
    assert rows and all(c['unit'] == unit and ('no unit printed' in c['note']) == implicit for c in rows)
    assert {c['value_as_printed'] for c in rows} == {'23', '34'}


def test_coverage_separates_unpublished_from_missing():
    returns = [dict(set='A', river=r, return_year_or_spawning_year=2024, age_label_as_printed=age)
               for r in bb.RIVERS for age in ['1.4', '1.2']]
    row = next(r for r in bb.coverage(returns, []) if r['river'] == 'egegik' and r['brood_year'] == 2019)
    assert (row['missing_within_window'], row['censored_ages'], row['unpublished_return_years']) == ('1.2', '1.4', '2025')
    assert not row['escapement_present']


def test_refuse_unpinned_pdf_before_parsing(tmp_path):
    year = min(bb.REPORTS)
    edition, _ = bb.REPORTS[year]
    folder = tmp_path / f'adfg-fmr-{edition}-bb{year}'
    folder.mkdir()
    (folder / f'FMR{edition}.pdf').write_bytes(b'not a report')
    output = tmp_path / 'out'
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        bb.build(tmp_path, output)
    assert not output.exists()