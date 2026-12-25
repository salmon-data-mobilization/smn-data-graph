"""How a build chooses: judging, counting, the number test, overlap, joins, terms and refusals (section 8).

To save time, several cases share one small invented workspace and one build. Each case has its own sources and its own
numbers, so that no case can change another one.
"""

import json
from collections import Counter
from decimal import Decimal
from itertools import permutations

import pytest
from question_package_helpers import (CATCH, LENGTH, RECRUITS, SHARE, SNAPSHOT, WEIGHT, assert_fault, assert_passes,
                                      copy_fixture, make_workspace, need, network, numbers,  # noqa: F401
                                      question, record, series, source, total, whole)

SMN = 'https://w3id.org/smn/'
GCDFO = 'https://w3id.org/gcdfo/salmon#'


# --- Step 1: judge the records ----------------------------------------------------------------------------------------

def test_each_reason_for_a_refusal_is_true_and_complete(tmp_path):
    """Three kinds of conflict have three texts, and a record with two conflicts names both."""
    lengths = {'total-length': {'length_type': 'total'}, 'other-length': {'length_type': '!tip of snout to hip'},
               'no-length': {'length_type': '?'}, 'two-faults': {'length_type': '?', 'sex': 'female'}}
    sources = {name: source([['P', 1990, 501 + step]], record(base=LENGTH, **facets))
               for step, (name, facets) in enumerate(lengths.items())}
    sources['fork-length'] = source([['P', 1990, 601]], record(base=LENGTH))
    refuse = [{'record': f'{name}/count', 'facets': [facet for facet in ('sex', 'length_type') if facet in facets]}
              for name, facets in lengths.items()]
    ask = question('size', [need(base=LENGTH, length_type='fork', sex='both')], ['fork-length/count'], refuse)
    workspace = make_workspace(tmp_path, sources, [ask])
    package = assert_passes(workspace.build('size')).package
    reasons = {name: package.decision(f'{name}/count')['reason'] for name in lengths}
    assert 'length_type: needs fork, source says total' in reasons['total-length']
    assert ('length_type: the record says "tip of snout to hip", which the closed list does not have'
            in reasons['other-length'])
    assert 'length_type: not stated by the source' in reasons['no-length']
    assert 'sex: needs both, source says female' in reasons['two-faults']
    assert 'length_type: not stated by the source' in reasons['two-faults']
    assert all('refused' in package.decision(f'{name}/count')['verdict'].lower() for name in lengths)
    assert 'refused' not in package.decision('fork-length/count')['verdict'].lower()

    text = assert_passes(workspace.check('size')).text
    for name in lengths:
        assert f'{name}/count' in text
    assert 'length_type: needs fork, source says total' in text
    assert not whole(501).search(text) and not whole(601).search(text)


def test_reason_with_a_semicolon_is_one_row_of_left_out(tmp_path):
    """The words of a source can hold `; `, which also stands between two reasons."""
    words = 'seen from the air; nobody says by whom'
    sources = {'plain': source([['P', 1990, 501]]), 'words': source([['P', 1990, 701]], record(sex=f'!{words}'))}
    ask = question('one', [need(sex='both')], ['plain/count'], [{'record': 'words/count', 'facets': ['sex']}])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('one')).package
    row, = package.left_out('words/count')
    assert words in row['reason'] and row['rows'] == '1'


def test_not_stated_and_other_words_are_accepted_only_if_the_question_says_so(tmp_path):
    """`"?"` in the list accepts `not stated`. `"any"` accepts everything. There is no third way."""
    sources = {'plain': source([['P', 1990, 501]]), 'silent': source([['P', 1990, 601]], record(sex='?')),
               'words': source([['P', 1990, 701]], record(sex='!males seen from the air'))}
    questions = [question(name, [need(sex=accepts)], [f'{one}/count' for one in use],
                          [{'record': f'{one}/count', 'facets': ['sex']} for one in sources if one not in use])
                 for name, accepts, use in (('one', 'both', ['plain']), ('two', ['both', '?'], ['plain', 'silent']),
                                            ('three', 'any', ['plain', 'silent', 'words']))]
    workspace = make_workspace(tmp_path, sources, questions)
    used = {one['id']: sorted({row['source'] for row in
                               assert_passes(workspace.build(one['id'])).package.table('fish')}) for one in questions}
    assert used == {'one': ['plain'], 'two': ['plain', 'silent'], 'three': ['plain', 'silent', 'words']}


def test_year_bases_have_no_hidden_equivalence(tmp_path):
    """`return` and `survey` can be the same year. A question that accepts both must say so."""
    sources = {'back': source([['P', 1990, 501]], record(year_basis='return')),
               'seen': source([['P', 1990, 601]], record(year_basis='survey'))}
    refuse = [{'record': 'seen/count', 'facets': ['year_basis']}]
    workspace = make_workspace(tmp_path, sources, [
        question('one', [need(year_basis='return')], ['back/count'], refuse),
        question('both', [need(year_basis=['return', 'survey'])], ['back/count', 'seen/count'])])
    package = assert_passes(workspace.build('one')).package
    assert [row['value'] for row in package.table('fish')] == ['501']
    assert 'year_basis: needs return, source says survey' in package.decision('seen/count')['reason']
    package = assert_passes(workspace.build('both')).package
    assert [(row['value'], row['year_basis']) for row in package.table('fish')] == [('501', 'return'),
                                                                                  ('601', 'survey')]


def test_unit_that_the_source_does_not_state_is_refused(tmp_path):
    sources = {'plain': source([['P', 1990, 501]]), 'bare': source([['P', 1990, 601]], record(unit='?'))}
    refuse = [{'record': 'bare/count', 'facets': ['unit']}]
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['plain/count'], refuse)])
    package = assert_passes(workspace.build('all')).package
    assert 'unit: not stated by the source' in package.decision('bare/count')['reason']


def test_unit_without_a_listed_factor_is_refused_and_never_gets_the_factor_1(tmp_path):
    """Catch in fish and catch in kg are a normal pair. One workspace could not hold both: each stopped the other."""
    sources = {'number': source([['P', 1990, 501]], record(base=CATCH)),
               'weight': source([['P', 1990, 601]], record(base=CATCH, unit='kg'))}
    refuse = [{'record': 'weight/count', 'facets': ['unit']}]
    workspace = make_workspace(tmp_path, sources, [
        question('number', [need(base=CATCH)], ['number/count'], refuse),
        question('weight', [need(base=CATCH, unit='kg')], ['weight/count'],
                 [{'record': 'number/count', 'facets': ['unit']}])])
    package = assert_passes(workspace.build('number')).package
    assert package.decision('weight/count')['reason'] == 'unit: needs fish, source says kg'
    assert '- weight/count: unit: needs fish, source says kg' in package.readme.splitlines()
    assert [row['value'] for row in package.table('fish')] == ['501']
    package = assert_passes(workspace.build('weight')).package
    assert package.decision('number/count')['reason'] == 'unit: needs kg, source says fish'
    assert [(row['value'], row['unit']) for row in package.table('fish')] == [('601', 'kg')]


def test_need_that_accepts_only_what_is_not_stated_gives_a_reason_that_reads_well(tmp_path):
    """The reason was `sex: needs , source says female`."""
    sources = {'silent': source([['P', 1990, 501]], record(sex='?')),
               'female': source([['P', 1990, 601]], record(sex='female'))}
    ask = question('one', [need(sex='?')], ['silent/count'], [{'record': 'female/count', 'facets': ['sex']}])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('one')).package
    assert package.decision('female/count')['reason'] == ('sex: needs a source that does not state it, '
                                                          'source says female')


# --- Step 1: expectations and refusals --------------------------------------------------------------------------------

@pytest.mark.parametrize('expect, words', [
    ({'use': ['plain/count', 'empty/count'], 'no_near_miss': 'x'}, ['empty/count']),
    ({'use': ['plain/count', 'female/count'], 'no_near_miss': 'x'}, ['female/count']),
    ({'use': ['plain/count'], 'refuse': [{'record': 'empty/count', 'facets': ['sex']}]}, ['empty/count']),
    ({'use': ['plain/count'], 'refuse': [{'record': 'female/count', 'facets': ['origin']}]}, ['female/count', 'sex']),
    ({'use': ['plain/count'], 'refuse': [{'record': 'female/count', 'facets': ['sex', 'origin']}]},
     ['female/count', 'sex']),
    ({'use': [], 'none': 'Nobody counts them.'}, ['none']),
], ids=['use gives no row', 'use is refused', 'refuse is accepted', 'other facet', 'one facet too many', 'not none'])
def test_build_stops_if_an_expectation_fails(tmp_path, expect, words):
    """The expectations are the test of the question. A test that passes for a wrong reason is no test."""
    sources = {'plain': source([['P', 1990, 501]]), 'empty': source([['P', 1990, '']]),
               'female': source([['P', 1990, 601]], record(sex='female'))}
    ask = question('all', [need(sex='both')], []) | {'expect': expect}
    other = question('other', [need(sex='female')], ['female/count'])  # so that each record has a question
    workspace = make_workspace(tmp_path, sources, [ask, other])
    result = workspace.build('all')
    assert_fault(result, *words)
    assert not result.package.folder.exists()


def test_refusal_names_the_need_and_every_reason_and_installs_nothing(tmp_path):
    """`No data` had exit code 0 in an earlier program and looked like an answer."""
    sources = {'plain': source([['P', 1990, 501]]), 'young': source([['P', 1990, '']], record(base=RECRUITS))}
    ask = question('pair', [need('spawners'), need('children', base=RECRUITS)], ['plain/count'])
    workspace = make_workspace(tmp_path, sources, [ask])
    result = workspace.build('pair')
    assert result.code == 2, result.text
    assert 'children' in result.text and 'young/count' in result.text and not whole(501).search(result.text)
    assert not list(workspace.packages.iterdir())


def test_expected_refusal_ends_with_exit_code_0(tmp_path):
    workspace = copy_fixture(tmp_path)
    result = assert_passes(workspace.build('hatchery-spawners'))
    for name, reason in (('coast-digest/spawners', 'origin: needs hatchery, source says all'),
                         ('river-office/total-spawners', 'origin: not stated by the source')):
        assert reason in result.text[result.text.index(name):], result.text
    assert not list(workspace.packages.iterdir())


@pytest.mark.parametrize('use', [['a/count'], []])
def test_refused_question_shows_the_reason_of_every_record_of_the_property(tmp_path, use):
    """The program stopped with `no question needs this record`, and nobody saw why the records do not fit."""
    ask = question('all', [need(adjustment='none')], use)
    ask['expect'] = ask['expect'] if use else {'use': [], 'none': 'No source states it.'}
    sources = {name: source([['P', 1990, 41 + step]], record(adjustment=said))
               for step, (name, said) in enumerate({'a': '?', 'b': 'effective'}.items())}
    workspace = make_workspace(tmp_path, sources, [ask])
    lines = assert_passes(workspace.check('all')).out.splitlines()
    assert any('a/count: refused: adjustment: not stated by the source' in line for line in lines), lines
    assert any('b/count: refused: adjustment: needs none, source says effective' in line for line in lines), lines
    result = workspace.build('all')
    assert result.code == (2 if use else 0) and 'b/count: refused: adjustment' in result.text


def test_question_with_none_shows_every_record_also_if_a_row_decides(tmp_path):
    """Source `a` fits by its record and has no chum in its rows. `check` then wanted `b` out of the workspace."""
    rows = [['P', 1990, 'sockeye', 41], ['P', 1991, 'pink', 42]]
    sources = {'a': source(rows, record(keys={'species': 'kind'}), columns=('pop', 'year', 'kind', 'n')),
               'b': source([['P', 1990, 43]])}
    ask = question('all', [need(species=['chum'])], [])
    ask['expect'] = {'use': [], 'none': 'No source has chum.'}
    result = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all'))
    assert 'a/count: accepted, but no row is used: species not accepted 2' in result.text
    assert 'b/count: refused: species' in result.text


def test_row_whose_species_is_not_stated_is_not_called_another_species(tmp_path):
    """The reading sheet said `other species` for four years of sockeye whose species cell is blank."""
    fish = ['sockeye'] * 6 + [''] * 4 + ['chum'] * 2
    rows = [[*row, one] for row, one in zip(series('Bear', numbers(1001)), fish, strict=True)]
    sources = {'a': source(rows, record(keys={'species': 'kind'}), columns=('pop', 'year', 'n', 'kind'))}
    ask = question('all', [need(species=['sockeye'])], ['a/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    assert package.counts('a/count') == {'species': 6, 'used': 6}
    silent, another = (f'species not accepted: {why}'
                       for why in ('not stated by the source', 'the source states another one'))
    assert {(row['species'], row['reason'], row['rows']) for row in package.provenance('left_out.csv')} == {
        ('not_stated', silent, '4'), ('chum', another, '2')}
    assert f'refused: {silent}: 4 rows; {another}: 2 rows. See left_out.csv' in package.readme


@pytest.mark.parametrize('case', ['closed', 'only a header'])
def test_record_without_an_open_row_says_so(tmp_path, case):
    """The reason was empty: `accepted, but no row is used: ;`."""
    hold = {'where': '"pop" = \'P\'', 'rows': 2, 'open_columns': [], 'why': 'Closed for a test.'}
    none = source([['P', 1990, 41], ['P', 1991, 42]], holds=[hold]) if case == 'closed' else source([])
    words = 'accepted, but no row is used: no open row' + (': holds close all its rows' if case == 'closed' else '')
    alone = make_workspace(tmp_path / 'alone', {'a': none}, [question('all', [need()], ['a/count'])]).build('all')
    assert alone.code == 2 and f'fish: a/count: {words}; digest ' in alone.text
    sources = {'a': none, 'b': source([['Q', 1990, 43]])}
    workspace = make_workspace(tmp_path / 'both', sources, [question('all', [need()], ['b/count'])])
    package = assert_passes(workspace.build('all')).package
    assert f'- a/count: {words}' in package.readme.splitlines()
    assert words.endswith(package.decision('a/count')['reason']) and package.decision('a/count')['reason']
    assert [one['id'] for one in package.provenance_json('records.json')] == ['a/count', 'b/count']
    assert [row['source'] for row in package.provenance('sources.csv')] == ['a', 'b']


def test_record_in_use_that_does_not_fit_shows_its_reason(tmp_path):
    """`check` said that no question needs the record, although the question names it, and gave no reason."""
    sources = {'a': source(series('P', numbers(5001))),
               'b': source(series('Q', numbers(7001)), record(origin='natural'))}
    ask = question('all', [need(origin='all')], ['a/count', 'b/count'])
    workspace = make_workspace(tmp_path / 'named', sources, [ask])
    line, = [line for line in assert_passes(workspace.check('all')).out.splitlines() if 'fish: b/count' in line]
    assert 'refused: origin: needs all, source says natural' in line
    assert_fault(workspace.build('all'), 'expect', 'b/count', 'gives no row')
    other = {**sources, 'c': source(series('R', numbers(8001)), record(origin='hatchery'))}
    result = make_workspace(tmp_path / 'not-named', other, [ask]).check()
    assert_fault(result, 'records/c.toml', 'no question needs this record')
    assert 'records/b.toml' not in result.text


def test_record_of_another_property_in_use_is_a_fault_of_the_question(tmp_path):
    """`check` named the record file and said that no question needs the record, although the question names it."""
    sources = {'a': source(series('P', numbers(5001)), record(base=CATCH)), 'b': source(series('Q', numbers(7001)))}
    ask = question('all', [need(base=CATCH)], ['a/count', 'b/count'])
    for number, others in enumerate(([], [question('other', [need()], ['b/count'])])):
        result = make_workspace(tmp_path / str(number), sources, [ask, *others]).check()
        assert_fault(result, 'questions/all.toml', 'expect', 'use', "'b/count'", 'not a record of the property')
        assert 'no question needs' not in result.text and 'records/b.toml' not in result.text


# --- Step 2: rows and counts ------------------------------------------------------------------------------------------

def groups_workspace(folder):
    """One record whose rows end in each group of step 2. Some rows have two reasons: the first one counts."""
    twin = numbers(3001)
    rows = [
        ['Left', 1990, 'SK', 'F', 'W', 101, 'test'], ['Left', 1991, 'SK', 'F', 'W', '', 'test'],
        ['Blank', 1990, 'SK', 'F', 'W', '', ''], ['Blank', '', 'SK', 'F', 'W', 'n/a', ''],
        ['Undated', '', 'SK', 'F', 'W', 103, ''], ['Undated', '', 'CO', 'F', 'W', 104, ''],
        ['Other', 1990, 'CO', 'F', 'W', 105, ''], ['Other', 1991, 'MX', 'M', 'W', 106, ''],
        ['Other', 1992, '', 'F', 'W', 107, ''],
        ['Male', 1990, 'SK', 'M', 'H', 108, ''], ['Male', 1991, 'SK', '', 'W', 109, ''],
        ['Tame', 1990, 'SK', 'F', 'H', 110, ''],
        *[['Twin', 1990 + step, 'SK', 'F', 'W', value, ''] for step, value in enumerate(twin)],
        ['Small', 1990, 'SK', 'F', 'W', 112, ''], ['Inside', 1990, 'SK', 'F', 'W', 113, ''],
        ['Used', 1990, 'SOCKEYE', 'F', 'W', 114, ''], ['Used', 1991, 'SK', 'F', 'W', 0, '']]
    codes = {'species': {'SK': 'sockeye', 'CO': 'coho', 'MX': 'other'}, 'sex': {'F': 'female', 'M': 'male'},
             'origin': {'W': 'natural', 'H': 'hatchery'}}
    keys = {'species': 'species'}
    main = record(sex='=sex', origin='=origin', codes=codes, keys=keys, row='one line of the book',
                  leave_out={'where': '"note" = \'test\'', 'why': 'A test of the crew.'})
    sources = {
        'main': source(rows, main, columns=('pop', 'year', 'species', 'sex', 'origin', 'n', 'note')),
        'label': source(series('Double', twin)),
        'whole': source([['Small', 1990, 50], ['Inside', 1990, 500]], record(sex='female', origin='natural'))}
    ask = question('wild', [need(sex='female', origin='natural', species=['sockeye'])],
                   ['main/count', 'whole/count'], [{'record': 'label/count', 'facets': ['sex', 'origin']}])
    rule = {'part': ['main/count'], 'whole': 'whole/count', 'on': ['population', 'species', 'year'], 'why': 'A total.'}
    return make_workspace(folder, sources, [ask], [rule])


@pytest.fixture(scope='module')
def grouped(tmp_path_factory, network):  # noqa: F811
    return assert_passes(groups_workspace(tmp_path_factory.mktemp('groups')).build('wild')).package


def test_each_row_is_in_exactly_one_group(grouped):
    expected = {'left_out': 2, 'missing': 2, 'no_year': 2, 'species': 3, 'facet': 3, 'contradicted': 12,
                'larger': 1, 'inside': 1, 'used': 2}
    assert grouped.counts('main/count') == expected
    assert sum(expected.values()) == 28  # the number of rows of the table
    assert grouped.counts('whole/count') == {'larger': 1, 'used': 1}


def test_left_out_csv_gives_the_same_counts_with_names_and_years(grouped):
    def facets(population):
        """The rows and the facet of the rows that the question does not accept."""
        rows = [row for row in grouped.left_out('main/count') if row['population'] == population]
        return total(rows), {facet for facet in ('sex', 'origin') for row in rows if facet in row['reason']}

    assert facets('Male') == (2, {'sex'}), 'one of them is also of hatchery origin: only the first facet is named'
    assert facets('Tame') == (1, {'origin'})
    assert total(grouped.left_out('main/count', 'no year')) == 2
    left, = [row for row in grouped.left_out('main/count') if row['population'] == 'Left']
    assert (left['species'], left['rows'], left['years']) == ('sockeye', '2', '1990-1991')
    assert 'left out' in left['reason'] or 'A test of the crew.' in left['reason']
    inside, = grouped.left_out('main/count', 'inside')
    assert (inside['population'], inside['species'], inside['rows'], inside['years']) == ('Inside', 'sockeye', '1',
                                                                                          '1990')
    larger = [row for row in grouped.provenance('left_out.csv') if 'parts larger than their whole' in row['reason']]
    assert {(row['record'], row['population']) for row in larger} == {('main/count', 'Small'), ('whole/count', 'Small')}


def test_contradicted_rows_name_the_other_side(grouped):
    rows = grouped.left_out('main/count', 'label/count', 'Double', 'sex')
    assert total(rows) == 12
    years = {row['years'] for row in rows}
    assert len(years) == 1 and '1990' in min(years) and '2001' in min(years) and '1995' not in min(years)


def test_used_rows_keep_the_zero_and_the_printed_species_in_any_case(grouped):
    rows = [(row['population'], row['year'], row['species'], row['value']) for row in grouped.table('fish')
            if row['record'] == 'main/count']
    assert rows == [('Used', '1990', 'sockeye', '114'), ('Used', '1991', 'sockeye', '0')]


def test_missing_marks_are_missing_and_never_zero(tmp_path):
    cells = ['', 'NA', 'n/a', 'NULL', 'nd', '.', ' ', 'Na', '0']
    workspace = make_workspace(tmp_path, {'alpha': source(series('P', cells))},
                               [question('all', [need()], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    assert [(row['value'], row['source_record']) for row in package.table('fish')] == [('0', '10')]
    assert package.counts('alpha/count') == {'missing': 8, 'used': 1}


def test_numbers_are_read_exactly(tmp_path):
    """The printed cell stays as it is; `value` is the number that it states."""
    cells = {'1,234': 1234, '1,234,567.5': 1234567.5, '+17': 17, '12.10': 12.1, '1e3': 1000, '2.5E-1': 0.25, '007': 7}
    workspace = make_workspace(tmp_path, {'alpha': source(series('P', list(cells)))},
                               [question('all', [need()], ['alpha/count'])])
    rows = assert_passes(workspace.build('all')).package.table('fish')
    assert [row['printed_value'] for row in rows] == list(cells)
    assert [float(row['value']) for row in rows] == list(cells.values())


def test_units_are_converted_with_exact_decimals(tmp_path):
    """The product is made with decimals and rounded one time, so that no digit comes from the program."""
    cases = {'heavy': (WEIGHT, 'lb', 'kg', '0.45359237', ['7.5', '12345678.91', '0.1']),
             'long': (LENGTH, 'cm', 'mm', '10', ['12.10', '55.3']),
             'share': (SHARE, 'percent', 'proportion', '0.01', ['25', '0.7', '100'])}
    sources = {name: source(series('P', cells), record(base=base, unit=printed))
               for name, (base, printed, _, _, cells) in cases.items()}
    needs = [need(name, base=base, unit=asked) for name, (base, _, asked, _, _) in cases.items()]
    workspace = make_workspace(tmp_path, sources, [question('all', needs, [f'{name}/count' for name in cases])])
    package = assert_passes(workspace.build('all')).package
    for name, (_, printed, asked, factor, cells) in cases.items():
        rows = package.table(name)
        assert [float(row['value']) for row in rows] == [float(Decimal(cell) * Decimal(factor)) for cell in cells]
        assert {(row['printed_unit'], row['unit']) for row in rows} == {(printed, asked)}
        assert [row['printed_value'] for row in rows] == cells
    assert package.table('heavy')[0]['value'] == '3.401942775'
    assert package.table('share')[0]['value'] == '0.25'


@pytest.mark.parametrize('printed, asked, cell, value', [
    ('lb', 'kg', '9696032830322.975555466795', '4398046511104.007'),
    ('kg', 'kg', '1.00000000000000011102230246251', '1')])
def test_number_with_many_digits_is_rounded_one_time(tmp_path, printed, asked, cell, value):
    """Decimal rounds a product to 28 digits. A second rounding, to a double, then gave the wrong neighbour."""
    workspace = make_workspace(tmp_path, {'alpha': source([['P', 1990, cell]], record(base=WEIGHT, unit=printed))},
                               [question('all', [need(base=WEIGHT, unit=asked)], ['alpha/count'])])
    row, = assert_passes(workspace.build('all')).package.table('fish')
    assert (row['printed_value'], row['value']) == (cell, value)


def test_bytes_of_the_table_are_read_with_care(tmp_path):
    """A byte-order mark, a name with a comma and quotes, a line break inside a cell, and a file in latin-1."""
    first = '\ufeffpop,year,n,note\n"B, ""x""",1990,"1,234","two\nlines"\nPlain,1991,51,\n'.encode('utf-8')
    second = 'pop,year,n\nRivi\u00e8re,1990,61\n'.encode('latin-1')
    sources = {'alpha': source([], record(keys={'flag': 'note'}), data=first), 'beta': source([], data=second)}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['alpha/count', 'beta/count'])])
    rows = assert_passes(workspace.build('all')).package.table('fish')
    assert [(row['population'], row['printed_value'], row['value'], row['source_record']) for row in rows] == [
        ('B, "x"', '1,234', '1234', '2'), ('Plain', '51', '51', '3'), ('Rivi\u00e8re', '61', '61', '2')]


def test_two_readers_agree_on_the_rows_or_the_build_stops(tmp_path):
    """In a file with one column, a blank line is a row for one reader and no row for the other."""
    keys = {'population': '=P', 'year': '=1990'}
    made = source([], record(keys=keys, row='one fish'), data=b'n\n51\n\n61\n')
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    result = workspace.build('all')
    if result.code == 0:
        rows = [(row['source_record'], row['value']) for row in result.package.table('fish')]
        assert rows in ([('2', '51'), ('3', '61')], [('2', '51'), ('4', '61')])
    else:
        assert_fault(result, 'alpha', 'row')
        assert not result.package.folder.exists()


# --- Step 3: the number test ------------------------------------------------------------------------------------------

SMOLTS = {'stage': 'smolt', 'maturity': '?', 'year_basis': 'outmigration'}
# name: facets of side a, facets of side b, facets in contradiction (none: both sides stay and are marked)
MEANINGS = {
    'sex': ({}, {'sex': 'female'}, ['sex']),
    'two-facets': ({}, {'sex': 'female', 'adjustment': 'effective'}, ['sex', 'adjustment']),
    'origin': ({'origin': 'natural'}, {'origin': 'hatchery'}, ['origin']),
    'statistic': ({}, {'statistic': 'mean'}, ['statistic']),
    'property': ({}, {'base': RECRUITS, 'maturity': 'adults', 'year_basis': 'return'}, ['property', 'stage']),
    'fishery': ({'base': CATCH}, {'base': CATCH, 'fishery': 'sport'}, ['fishery']),
    'recruit-year': ({'base': RECRUITS}, {'base': RECRUITS, 'year_basis': 'return'}, ['year_basis']),
    # Return year and calendar year are the same year only for fish in the river, not for recruits.
    'at-sea': ({'base': RECRUITS, 'year_basis': 'return'}, {'base': RECRUITS, 'year_basis': 'calendar'},
               ['year_basis']),
    'only-jacks': ({}, {'maturity': 'jacks'}, ['maturity']),
    'smolt-brood': (SMOLTS, SMOLTS | {'year_basis': 'brood'}, ['year_basis']),
    # The year in which the smolts went to sea is the calendar year in which somebody counted them.
    'smolt-year': (SMOLTS, SMOLTS | {'year_basis': 'calendar'}, []),
    # "Not stated" on both sides, or the same words of our own, is not the same stage and not the same sex.
    'no-stage': ({'stage': '?'}, {'stage': '?', 'year_basis': 'return'}, ['year_basis']),
    'no-sex': ({'sex': '?'}, {'sex': '?', 'adjustment': 'effective'}, ['adjustment']),
    'word-sex': ({'sex': '!large fish'}, {'sex': '!large fish', 'adjustment': 'effective'}, ['adjustment']),
    'not-stated': ({}, {'sex': '?'}, []),
    'other-words': ({}, {'sex': '!males seen from the air'}, []),
    'run': ({}, {'stage': 'run'}, []),
    'returning': ({'stage': 'run'}, {'stage': 'returning_adult'}, []),
    'return-year': ({}, {'year_basis': 'return'}, []),
    'survey-year': ({'year_basis': 'calendar'}, {'year_basis': 'survey'}, []),
    'jacks': ({}, {'maturity': 'all'}, []),
    'egg-loss': ({'sex': 'female'}, {'sex': 'female', 'adjustment': 'effective'}, []),
    'scale': ({}, {'scale': 'relative', 'made_by': 'modelled'}, []),
}


def ladder(step):
    """A start number for each case. Two cases differ by 35% in each year, so they never look the same."""
    return 100 * 1.35 ** step


@pytest.fixture(scope='module')
def meanings(tmp_path_factory, network):  # noqa: F811
    """Two sources for each case. They print the same 12 numbers under different population names."""
    sources = {}
    for step, (name, (left, right, _)) in enumerate(MEANINGS.items()):
        values = numbers(ladder(step))
        sources[f'{name}-a'] = source(series(f'{name} north', values), record(**left))
        sources[f'{name}-b'] = source(series(f'{name} south', values), record(**right))
    # Every catch and every recruit of the cases is contradicted. Without a free row the build would be a refusal.
    sources['free-catch'] = source([['Free', 1990, 77]], record(base=CATCH))
    sources['free-children'] = source([['Free', 1990, 78]], record(base=RECRUITS))
    needs = [need('fish', stage=['spawner', 'run', 'returning_adult', 'smolt', '?']), need('catch', base=CATCH),
             need('children', base=RECRUITS)]
    ask = question('all', needs, ['not-stated-a/count', 'not-stated-b/count'])
    return assert_passes(make_workspace(tmp_path_factory.mktemp('meanings'), sources, [ask]).build('all')).package


@pytest.mark.parametrize('name', [name for name, case in MEANINGS.items() if case[2]])
def test_same_numbers_with_another_meaning_leave_both_sides_out(meanings, name):
    """The program cannot know which label is wrong, so it uses neither and names the facets."""
    for side, other, place in ((f'{name}-a', f'{name}-b', 'south'), (f'{name}-b', f'{name}-a', 'north')):
        assert meanings.counts(f'{side}/count') == {'contradicted': 12}
        facets = 'another ' + ', '.join(MEANINGS[name][2])  # the id of a record can have the name of a facet
        rows = meanings.left_out(f'{side}/count', f'{other}/count', f'{name} {place}', facets)
        assert total(rows) == 12
    assert not any(row['source'].startswith(f'{name}-') for table in ('fish', 'catch', 'children')
                   for row in meanings.table(table))


def test_same_numbers_in_another_unit_leave_both_sides_out(tmp_path):
    """A catch in kilograms and a catch in grams cannot be the same numbers."""
    sources = {'kilo': source(series('North', numbers(300)), record(base=CATCH, unit='kg')),
               'gram': source(series('South', numbers(300)), record(base=CATCH, unit='g')),
               'free': source([['Free', 1990, 77]], record(base=CATCH, unit='kg'))}
    ask = question('all', [need(base=CATCH, unit='kg')], ['free/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    for name in ('kilo', 'gram'):
        assert package.counts(f'{name}/count') == {'contradicted': 12}
        assert total(package.left_out(f'{name}/count', 'unit')) == 12


@pytest.mark.parametrize('more, groups', [('', {'contradicted': 10}), ('1', {'used': 10})])
def test_difference_of_exactly_half_a_percent_is_equal(tmp_path, more, groups):
    """As floats, 204 - 202.98 is more than 0.5% of 204, so ten such years were ten different numbers."""
    whole_numbers = [204, 205, 206, 207, 208, 209, 211, 212, 213, 214]
    less = [f'{Decimal(number) * Decimal("0.995"):.3f}' for number in whole_numbers]
    if more:  # one step more than 0.5%, too small to see in a float
        less = [f'{Decimal(cell) - Decimal("1e-16")}' for cell in less]
    sources = {'aa': source(series('P', whole_numbers)), 'bb': source(series('Q', less), record(sex='female')),
               'free': source([['Free', 1990, 77]])}
    package = assert_passes(make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])]).build(
        'all')).package
    assert package.counts('aa/count') == package.counts('bb/count') == groups


def test_copy_that_is_printed_in_another_unit_is_not_found(tmp_path):
    """The test compares the numbers as printed, and the manual says so: the same catch in kg and in lb names no copy.

    The two series have the same numbers in the column `value`, with two meanings, and both stay.
    """
    values = numbers(1000)
    pounds = [[place, year, f'{value / 0.45359237:.2f}'] for place, year, value in series('North', values)]
    sources = {'kilo': source(series('North', values), record(base=CATCH, unit='kg')),
               'pound': source(pounds, record(base=CATCH, unit='lb', fishery='commercial')),
               'free': source([['Free', 1990, 77]], record(base=CATCH, unit='kg'))}
    ask = question('all', [need(base=CATCH, unit='kg')], ['free/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    kilo, pound = (package.rows_of('fish', f'{name}/count') for name in ('kilo', 'pound'))
    assert [float(row['value']) for row in kilo] == values
    assert [float(row['value']) for row in pound] == pytest.approx(values, rel=1e-4)
    for name in ('kilo', 'pound'):
        assert package.counts(f'{name}/count') == {'used': 12}
        assert package.population(f'{name}/count', 'North')[7] == 'no copy found'
    assert {row['same_numbers_as'] for row in kilo + pound} == {'no copy found'}


@pytest.mark.parametrize('name', [name for name, case in MEANINGS.items() if not case[2]])
def test_differences_that_are_no_contradiction_only_mark_the_rows(meanings, name):
    for side, other, place in ((f'{name}-a', f'{name}-b', 'south'), (f'{name}-b', f'{name}-a', 'north')):
        assert meanings.counts(f'{side}/count') == {'used': 12}
        marks = {row['same_numbers_as'] for row in meanings.rows_of('fish', f'{side}/count')}
        assert marks == {f'{other}/count | {name} {place} (12 of 12 years)'}


# name: years with the same number, years with another number, text on the rows
LINKS = {
    'ten': (10, 0, '10 of 10'), 'eleven': (10, 1, '10 of 11'), 'nine': (9, 0, '9 of 9'), 'five': (5, 0, '5 of 5'),
    'half': (5, 5, '5 of 10'), 'thirteen': (13, 12, '13 of 25'),
    'four': (4, 0, None), 'under-half': (5, 6, None), 'twelve': (12, 13, None),
}


def special_pairs():
    """Pairs of rows for the limits of the number test: (rows a, rows b, text on the rows or None)."""
    base = numbers(5_000_001)
    round_numbers = [6_000_000 + 50_000 * step for step in range(12)]
    few = [7_000_001, 7_300_001, 7_600_001, 7_900_001] * 3
    three = [8_000_000 + 100_000 * step + (7 if step < 3 else 0) for step in range(12)]
    two = [12_000_000 + 100_000 * step + (7 if step < 2 else 0) for step in range(12)]
    close = numbers(9_000_101)
    twice = numbers(11_000_001)
    return {
        'small': (list(range(9, 21)), list(range(9, 21)), None),
        'zero': ([0] * 12, [0] * 12, None),
        'round': (round_numbers, round_numbers, None),
        'four-values': (few, few, None),
        'three-odd': (three, three, '12 of 12'),
        'two-odd': (two, two, None),
        'near': (close, [round(number * 1.004) for number in close], '12 of 12'),
        'not-near': (numbers(10_000_001), [round(number * 1.006) for number in numbers(10_000_001)], None),
        'repeated': (series('repeated north', twice) + series('repeated north', twice[:4]), twice, '8 of 8'),
        'one-number': (base, base, '12 of 12'),
        # Early years are rounded in both sources, and later years are not the same: the equal years show no copy.
        'rounded-years': ([13_000_000 + 50_000 * step for step in range(20)] + numbers(14_500_001, 10),
                          [13_000_000 + 50_000 * step for step in range(20)] + numbers(16_500_001, 10), None),
    }


@pytest.fixture(scope='module')
def links(tmp_path_factory, network):  # noqa: F811
    sources = {}
    for step, (name, (same, other, _)) in enumerate(LINKS.items()):
        values = numbers(ladder(step + 6), same + other)
        copied = [value if place < same else round(value * 1.1) for place, value in enumerate(values)]
        sources[f'{name}-a'] = source(series(f'{name} north', values))
        sources[f'{name}-b'] = source(series(f'{name} south', copied))
    for name, (left, right, _) in special_pairs().items():
        left = left if isinstance(left[0], list) else series(f'{name} north', left)
        sources[f'{name}-a'] = source(left, record(row='one visit'))
        sources[f'{name}-b'] = source(series(f'{name} south', right), record(row='one visit'))
    ask = question('all', [need()], ['ten-a/count', 'four-a/count'])
    return assert_passes(make_workspace(tmp_path_factory.mktemp('links'), sources, [ask]).build('all')).package


@pytest.mark.parametrize('name, text', [(name, case[2]) for name, case in (LINKS | special_pairs()).items()])
def test_limits_of_the_number_test(links, name, text):
    """Small, round and few numbers are the same by chance. A partial copy is shown with its years."""
    for side, other, place in ((f'{name}-a', f'{name}-b', 'south'), (f'{name}-b', f'{name}-a', 'north')):
        marks = {row['same_numbers_as'] for row in links.rows_of('fish', f'{side}/count')}
        assert marks == {f'{other}/count | {name} {place} ({text} years)' if text else 'no copy found'}


def test_populations_csv_tells_a_copy_from_no_copy_and_from_not_testable(links):
    assert 'eleven-b/count | eleven south (10 of 11 years)' in links.population('eleven-a/count', 'eleven north')
    assert 'no copy found' in links.population('twelve-a/count', 'twelve north')
    assert 'not testable' in links.population('small-a/count', 'small north')
    assert 'not testable' in links.population('four-a/count', 'four north')


@pytest.fixture(scope='module')
def series_cases(tmp_path_factory, network):  # noqa: F811
    """What a series is: one record, one population and one species. Each case has its own sources."""
    two_species = ('pop', 'year', 'species', 'n')
    by_species = {'keys': {'species': 'species'}, 'codes': {'species': {'S': 'sockeye', 'C': 'chum'}}}
    first, second, third = numbers(201), numbers(4001), numbers(9001)
    fish = [['Nessa', 1990 + step, 'S', value] for step, value in enumerate(first)]
    chum = [['Nessa', 1990 + step, 'C', value] for step, value in enumerate(second)]
    other_chum = [['Nessa', 1990 + step, 'C', value] for step, value in enumerate(third)]
    pair = [['Lower', 1990 + step, value, value] for step, value in enumerate(numbers(20001))]
    unlike = [['Upper', 1990 + step, value, round(value * 1.2)] for step, value in enumerate(numbers(40001))]
    columns = ('pop', 'year', 'n', 'm')
    both = [record('females', column='n', sex='female'), record('total', column='m')]
    sources = {
        'nessa-a': source(fish + chum, record(**by_species), columns=two_species),
        'nessa-b': source(fish + other_chum, record(sex='female', **by_species), columns=two_species),
        'explained-a': source(series('Lower', [row[2] for row in pair])),
        'explained-b': source(pair, *both, columns=columns),
        'unlike-a': source(series('Upper', [row[2] for row in unlike])),
        'unlike-b': source(unlike, *both, columns=columns),
        'twins-a': source(series('T1', numbers(80001))), 'twins-b': source(series('T2', numbers(80001))),
        'twins-c': source(series('T3', numbers(80001))),
        'inner': source(series('Pan', numbers(160001, 6)) + series('Quill', numbers(160001, 6))),
        'pink': source(series('X', numbers(320001)), record(keys={'species': '=pink'})),
        'coho': source(series('X river', numbers(320001)), record(keys={'species': '=coho'}, sex='female')),
        'no-fish-a': source(series('Y', numbers(640001)), record(keys={'species': '?'})),
        'no-fish-b': source(series('Y river', numbers(640001)), record(keys={'species': '?'}, sex='female')),
        'fish-c': source(series('Y lake', numbers(640001)), record(sex='male')),
        'by-row-a': source([['Z', 1990 + step, 'F', value] for step, value in enumerate(numbers(1280001))],
                           record(sex='=s', codes={'sex': {'F': 'female'}}), columns=('pop', 'year', 's', 'n')),
        'by-row-b': source(series('Z', numbers(1280001))),
    }
    ask = question('all', [need()], ['twins-a/count'])
    return assert_passes(make_workspace(tmp_path_factory.mktemp('series'), sources, [ask]).build('all')).package


def marks_of(package, name):
    return {(row['population'], row['same_numbers_as']) for row in package.rows_of('fish', name)}


def test_contradiction_is_by_population_and_species(series_cases):
    """An earlier program also left out the chum of the same stock, whose numbers nobody doubts."""
    for side in ('nessa-a/count', 'nessa-b/count'):
        assert series_cases.counts(side) == {'contradicted': 12, 'used': 12}
        assert {row['species'] for row in series_cases.rows_of('fish', side)} == {'chum'}


def test_contradiction_is_explained_by_another_column_with_the_same_meaning(series_cases):
    for name in ('explained-a/count', 'explained-b/females', 'explained-b/total'):
        assert series_cases.counts(name) == {'used': 12}
    assert series_cases.counts('unlike-a/count') == {'contradicted': 12}
    assert series_cases.counts('unlike-b/females') == {'contradicted': 12}
    assert series_cases.counts('unlike-b/total') == {'used': 12}


def test_all_twins_are_named(series_cases):
    """With three equal sources, two of them named only the third in an earlier program."""
    names = {'twins-a/count': 'T1', 'twins-b/count': 'T2', 'twins-c/count': 'T3'}
    for name in names:
        (_, mark), = marks_of(series_cases, name)
        others = {f'{other} | {place} (12 of 12 years)' for other, place in names.items() if other != name}
        assert all(text in mark for text in others) and name not in mark


def test_copies_inside_one_source_are_marked(series_cases):
    assert marks_of(series_cases, 'inner/count') == {('Pan', 'inner/count | Quill (6 of 6 years)'),
                                                     ('Quill', 'inner/count | Pan (6 of 6 years)')}


def test_other_and_unknown_species_are_never_compared(series_cases):
    for name in ('pink', 'coho', 'no-fish-a', 'no-fish-b'):
        assert series_cases.counts(f'{name}/count') == {'used': 12}
        assert {mark for _, mark in marks_of(series_cases, f'{name}/count')} == {'no copy found'}


def test_series_without_a_stated_species_is_not_testable(series_cases):
    """Nobody compared these rows, so populations.csv does not say "no copy found" for their twelve different numbers.

    The series of a stated species with the same numbers was compared with all rows of its species, and says so.
    """
    assert series_cases.population('no-fish-a/count', 'Y')[7] == 'not testable'
    assert series_cases.population('no-fish-b/count', 'Y river')[7] == 'not testable'
    assert series_cases.counts('fish-c/count') == {'used': 12}
    assert series_cases.population('fish-c/count', 'Y lake')[7] == 'no copy found'


def test_meaning_that_varies_by_row_does_not_hide_a_contradiction(series_cases):
    """`=COLUMN` in place of `female` must not switch the test off."""
    assert series_cases.counts('by-row-a/count') == series_cases.counts('by-row-b/count') == {'contradicted': 12}


@pytest.mark.parametrize('same, other, out', [(10, 0, True), (10, 1, True), (10, 2, False), (9, 0, False)])
def test_only_a_strong_copy_is_a_contradiction(tmp_path, same, other, out):
    values = numbers(5001, same + other)
    copied = [value if place < same else round(value * 1.1) for place, value in enumerate(values)]
    free = source([['R', 1990, 77]])
    sources = {'a': source(series('P', values)), 'b': source(series('Q', copied), record(sex='female')), 'free': free}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])])
    package = assert_passes(workspace.build('all')).package
    group = 'contradicted' if out else 'used'
    assert package.counts('a/count') == package.counts('b/count') == {group: same + other}


@pytest.mark.parametrize('apart, out', [(9, False), (10, True)])
def test_contradiction_needs_ten_years_in_which_the_meanings_differ(tmp_path, apart, out):
    """One year with a wrong code put all years of two good series out of the package."""
    values = numbers(5001, 24)
    rows = [['P', 1990 + step, 'F' if step < apart else 'B', value] for step, value in enumerate(values)]
    by_row = record(sex='=s', codes={'sex': {'F': 'female', 'B': 'both'}})
    sources = {'a': source(series('P', values)), 'b': source(rows, by_row, columns=('pop', 'year', 's', 'n')),
               'free': source([['R', 1990, 77]])}
    package = assert_passes(make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])]).build(
        'all')).package
    group = 'contradicted' if out else 'used'
    assert package.counts('a/count') == package.counts('b/count') == {group: 24}


def test_refusal_names_the_other_side_of_a_contradiction(tmp_path):
    """No package is written, so left_out.csv cannot say which series a person must compare."""
    sources = {'a': source(series('North', numbers(5001))),
               'b': source(series('South', numbers(5001)), record(sex='female', origin='natural'))}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['a/count'])])
    result = workspace.build('all')
    assert result.code == 2
    for name, other in (('a', 'b'), ('b', 'a')):
        line, = [line for line in result.text.splitlines() if f'fish: {name}/count' in line]
        assert line.endswith(f'; same numbers with another meaning: {other}/count (sex, origin)'), line
    assert 'North' not in result.text and 'South' not in result.text
    assert 'same numbers with another meaning: b/count (sex, origin)' in assert_passes(workspace.check('all')).out


def test_refusal_names_only_the_other_side_of_the_rows_of_the_question(tmp_path):
    """A third source prints the pink numbers. The question is about sockeye."""
    rows = [[*row, kind] for kind, start in (('sockeye', 5001), ('pink', 9001)) for row in series('P', numbers(start))]
    sources = {'a': source(rows, record(keys={'species': 'kind'}), columns=('pop', 'year', 'n', 'kind')),
               'b': source(series('Q', numbers(5001)), record(sex='female')),
               'c': source(series('R', numbers(9001)), record(origin='natural', keys={'species': '=pink'}))}
    ask = question('all', [need(species=['sockeye'], sex='both')], ['a/count'])
    more = question('pink', [need(sex='any')], ['a/count'])
    result = make_workspace(tmp_path, sources, [ask, more]).check('all')
    line, = [line for line in assert_passes(result).out.splitlines() if 'fish: a/count' in line]
    assert line.endswith('; same numbers with another meaning: b/count (sex)'), line


@pytest.mark.parametrize('overlap', [{}, {'overlap': 'mark'}])
def test_parts_of_a_contradicted_whole_stay_and_the_package_counts_them(tmp_path, overlap):
    """The catch of the North Arm is in the catch of the Lake, whose numbers have two meanings. The Bay is no such
    whole, and one year of its arm is in the package. The package said nothing about the rows of the North Arm."""
    lake, arm, bay = numbers(9001), numbers(3001), numbers(2001)
    rows = [*[[name, 1990 + n, value, ''] for name, start in (('Lake', lake), ('Bay', bay))
              for n, value in enumerate(start)],
            *[[name, 1990 + n, '', value // 2] for name, start in (('North Arm', arm), ('Bay Arm', bay))
              for n, value in enumerate(start)], ['Bay Arm', 2010, '', 99]]
    made = source(rows, record('total', base=CATCH, column='total'), record('part', base=CATCH, column='part'),
                  columns=('pop', 'year', 'total', 'part'))
    rules = [rule('part', 'total', 'species', 'year', population=arm_name, whole_population=whole_name)
             for arm_name, whole_name in (('North Arm', 'Lake'), ('Bay Arm', 'Bay'))]
    for origin in ('natural', 'all'):
        sources = {'book': made, 'twin': source(series('Lake', lake), record(base=CATCH, origin=origin))}
        ask = question('catch', [need(base=CATCH)], ['book/total'], **overlap)
        package = assert_passes(make_workspace(tmp_path / origin, sources, [ask], rules).build('catch')).package
        lines = [line for line in package.readme.splitlines() if line.startswith('- An overlap rule puts rows')]
        if origin == 'all':
            assert not lines
        else:
            assert len(lines) == 1 and 'left out for this cause: book/part: 12 rows. ' in lines[0]
            assert ('part', 'North Arm', '1990') in kept(package) and ('total', 'Lake', '1990') not in kept(package)
        assert 'whole_in_doubt' not in package.table('fish')[0]


@pytest.mark.parametrize('pieces', ['two populations', 'two age classes'])
def test_part_stays_beside_the_rest_of_a_whole_that_is_contradicted_in_one_piece(tmp_path, pieces):
    """The whole of a year is two rows of one record, and the number test takes one of them out. The parts were then
    compared with the other row alone, and it went out with them as `parts larger than their whole`."""
    one, two, a, b = numbers(9001), numbers(4001), numbers(3001), numbers(5001)
    if pieces == 'two populations':
        rows = [*[[name, 1990 + n, '', value, ''] for name, values in (('North', one), ('South', two))
                  for n, value in enumerate(values)],
                *[[name, 1990 + n, '', '', value] for name, values in (('A', a), ('B', b))
                  for n, value in enumerate(values)]]
        whole_record, within = record('total', base=CATCH, column='total'), rule('part', 'total', 'species', 'year')
    else:
        rows = [*[['North', 1990 + n, age, value, ''] for age, values in (('4', one), ('5', two))
                  for n, value in enumerate(values)],
                *[['Arm', 1990 + n, '', '', value] for n, value in enumerate(b)]]
        whole_record = record('total', base=CATCH, column='total', keys={'part': 'age'},
                              row='the catch of one age class of this stock in one year')
        within = rule('part', 'total', 'species', 'year', population='Arm', whole_population='North')
    made = source(rows, whole_record, record('part', base=CATCH, column='part'),
                  columns=('pop', 'year', 'age', 'total', 'part'))
    parts = len(rows) - 24
    for origin in ('natural', 'all'):
        sources = {'book': made, 'twin': source(series('North', one), record(base=CATCH, origin=origin))}
        ask = question('catch', [need(base=CATCH)], ['book/total'])
        package = assert_passes(make_workspace(tmp_path / origin, sources, [ask], [within]).build('catch')).package
        lines = [line for line in package.readme.splitlines() if line.startswith('- An overlap rule puts rows')]
        if origin == 'all':
            assert package.counts('book/total') == {'missing': parts, 'used': 24}
            assert package.counts('book/part') == {'missing': 24, 'inside': parts} and not lines
        else:
            assert package.counts('book/total') == {'missing': parts, 'contradicted': 12, 'used': 12}
            assert package.counts('book/part') == {'missing': 24, 'used': parts}
            assert len(lines) == 1 and f'left out for this cause: book/part: {parts} rows. ' in lines[0]
            marks = Counter((row['record'], row['also_counted_in']) for row in package.table('fish'))
            assert marks == {('book/total', 'book/part'): 12, ('book/part', 'book/total'): parts}


def test_way_out_of_a_contradiction_keeps_the_other_rows(tmp_path):
    """The manual says what to do if both sources are right: leave out the shared years of one population."""
    twin = numbers(5001, 20)
    sources = {'a': source([*series('Bear', twin), *series('Elk', numbers(7001))]),
               'b': source([*series('Bear', twin[:12]), *series('Fox', numbers(9001))], record(
                   origin='natural', leave_out={'where': "pop = 'Bear' and year <= '2001'", 'why': 'All are wild.'}))}
    package = assert_passes(make_workspace(tmp_path, sources, [question('all', [need()], ['a/count'])]).build(
        'all')).package
    assert package.counts('a/count') == {'used': 32}
    assert package.counts('b/count') == {'left_out': 12, 'used': 12}


def test_years_with_few_fish_are_not_counted_and_the_package_says_so(tmp_path):
    """The text `10 of 10 years` stands for a pair that has 18 years."""
    few = [round(5 * (step + 1) / 2) for step in range(8)]
    sources = {'a': source(series('P', [*numbers(5001, 10), *few])),
               'b': source(series('Q', [*numbers(5001, 10), *few[::-1]]))}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['a/count'])])
    package = assert_passes(workspace.build('all')).package
    assert {row['same_numbers_as'] for row in package.rows_of('fish', 'a/count')} == {'b/count | Q (10 of 10 years)'}
    assert '18' in package.population('a/count', 'P')
    assert package.column('fish', 'same_numbers_as')['column_description'].endswith(
        'Only years in which both numbers are above 20 are counted.')


def test_years_with_two_rows_are_not_compared_and_the_package_says_so(tmp_path):
    """The two sources print the same rows for 20 years. In 11 of them there is a second visit to the stock."""
    values, second = numbers(5001, 20), numbers(9001, 11)
    rows = {name: [*series(name, values), *series(name, second)] for name in 'PQ'}
    sources = {'a': source(rows['P'], record(row='one visit to the stock')),
               'b': source(rows['Q'], record(row='one visit to the stock', sex='female'))}
    package = assert_passes(make_workspace(tmp_path, sources, [question('all', [need()], ['a/count'])]).build('all')
                            ).package
    assert {row['same_numbers_as'] for row in package.rows_of('fish', 'a/count')} == {'b/count | Q (9 of 9 years)'}
    assert ('A year in which a series has two rows with the same key is not compared.'
            in package.column('fish', 'same_numbers_as')['column_description'])


def test_row_of_a_contradicted_series_that_is_out_for_another_cause_keeps_that_cause(tmp_path):
    """A blank cell was listed in left_out.csv as `contradicted`, and `value missing` was not there."""
    values = numbers(5001)
    sources = {'a': source([*series('P', values), ['P', 2010, '']]),
               'b': source(series('Q', values), record(sex='female')), 'free': source([['R', 1990, 77]])}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])])
    package = assert_passes(workspace.build('all')).package
    assert package.counts('a/count') == {'missing': 1, 'contradicted': 12}
    assert total(package.left_out('a/count', 'contradicted')) == 12
    missing, = package.left_out('a/count', 'missing')
    assert (missing['rows'], missing['years']) == ('1', '2010')


@pytest.mark.parametrize('values', [numbers(20001), list(range(20001, 20013))], ids=['rounded', 'flat'])
@pytest.mark.parametrize('exact, rounded', [('aa', 'zz'), ('zz', 'aa')])
def test_names_of_the_sources_do_not_change_the_number_test(tmp_path, exact, rounded, values):
    """A copy that is rounded to 50 was found only if the exact source came first in the order of the names.

    The same holds for a copy that the rounding makes flat: it has one value where the exact source has twelve.
    """
    sources = {exact: source(series('P', values)), 'free': source([['R', 1990, 77]]),
               rounded: source(series('Q', [round(value / 50) * 50 for value in values]), record(sex='female'))}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])])
    package = assert_passes(workspace.build('all')).package
    assert package.counts('aa/count') == package.counts('zz/count') == {'contradicted': 12}


@pytest.mark.parametrize('silent', [{'sex': '?'}, {'sex': '!seen from the air'},
                                    {'sex': '=s', 'codes': {'sex': {'U': '?'}}}])
def test_column_that_does_not_state_the_facet_explains_no_contradiction(tmp_path, silent):
    """A second column with the same numbers and sex `?` switched the contradiction of female and both off."""
    rows = [['P', 1990 + step, 'U', value, value] for step, value in enumerate(numbers(5001))]
    two = [record('total', column='n'), record('silent', column='m', **silent)]
    sources = {'aa': source(series('P', numbers(5001)), record(sex='female')),
               'bb': source(rows, *two, columns=('pop', 'year', 's', 'n', 'm'))}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['bb/silent'])])
    package = assert_passes(workspace.build('all')).package
    assert package.counts('aa/count') == package.counts('bb/total') == {'contradicted': 12}
    assert package.counts('bb/silent') == {'used': 12}


@pytest.mark.parametrize('third', [False, True], ids=['two sources', 'three sources'])
def test_other_source_changes_no_explanation(tmp_path, third):
    """The column `m` prints the numbers of `aa` with the meaning of `aa`, in the years of `aa`. In later years it does
    not state the origin. A third source with the numbers of these later years switched the explanation off."""
    early, late = numbers(5001, 10), numbers(9001, 10)
    rows = [['P', 1990 + step, value, value, 'N'] for step, value in enumerate(early)]
    rows += [['P', 2000 + step, '', value, 'U'] for step, value in enumerate(late)]
    two = [record('total', column='n'),
           record('wild', column='m', origin='=o', codes={'origin': {'N': 'natural', 'U': '?'}})]
    sources = {'aa': source(series('P', early), record(origin='natural')),
               'bb': source(rows, *two, columns=('pop', 'year', 'n', 'm', 'o'))}
    if third:
        sources['cc'] = source(series('P', late, first=2000), record(origin='natural'))
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['aa/count', 'bb/total', 'bb/wild'])])
    package = assert_passes(workspace.build('all')).package
    assert package.counts('aa/count') == {'used': 10}
    assert package.counts('bb/total') == {'missing': 10, 'used': 10}


@pytest.mark.parametrize('case', ['third meaning', 'other population', 'other numbers', 'nine years', 'some years'])
def test_column_explains_a_contradiction_only_with_these_numbers_this_population_and_this_meaning(tmp_path, case):
    """Source aa says females and the column n of bb says both sexes. The column m of bb explains nothing here."""
    first, second = numbers(5001), numbers(9001)
    rows = [['P', 1990 + step, n, second[step] if case == 'other numbers' else n,
             'M' if case == 'third meaning' else 'B' if case == 'some years' and step == 0 else 'F']
            for step, n in enumerate(first)]
    if case == 'other population':
        rows = [[name, year, n if name == 'P' else '', m if name == 'Q' else '', sex]
                for name in 'PQ' for _, year, n, m, sex in rows]
    if case == 'nine years':
        for row in rows[9:]:
            row[3] = ''
    codes = {code: {'M': 'male', 'B': 'both', 'F': 'female'}[code] for code in sorted({row[4] for row in rows})}
    two = [record('total', column='n'), record('other', column='m', sex='=s', codes={'sex': codes})]
    sources = {'aa': source(series('P', first), record(sex='female')), 'free': source([['R', 1990, 77]]),
               'bb': source(rows, *two, columns=('pop', 'year', 'n', 'm', 's')),
               'cc': source(series('P', second), record(sex='female'))}
    workspace = make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])])
    package = assert_passes(workspace.build('all')).package
    assert package.counts('aa/count') == {'contradicted': 12}
    assert package.counts('bb/total')['contradicted'] == 12


def test_catch_year_and_calendar_year_of_a_catch_are_the_same_year(tmp_path):
    """The shared term for the catch year says that it is the calendar year in which the fish were caught."""
    values = numbers(5001)
    sources = {'aa': source(series('P', values), record(base=CATCH)),
               'bb': source(series('Q', values), record(base=CATCH, year_basis='calendar'))}
    workspace = make_workspace(tmp_path, sources, [question('all', [need(base=CATCH)], ['aa/count', 'bb/count'])])
    package = assert_passes(workspace.build('all')).package
    assert package.counts('aa/count') == package.counts('bb/count') == {'used': 12}


def test_contradiction_is_explained_by_other_rows_of_the_same_column(tmp_path):
    """A long table, with total and commercial catch as rows of one column, was refused where two columns passed."""
    values = numbers(5001)
    long = [[stock, year, kind, value] for stock, year, value in series('P', values) for kind in ('all', 'sold')]
    kinds = [record('total', base=CATCH, where='"kind" = \'all\''),
             record('commercial', base=CATCH, where='"kind" = \'sold\'', fishery='commercial')]
    sources = {'aa': source(series('P', values), record(base=CATCH)),
               'bb': source(long, *kinds, columns=('pop', 'year', 'kind', 'n'))}
    ask = question('all', [need(base=CATCH)], ['aa/count', 'bb/total', 'bb/commercial'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    for name in ('aa/count', 'bb/total', 'bb/commercial'):
        assert package.counts(name) == {'used': 12}


@pytest.mark.parametrize('kinds', ['TF', 'TM'])
def test_contradiction_is_explained_by_other_rows_of_the_same_record(tmp_path, kinds):
    """One record can print the total and the females as two parts. Only the part with the meaning of aa explains it."""
    values = numbers(5001)
    rows = [['P', year, kind, value] for _, year, value in series('P', values) for kind in kinds]
    both = record(sex='=kind', codes={'sex': {'T': 'both', 'F': 'female', 'M': 'male'}}, keys={'part': 'kind'})
    sources = {'aa': source(series('P', values), record(sex='female')), 'free': source([['R', 1990, 77]]),
               'bb': source(rows, both, columns=('pop', 'year', 'kind', 'n'))}
    package = assert_passes(make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])]).build(
        'all')).package
    explained = kinds == 'TF'
    assert package.counts('aa/count') == {'used' if explained else 'contradicted': 12}
    assert package.counts('bb/count') == {'used' if explained else 'contradicted': 24}


@pytest.mark.parametrize('case, left, out', [
    ('one record', 14, True), ('two records', 14, True), ('all years two times but some', 10, True),
    ('all years two times but some', 9, False), ('two explaining records', 0, False),
])
def test_other_cells_explain_only_their_own_years(tmp_path, case, left, out):
    """bb prints natural fish until a year, and all fish from this year. The first years excused the later ones if bb
    had a record for each. Two records that together print each year a second time do explain all years."""
    values, columns = numbers(5001, 24), ('pop', 'year', 'kind', 'n')
    rows = [['P', 1990 + step, 'N' if step < 24 - left else 'T', value] for step, value in enumerate(values)]
    both = [record('total', where='"kind" = \'T\''), record('natural', where='"kind" = \'N\'', origin='natural')]
    if case == 'one record':
        both = [record('total', origin='=kind', codes={'origin': {'T': 'all', 'N': 'natural'}})]
    if case == 'all years two times but some':
        rows = [['P', 1990 + step, kind, value] for step, value in enumerate(values)
                for kind in ('TN' if step < 24 - left else 'T')]
    if case == 'two explaining records':
        rows = [['P', 1990 + step, kind, value] for step, value in enumerate(values)
                for kind in ('T', 'early' if step < 12 else 'late')]
        both = both[:1] + [record(name, where=f'"kind" = \'{name}\'', origin='natural') for name in ('early', 'late')]
    made = {'aa': source(series('P', values), record(origin='natural')), 'bb': source(rows, *both, columns=columns),
            'free': source([['R', 1990, 77]])}
    package = assert_passes(make_workspace(tmp_path, made, [question('all', [need()], ['free/count'])]).build(
        'all')).package
    group = 'contradicted' if out else 'used'
    assert package.counts('aa/count') == {group: 24}
    assert package.counts('bb/total') == {group: left if case == 'two records' else 24}


def test_reason_names_the_other_series_one_time(tmp_path):
    """The other series can be two parts of one population, which give the same words. A name can hold a semicolon."""
    values = numbers(5001)
    rows = [['P; Q', year, part, value] for part in 'ab' for _, year, value in series('P', values)]
    sources = {'aa': source(rows, record(keys={'part': 'part'}), columns=('pop', 'year', 'part', 'n')),
               'bb': source(series('S', values), record(sex='female')), 'free': source([['R', 1990, 77]])}
    package = assert_passes(make_workspace(tmp_path, sources, [question('all', [need()], ['free/count'])]).build(
        'all')).package
    row, = package.left_out('bb/count', 'contradicted')
    assert row['reason'] == 'contradicted: aa/count | P; Q prints the same numbers with another sex'


def test_same_cells_under_another_year_explain_no_contradiction(tmp_path):
    """Two records that differ only in the year read one column, so the second is no other place with the numbers."""
    values = numbers(5001)
    rows = [[stock, year, year, value] for stock, year, value in series('P', values)]
    years = [record('by-brood', base=RECRUITS, keys={'year': 'brood'}),
             record('by-return', base=RECRUITS, keys={'year': 'back'}, year_basis='return')]
    sources = {'aa': source(series('P', values), record(base=RECRUITS)),
               'bb': source(rows, *years, columns=('pop', 'brood', 'back', 'n'))}
    ask = question('all', [need(base=RECRUITS)], ['bb/by-brood'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    assert package.counts('aa/count') == package.counts('bb/by-return') == {'contradicted': 12}
    assert package.counts('bb/by-brood') == {'used': 12}


# --- Step 4: overlap --------------------------------------------------------------------------------------------------

def rule(part, whole, *on, **more):
    return {'part': [f'book/{one}' for one in part.split()], 'whole': f'book/{whole}',
            'on': list(on) or ['population', 'species', 'year'], 'why': f'{whole} has {part}.'} | more


def book(folder, rows, rules, names=('total', 'middle', 'small'), region=False, **parts):
    """One catch table with one column for each record, and the rules between these columns."""
    columns = ('pop', 'year', *(['region'] if region else []), *(name.replace('-', '_') for name in names))
    keys = {'region': 'region'} if region else {}
    records = [record(name, base=CATCH, column=name.replace('-', '_'), keys=keys) for name in names]
    ask = question('catch', [need(base=CATCH)], parts.pop('use', ['book/total']), **parts)
    return make_workspace(folder, {'book': source(rows, *records, columns=columns)}, [ask], rules)


def kept(package):
    return sorted((row['record'].removeprefix('book/'), row['population'], row['year'])
                  for row in package.table('fish'))


def test_part_is_dropped_only_where_the_whole_has_a_row(tmp_path):
    rows = [['P', 1990, 100, 60, ''], ['P', 1991, '', 61, ''], ['Q', 1990, 200, '', 50]]
    workspace = book(tmp_path, rows, [rule('middle small', 'total')], use=['book/total', 'book/middle'])
    package = assert_passes(workspace.build('catch')).package
    assert kept(package) == [('middle', 'P', '1991'), ('total', 'P', '1990'), ('total', 'Q', '1990')]
    assert package.counts('book/middle') == {'missing': 1, 'inside': 1, 'used': 1}
    assert package.counts('book/small') == {'missing': 2, 'inside': 1}


@pytest.mark.parametrize('order', [1, -1])
def test_order_of_the_rules_has_no_effect(tmp_path, order):
    """`small in middle` and `middle in total`: in one order, small and total were both kept."""
    rules = [rule('middle', 'total'), rule('small', 'middle')][::order]
    package = assert_passes(book(tmp_path, [['P', 1990, 100, 60, 20]], rules).build('catch')).package
    assert kept(package) == [('total', 'P', '1990')]


def test_order_of_the_rules_changes_no_file_and_no_line_of_check(tmp_path):
    """The reading sheet and `check` listed the rules in the order of relations.toml."""
    rules, seen = [rule('middle', 'total'), rule('small', 'middle'), rule('small', 'total')], set()
    for place, order in enumerate(permutations(rules)):
        workspace = book(tmp_path / str(place), [['P', 1990, 100, 60, 20]], list(order))
        package = assert_passes(workspace.build('catch')).package
        lines = [line for line in assert_passes(workspace.check('catch')).out.splitlines() if 'within' in line]
        files = [package.provenance_path(name).read_bytes() for name in ('decisions.csv', 'left_out.csv')]
        seen.add((package.readme, *lines, *files))
    assert len(lines) == 3 and len(seen) == 1


def test_mark_keeps_the_parts_and_names_every_whole(tmp_path):
    rows = [['P', 1990, 100, 60, 20], ['P', 1991, '', '', 21]]
    rules = [rule('small', 'middle'), rule('small', 'total')]
    workspace = book(tmp_path, rows, rules, overlap='mark', use=['book/total', 'book/middle', 'book/small'])
    package = assert_passes(workspace.build('catch')).package
    assert len(package.table('fish')) == 4
    marks = {row['year']: row['also_counted_in'] for row in package.rows_of('fish', 'book/small')}
    assert 'book/total' in marks['1990'] and 'book/middle' in marks['1990']
    assert 'book/' not in marks['1991']


def test_partly_keeps_both_sides_and_marks_both(tmp_path):
    """Each side has fish that the other one does not have. Only one side had the mark in an earlier program."""
    workspace = book(tmp_path, [['P', 1990, 100, 60]], [rule('middle', 'total', partly=True)],
                     names=('total', 'middle'), use=['book/total', 'book/middle'])
    package = assert_passes(workspace.build('catch')).package
    marks = {row['record']: row['also_counted_in'] for row in package.table('fish')}
    assert 'book/total' in marks['book/middle'] and 'book/middle' in marks['book/total']


@pytest.mark.parametrize('mode', ['default', 'mark'])
def test_whole_that_is_smaller_than_its_part_is_not_used(tmp_path, mode):
    """More than 0.5% is a fault of the source. Neither side is right for sure, in both modes."""
    rows = [['P', 1990, 30, 33], ['Q', 1990, 1000, 1004], ['R', 1990, 1000, 1006]]
    parts = {'names': ('total', 'middle')} | ({'overlap': 'mark'} if mode == 'mark' else {})
    package = assert_passes(book(tmp_path, rows, [rule('middle', 'total')], **parts).build('catch')).package
    assert [row for row in kept(package) if row[1] != 'Q'] == []
    assert ('total', 'Q', '1990') in kept(package)
    assert package.counts('book/total') == {'larger': 2, 'used': 1}
    assert package.counts('book/middle') == {'larger': 2, 'inside' if mode == 'default' else 'used': 1}


def test_parts_are_added_before_they_are_compared_with_the_whole(tmp_path):
    """The rule has no population. Each part is smaller than 125, but 60 + 70 is not: the whole lacks some fish."""
    rows = [['P', 1990, '', 60], ['Q', 1990, '', 70], ['All', 1990, 125, ''], ['P', 1991, '', 60],
            ['Q', 1991, '', 70], ['All', 1991, 130, '']]
    workspace = book(tmp_path, rows, [rule('middle', 'total', 'species', 'year')], names=('total', 'middle'))
    package = assert_passes(workspace.build('catch')).package
    assert kept(package) == [('total', 'All', '1991')]
    assert package.counts('book/middle') == {'missing': 2, 'larger': 2, 'inside': 2}


@pytest.mark.parametrize('mode', ['default', 'mark', 'partly'])
def test_parts_with_two_names_are_added_over_their_two_rules(tmp_path, mode):
    """Each name needs a rule of its own. The sum of the two was never compared with the whole."""
    rows = [['Lower', 1990, '', 60], ['Upper', 1990, '', 70], ['All', 1990, 125, ''],
            ['Lower', 1991, '', 60], ['Upper', 1991, '', 70], ['All', 1991, 130, '']]
    more = {'partly': True} if mode == 'partly' else {}
    rules = [rule('middle', 'total', 'species', 'year', population=name, whole_population='All', **more)
             for name in ('Lower', 'Upper')]
    # A third rule for all the names does not count a part two times.
    rules += [rule('middle', 'total', 'species', 'year', **more)] if mode == 'mark' else []
    marked = {'overlap': 'mark'} if mode == 'mark' else {}
    workspace = book(tmp_path, rows, rules, names=('total', 'middle'), **marked)
    package = assert_passes(workspace.build('catch')).package
    assert package.counts('book/total') == {'missing': 4, **({'used': 2} if mode == 'partly' else
                                                             {'larger': 1, 'used': 1})}
    assert package.counts('book/middle') == {'missing': 2} | {
        'default': {'larger': 2, 'inside': 2}, 'mark': {'larger': 2, 'used': 2}, 'partly': {'used': 4}}[mode]


def test_other_parts_stay_if_one_part_is_larger_than_the_whole(tmp_path):
    """The whole goes out, so nothing counts the fish of the other part. This part was lost also."""
    rules = [rule('middle', 'total'), rule('small', 'total')]
    for number, order in enumerate((1, -1)):
        workspace = book(tmp_path / str(number), [['P', 1990, 100, 150, 20], ['P', 1991, 100, 60, 21]], rules[::order],
                         use=['book/total', 'book/small'])
        package = assert_passes(workspace.build('catch')).package
        assert kept(package) == [('small', 'P', '1990'), ('total', 'P', '1991')]
        assert 'also_counted_in' not in package.table('fish')[0], 'no row of the whole of 1990 is in the package'
        assert package.counts('book/small') == {'inside': 1, 'used': 1}
        assert package.counts('book/middle') == {'larger': 1, 'inside': 1}
        assert package.counts('book/total') == {'larger': 1, 'used': 1}


def test_partly_rule_names_no_record_whose_row_is_not_in_the_package(tmp_path):
    """Gear and zone are two splits of the total, with the rule of the manual between them. Gear of 1990 is larger than
    the total, so both go out. Zone of 1990 said that book/gear counts its fish, and it is the only row of that year."""
    rows = [['P', 1990, 100, 150, 70], ['P', 1991, 100, 60, 70]]
    rules = [rule('gear', 'total'), rule('zone', 'total'), rule('zone', 'gear', partly=True)]
    workspace = book(tmp_path / 'splits', rows, rules, names=('total', 'gear', 'zone'),
                     use=['book/total', 'book/zone'])
    package = assert_passes(workspace.build('catch')).package
    assert kept(package) == [('total', 'P', '1991'), ('zone', 'P', '1990')]
    assert package.counts('book/gear') == {'larger': 1, 'inside': 1}
    assert 'also_counted_in' not in package.table('fish')[0] and 'also counted in another' not in package.readme
    # The total said that book/small counts its fish, and another rule takes that row out.
    rules = [rule('middle small', 'total'), rule('small', 'total', partly=True)]
    package = assert_passes(book(tmp_path / 'two-rules', [['P', 1990, 100, 60, 20]], rules).build('catch')).package
    assert kept(package) == [('total', 'P', '1990')] and 'also_counted_in' not in package.table('fish')[0]


def test_mark_names_no_whole_that_is_out(tmp_path):
    """The total of 1990 is out, because `middle` is larger. With `overlap = "mark"`, `small` of 1990 named it."""
    rows = [['P', 1990, 100, 150, 20], ['P', 1991, 100, 60, 21]]
    rules = [rule('middle', 'total'), rule('small', 'total')]
    workspace = book(tmp_path, rows, rules, overlap='mark', use=['book/total', 'book/small'])
    package = assert_passes(workspace.build('catch')).package
    marks = {(row['record'], row['year']): row['also_counted_in'] for row in package.table('fish')}
    assert marks == {('book/small', '1990'): 'none', ('book/small', '1991'): 'book/total',
                     ('book/middle', '1991'): 'book/total', ('book/total', '1991'): 'book/middle; book/small'}
    assert '3 rows are also counted in another record' in package.readme


def test_part_beside_the_rest_of_its_whole_names_it(tmp_path):
    """The whole of the sport catch is the two totals of the year. In 1990 the troll catch takes one of them out: the
    sport catch stayed beside the other one, and both said `none`."""
    rows = [['P', 1990, 'E', 100, 150, ''], ['P', 1990, 'W', 300, 60, ''], ['P', 1990, '', '', '', 40],
            ['P', 1991, 'E', 100, 50, ''], ['P', 1991, 'W', 300, 60, ''], ['P', 1991, '', '', '', 45]]
    by_region = {'keys': {'region': 'place'}, 'row': 'the catch of one stock in one region and year'}
    records = [record('total', base=CATCH, column='total', **by_region),
               record('troll', base=CATCH, column='troll', **by_region), record('sport', base=CATCH, column='sport')]
    made = source(rows, *records, columns=('pop', 'year', 'place', 'total', 'troll', 'sport'))
    rules = [rule('troll', 'total', 'population', 'species', 'region', 'year'), rule('sport', 'total')]
    ask = question('catch', [need(base=CATCH)], ['book/total', 'book/sport'])
    for number, order in enumerate((1, -1)):
        workspace = make_workspace(tmp_path / str(number), {'book': made}, [ask], rules[::order])
        package = assert_passes(workspace.build('catch')).package
        marks = {(row['record'], row['year'], row['region']): row.get('also_counted_in')
                 for row in package.table('fish')}
        assert marks == {('book/sport', '1990', ''): 'book/total', ('book/total', '1990', 'W'): 'book/sport',
                         ('book/total', '1991', 'E'): 'none', ('book/total', '1991', 'W'): 'none'}
        assert package.counts('book/sport') == {'missing': 4, 'inside': 1, 'used': 1}
        assert package.counts('book/total') == {'missing': 2, 'larger': 1, 'used': 3}


def test_rest_of_a_whole_does_not_name_a_part_that_another_whole_takes_out(tmp_path):
    """The sport catch of 1990 is inside the catch of all anglers, so no row of it is in the package."""
    rows = [['P', 1990, 'E', 100, 150, '', ''], ['P', 1990, 'W', 300, 60, '', ''], ['P', 1990, '', '', '', 40, 70]]
    by_region = {'keys': {'region': 'place'}, 'row': 'the catch of one stock in one region and year'}
    records = [record('total', base=CATCH, column='total', **by_region),
               record('troll', base=CATCH, column='troll', **by_region), record('sport', base=CATCH, column='sport'),
               record('anglers', base=CATCH, column='anglers')]
    made = source(rows, *records, columns=('pop', 'year', 'place', 'total', 'troll', 'sport', 'anglers'))
    rules = [rule('troll', 'total', 'population', 'species', 'region', 'year'), rule('sport', 'total'),
             rule('sport', 'anglers'), rule('anglers', 'total')]
    ask = question('catch', [need(base=CATCH)], ['book/total', 'book/anglers'])
    package = assert_passes(make_workspace(tmp_path, {'book': made}, [ask], rules).build('catch')).package
    marks = {(row['record'], row['region']): row.get('also_counted_in') for row in package.table('fish')}
    assert marks == {('book/anglers', ''): 'book/total', ('book/total', 'W'): 'book/anglers'}
    assert package.counts('book/sport') == {'missing': 2, 'inside': 1}


def test_rule_without_a_year_marks_the_part_beside_the_years_of_its_whole_that_stay(tmp_path):
    """The whole of `small` is all years of the total. One year of the total goes out, and no row had a mark."""
    rows = [['P', 1990 + n, 1000 + n, 600 + n if n else 1200, 300 + n] for n in range(5)]
    rules = [rule('middle', 'total'), rule('small', 'total', 'population', 'species')]
    package = assert_passes(book(tmp_path, rows, rules, use=['book/total', 'book/small']).build('catch')).package
    marks = Counter((row['record'], row.get('also_counted_in')) for row in package.table('fish'))
    assert marks == {('book/small', 'book/total'): 5, ('book/total', 'book/small'): 4}
    assert package.counts('book/total') == {'larger': 1, 'used': 4}


@pytest.mark.parametrize('whole, part, larger', [
    (200, 201, False), (1000, 1005, False), ('20.0', '20.1', False), ('0.3', '0.3015', False),
    (200, 202, True), ('20.0', '20.2', True)])
def test_part_that_is_larger_by_exactly_half_a_percent_is_not_too_large(tmp_path, whole, part, larger):
    """As binary numbers, 200 * 1.005 is less than 201, so the whole went out with its part."""
    workspace = book(tmp_path, [['P', 1990, whole, part], ['Q', 1990, 500, 100]], [rule('middle', 'total')],
                     names=('total', 'middle'))
    package = assert_passes(workspace.build('catch')).package
    assert package.counts('book/total') == ({'larger': 1, 'used': 1} if larger else {'used': 2})
    assert package.counts('book/middle') == ({'larger': 1, 'inside': 1} if larger else {'inside': 2})


def test_blank_key_never_matches(tmp_path):
    """Two blank regions are not the same region. Both rows stay, and the part says why nobody knows."""
    rows = [['P', 1990, '', 100, 60], ['P', 1991, 'East', 100, 60]]
    workspace = book(tmp_path, rows, [rule('middle', 'total', 'population', 'region', 'year')],
                     names=('total', 'middle'), region=True, use=['book/total', 'book/middle'])
    package = assert_passes(workspace.build('catch')).package
    assert kept(package) == [('middle', 'P', '1990'), ('total', 'P', '1990'), ('total', 'P', '1991')]
    row, = package.rows_of('fish', 'book/middle')
    assert row['also_counted_in'] == 'not known: blank region'


@pytest.mark.parametrize('gap', ['whole', 'part', 'both', 'species'])
def test_row_with_a_blank_key_says_so_on_both_sides_of_a_rule(tmp_path, gap):
    """The whole said `none`, although the program could not compare it with its part."""
    blank = {'whole': ('', 'E'), 'part': ('E', ''), 'both': ('', ''), 'species': ('', 'sockeye')}[gap]
    full = 'sockeye' if gap == 'species' else 'E'
    rows = [['P', 1990, blank[0], 100, ''], ['P', 1990, blank[1], '', 60], ['P', 1991, full, 101, 61],
            ['P', 1992, full, 102, '']]
    key = 'species' if gap == 'species' else 'region'
    records = [record(name, base=CATCH, column=name, keys={key: 'place'}) for name in ('total', 'middle')]
    made = source(rows, *records, columns=('pop', 'year', 'place', 'total', 'middle'))
    ask = question('catch', [need(base=CATCH)], ['book/total', 'book/middle'], overlap='mark')
    workspace = make_workspace(tmp_path, {'book': made}, [ask], [rule('middle', 'total', 'population', key, 'year')])
    package = assert_passes(workspace.build('catch')).package
    marks = {(row['record'], row['year']): row['also_counted_in'] for row in package.table('fish')}
    said = [f'not known: blank {key}' if place in ('', None) else 'none' for place in blank]
    assert marks == {('book/total', '1990'): said[0], ('book/middle', '1990'): said[1],
                     ('book/total', '1991'): 'book/middle', ('book/middle', '1991'): 'book/total',
                     ('book/total', '1992'): 'none'}
    assert f'For {blank.count("")} rows the program cannot tell' in package.readme


@pytest.mark.parametrize('rest', [False, True], ids=['no row', 'one row'])
def test_blank_key_is_not_said_if_no_row_of_the_other_record_is_in_the_package(tmp_path, rest):
    """The only row of the part goes out for its whole. The other row of the whole then warned about nothing."""
    rows = [['P', 1990, 'E', 100, 60], ['P', 1991, '', 101, ''], *([['P', 1992, 'E', '', 62]] if rest else [])]
    workspace = book(tmp_path, rows, [rule('middle', 'total', 'population', 'region', 'year')],
                     names=('total', 'middle'), region=True)
    package = assert_passes(workspace.build('catch')).package
    marks = {row['year']: row.get('also_counted_in', 'none') for row in package.rows_of('fish', 'book/total')}
    assert marks == {'1990': 'none', '1991': 'not known: blank region' if rest else 'none'}
    assert ('cannot tell' in package.readme) == rest


def test_two_rows_without_a_species_are_not_one_species_if_other_rows_state_it(tmp_path):
    """Two sources about several species. The part of 1991 went out for a whole that can be of another species."""
    columns, keys = ('pop', 'year', 'kind', 'n'), {'species': 'kind'}
    made = {name: source([['P', 1990, 'pink', value], ['P', 1991, '', value + 1]], record(base=CATCH, keys=keys),
                         columns=columns) for name, value in (('big', 200), ('small', 50))}
    within = {'part': ['small/count'], 'whole': 'big/count', 'on': ['population', 'species', 'year'], 'why': 'A test.'}
    ask = question('catch', [need(base=CATCH)], ['big/count', 'small/count'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [within]).build('catch')).package
    marks = {(row['record'], row['year']): row['also_counted_in'] for row in package.table('fish')}
    assert marks == {('big/count', '1990'): 'none', ('big/count', '1991'): 'not known: blank species',
                     ('small/count', '1991'): 'not known: blank species'}


def test_rule_that_meets_only_by_a_species_that_is_not_stated_is_a_fault(tmp_path):
    columns, keys = ('pop', 'year', 'kind', 'n'), {'species': 'kind'}
    made = {name: source([['P', year, 'pink', 200], ['P', 1991, '', 201]], record(base=CATCH, keys=keys),
                         columns=columns) for name, year in (('big', 1990), ('small', 1992))}
    within = {'part': ['small/count'], 'whole': 'big/count', 'on': ['population', 'species', 'year'], 'why': 'A test.'}
    ask = question('catch', [need(base=CATCH)], ['big/count', 'small/count'])
    assert_fault(make_workspace(tmp_path, made, [ask], [within]).check(), 'rule 1', 'share no row', 'a blank key')


def test_species_that_no_row_states_is_no_gap_of_a_rule(tmp_path):
    """One file about one kind of fish that it never names: the rows meet by population and year."""
    records = [record(name, base=CATCH, column=name, keys={'species': '?'}) for name in ('total', 'middle')]
    made = source([['P', 1990, 100, 60], ['P', 1991, 101, ''], ['P', 1992, '', 62]], *records,
                  columns=('pop', 'year', 'total', 'middle'))
    ask = question('catch', [need(base=CATCH)], ['book/total', 'book/middle'])
    package = assert_passes(make_workspace(tmp_path, {'book': made}, [ask], [rule('middle', 'total')]).build(
        'catch')).package
    assert kept(package) == [('middle', 'P', '1992'), ('total', 'P', '1990'), ('total', 'P', '1991')]
    assert 'cannot tell' not in package.readme and 'also_counted_in' not in package.table('fish')[0]


@pytest.mark.parametrize('out', ['where', 'leave_out', 'no number', 'no year'])
def test_species_of_a_row_that_does_not_count_is_no_reason_for_a_blank_key(tmp_path, out):
    """`where` and `leave_out` keep the same good rows. With `leave_out`, the pink row stopped the rule."""
    columns, keys = ('pop', 'year', 'kind', 'n'), {'species': 'kind'}
    pink = ['P', '' if out == 'no year' else 1992, 'pink', '' if out == 'no number' else 7]
    how = {'where': {'where': 'coalesce("kind", \'\') <> \'pink\''},
           'leave_out': {'leave_out': {'where': '"kind" = \'pink\'', 'why': 'Another species.'}}}.get(out, {})
    made = {'big': source([['P', 1990, '', 200], ['P', 1991, '', 210]], record(base=CATCH, keys=keys), columns=columns),
            'small': source([['P', 1990, '', 50], ['P', 1991, '', 60], pink], record(base=CATCH, keys=keys, **how),
                            columns=columns)}
    within = {'part': ['small/count'], 'whole': 'big/count', 'on': ['population', 'species', 'year'], 'why': 'A test.'}
    ask = question('catch', [need(base=CATCH)], ['big/count'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [within]).build('catch')).package
    assert package.counts('big/count') == {'used': 2}
    assert package.counts('small/count')['inside'] == 2


@pytest.mark.parametrize('mode', ['default', 'mark'])
def test_species_that_only_one_wide_row_does_not_state_still_matches(tmp_path, mode):
    """The whole and the part stand in one row of the source, so both lack the species and count the same fish."""
    records = [record(name, base=CATCH, column=name, keys={'species': 'kind'}) for name in ('total', 'middle')]
    made = source([['P', 1990, '', 100, 60], ['P', 1991, 'pink', 101, 61]], *records,
                  columns=('pop', 'year', 'kind', 'total', 'middle'))
    ask = question('catch', [need(base=CATCH)], ['book/total'], **({'overlap': 'mark'} if mode == 'mark' else {}))
    package = assert_passes(make_workspace(tmp_path, {'book': made}, [ask], [rule('middle', 'total')]).build(
        'catch')).package
    if mode == 'mark':
        marks = {(row['record'], row['year']): row['also_counted_in'] for row in package.table('fish')}
        assert marks == {(f'book/{one}', year): f'book/{other}' for year in ('1990', '1991')
                         for one, other in (('total', 'middle'), ('middle', 'total'))}
    else:
        assert kept(package) == [('total', 'P', '1990'), ('total', 'P', '1991')]
    assert 'cannot tell' not in package.readme


@pytest.mark.parametrize('split', [True, False])
def test_each_part_of_a_rule_says_what_nobody_could_compare(tmp_path, split):
    """Total and troll do not state the species of 1990, and net does. The total said nothing about net if one rule
    named both parts."""
    rows = [['P', 1990, '', 100, 30, ''], ['P', 1990, 'sockeye', '', '', 60],
            ['P', 1991, 'sockeye', 100, 30, 60]]
    names = ('total', 'troll', 'net')
    records = [record(name, base=CATCH, column=name, keys={'species': 'kind'}) for name in names]
    made = source(rows, *records, columns=('pop', 'year', 'kind', *names))
    rules = [rule('troll', 'total'), rule('net', 'total')] if split else [rule('troll net', 'total')]
    ask = question('catch', [need(base=CATCH)], ['book/total', 'book/net'])
    package = assert_passes(make_workspace(tmp_path, {'book': made}, [ask], rules).build('catch')).package
    assert kept(package) == [('net', 'P', '1990'), ('total', 'P', '1990'), ('total', 'P', '1991')]
    mark, = [row.get('also_counted_in') for row in package.rows_of('fish', 'book/total') if row['year'] == '1990']
    assert mark == 'not known: blank species'
    assert 'can then say none' in package.column('fish', 'also_counted_in')['column_description']
    assert 'Rows of the other record that they could meet can say none.' in package.readme


def test_rule_without_a_row_of_the_part_gives_no_mark(tmp_path):
    """The question refuses the part, so no other record of the table can count the same fish."""
    rows = [['P', 1990, '', 100, 60], ['P', 1991, 'E', 101, 61]]
    records = [record('total', base=CATCH, column='total', keys={'region': 'place'}),
               record('female', base=CATCH, column='female', keys={'region': 'place'}, sex='female')]
    made = source(rows, *records, columns=('pop', 'year', 'place', 'total', 'female'))
    ask = question('catch', [need(base=CATCH, sex='both')], ['book/total'])
    package = assert_passes(make_workspace(tmp_path, {'book': made}, [ask], [
        rule('female', 'total', 'population', 'region', 'year')]).build('catch')).package
    assert 'also_counted_in' not in package.table('fish')[0] and 'cannot tell' not in package.readme


@pytest.mark.parametrize('own_record', [True, False])
def test_piece_of_a_part_needs_a_record_of_its_own(tmp_path, own_record):
    """Upper has the fish of Upper early. If one record has both names, they are added, and the good total goes out.
    The manual says so, and what to do."""
    names = {'Lower': 40, 'Upper': 70, 'Upper early': 35}
    rows = [['All', 1990, 112, ''], *[[name, 1990, '', value] for name, value in names.items()]]
    pair = {'Lower': 'area', 'Upper': 'area', 'Upper early': 'piece' if own_record else 'area'}
    records = [record('total', base=CATCH, column='total'),
               record('area', base=CATCH, column='area', **({'where': "pop <> 'Upper early'"} if own_record else {}))]
    records += [record('piece', base=CATCH, column='area', where="pop = 'Upper early'")] if own_record else []
    rules = [rule(pair[name], 'total', 'species', 'year', population=name, whole_population='All') for name in names]
    rules += [rule('piece', 'area', 'species', 'year', population='Upper early', whole_population='Upper')
              ] if own_record else []
    made = source(rows, *records, columns=('pop', 'year', 'total', 'area'))
    ask = question('catch', [need(base=CATCH)], ['book/total'])
    result = make_workspace(tmp_path, {'book': made}, [ask], rules).build('catch')
    if own_record:
        assert kept(assert_passes(result).package) == [('total', 'All', '1990')]
    else:
        assert result.code == 2 and 'parts larger than their whole 3' in result.text


@pytest.mark.parametrize('unit', ['lb', 'kg'])
def test_unit_of_the_question_does_not_change_which_parts_are_too_large(tmp_path, unit):
    """The part is larger by exactly 0.5%. In kg, the two rounded values were a little more than 0.5% apart."""
    columns = ('pop', 'year', 'total', 'middle')
    records = [record(name, base=CATCH, column=name, unit='lb') for name in ('total', 'middle')]
    made = {'book': source([['P', 1990, '2824.79', '2838.91395']], *records, columns=columns)}
    ask = question('catch', [need(base=CATCH, unit=[unit])], ['book/total'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [rule('middle', 'total')]).build('catch')).package
    assert package.counts('book/total') == {'used': 1}
    assert package.counts('book/middle') == {'inside': 1}


def test_rule_between_two_tables_says_that_it_marks_nothing(tmp_path):
    """The stock said "none" in also_counted_in, and its region was in the other table of the same package."""
    names = ('region', 'stock', 'sport')
    records = [record(name, base=CATCH, column=name, level='region' if name == 'region' else 'stock') for name in names]
    made = {'book': source([['P', 1990, 100, 60, 10], ['P', 1991, 101, 61, '']], *records,
                           columns=('pop', 'year', *names))}
    ask = question('catch', [need('stocks', base=CATCH), need('regions', base=CATCH, level='region')],
                   ['book/region', 'book/stock'])
    rules = [rule('stock sport', 'region'), rule('sport', 'stock', partly=True)]
    package = assert_passes(make_workspace(tmp_path, made, [ask], rules).build('catch')).package
    assert [row['also_counted_in'] for row in package.table('stocks')] == ['book/stock', 'book/sport', 'none']
    text = package.column('stocks', 'also_counted_in')['column_description']
    assert text.startswith('Other records in this table that count') and 'in another table of the package' in text
    inside, apart = rule_lines(package)
    assert apart.endswith(' Table stocks has rows of book/sport and book/stock, and table regions has rows of '
                          'book/region for the same keys. Between these two tables this rule marks nothing and '
                          'compares no sums: they can count the same fish.')
    assert inside.startswith('- book/sport in book/stock (') and 'Table ' not in inside


def rule_lines(package):
    """The lines of the reading sheet about the overlap rules."""
    rules = package.readme.split('## Overlap rules that name these records')[1]
    return [line for line in rules.splitlines() if line.startswith('- book/')]


@pytest.mark.parametrize('case', ['default', 'mark', 'partly'])
def test_rule_that_works_in_one_table_can_mark_nothing_in_another(tmp_path, case):
    """The rule took three rows out of the first table. The sheet said that it leaves no row out, for the second one."""
    rows = [['P', 1990 + step, 100 + step, 10 + step] for step in range(3)]
    made = {'book': source(rows, record('total', base=CATCH, column='total'),
                           record('sport', base=CATCH, column='sport', fishery='sport'),
                           columns=('pop', 'year', 'total', 'sport'))}
    ask = question('catch', [need('any_gear', base=CATCH), need('sport_only', base=CATCH, fishery='sport'),
                             need('all_gear', base=CATCH, fishery='all')],
                   ['book/total', 'book/sport'], **({'overlap': 'mark'} if case == 'mark' else {}))
    rules = [rule('sport', 'total', **({'partly': True} if case == 'partly' else {}))]
    package = assert_passes(make_workspace(tmp_path, made, [ask], rules).build('catch')).package
    inside = package.counts('book/sport', need='any_gear')
    assert inside == ({'inside': 3} if case == 'default' else {'used': 3})
    line, = rule_lines(package)
    start = '- book/sport in book/total (proposed): total has sport.'
    partly = ' Only partly: some fish of the part can be outside the whole, and the sums were not compared.'
    # In the first table a row of the part that stays has its mark, so nothing is said about it and the third table.
    assert line == start + (partly if case == 'partly' else '') + ''.join(
        f' Table sport_only has rows of book/sport, and table {other} has rows of book/total for the same keys. '
        'Between these two tables this rule marks nothing and compares no sums: they can count the same fish.'
        for other in ('any_gear', 'all_gear'))


@pytest.mark.parametrize('silent', ['part', 'whole', 'both'])
def test_blank_key_between_two_tables_is_in_the_sheet(tmp_path, silent):
    """The rows had no key in common, so the sheet said nothing, and the blank row can be the other population."""
    rows = [['P' if silent == 'whole' else '', 1990, '', 10], ['P' if silent == 'part' else '', 1990, 100, ''],
            ['R', 1991, 200, 20]]  # the rule must meet a row, or it stops the program
    records = [record('total', base=CATCH, column='total'),
               record('sport', base=CATCH, column='sport', fishery='sport')]
    made = {'book': source(rows, *records, columns=('pop', 'year', 'total', 'sport'))}
    needs = [need('sport_only', base=CATCH, fishery='sport'), need('all_gear', base=CATCH, fishery='all')]
    ask = question('catch', needs, ['book/total', 'book/sport'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [rule('sport', 'total')]).build('catch')).package
    line, = rule_lines(package)
    assert line.endswith(' for the same keys. Between these two tables this rule marks nothing and compares no sums: '
                         'they can count the same fish. Some rows of book/sport in table sport_only, or of book/total '
                         'in table all_gear, have a blank key of this rule. For them the program cannot tell.')


@pytest.mark.parametrize('more', [False, True])
def test_total_of_another_stock_does_not_hide_a_blank_key_between_two_tables(tmp_path, more):
    """One total of Elk in the table of the part took the sentence about Bear away."""
    rows = [['Bear', 1990, 'wild', '', 10], ['', 1990, 'farm', 100, ''], *([['Elk', 1980, 'wild', 90, '']] * more),
            ['Hart', 1991, 'none', 200, 20]]  # the rule must meet a row, or it stops the program
    codes = {'sex': {'wild': 'female', 'farm': 'male', 'none': 'both'}}
    records = [record(name, base=CATCH, column=name, fishery=fishery, sex='=kind', codes=codes)
               for name, fishery in (('total', 'all'), ('sport', 'sport'))]
    made = {'book': source(rows, *records, columns=('pop', 'year', 'kind', 'total', 'sport'))}
    needs = [need('wild', base=CATCH, sex='female'), need('farm', base=CATCH, sex='male')]
    ask = question('catch', needs, ['book/total', 'book/sport'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [rule('sport', 'total')]).build('catch')).package
    line, = rule_lines(package)
    assert line.endswith(': total has sport. Some rows of book/sport in table wild, or of book/total in table farm, '
                         'have a blank key of this rule. For them the program cannot tell.')


def test_blank_total_in_the_table_of_the_part_does_not_hide_a_blank_key(tmp_path):
    """The part and a total beside it had no population name. The two blanks were one key, and the sentence went."""
    rows = [['', 1990, 'wild', 90, ''], ['', 1990, 'wild', '', 10], ['Bear', 1990, 'farm', 100, ''],
            ['Hart', 1991, 'none', 200, 20]]  # the rule must meet a row, or it stops the program
    codes = {'sex': {'wild': 'female', 'farm': 'male', 'none': 'both'}}
    records = [record(name, base=CATCH, column=name, fishery=fishery, sex='=kind', codes=codes)
               for name, fishery in (('total', 'all'), ('sport', 'sport'))]
    made = {'book': source(rows, *records, columns=('pop', 'year', 'kind', 'total', 'sport'))}
    needs = [need('wild', base=CATCH, sex='female'), need('farm', base=CATCH, sex='male')]
    ask = question('catch', needs, ['book/total', 'book/sport'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [rule('sport', 'total')]).build('catch')).package
    line, = rule_lines(package)
    assert line.endswith(': total has sport. Some rows of book/sport in table wild, or of book/total in table farm, '
                         'have a blank key of this rule. For them the program cannot tell.')


def test_two_numbers_of_one_row_without_a_species_meet_between_two_tables(tmp_path):
    """The source does not say which species the row is about, but it is one row, so both numbers are about it."""
    records = [record(name, base=CATCH, column=name, fishery=fishery, keys={'species': 'fish'})
               for name, fishery in (('total', 'all'), ('sport', 'sport'))]
    made = {'book': source([['P', 1990, '', 100, 10], ['P', 1991, 'pink', 100, 10]], *records,
                           columns=('pop', 'year', 'fish', 'total', 'sport'))}
    needs = [need('sport_only', base=CATCH, fishery='sport'), need('all_gear', base=CATCH, fishery='all')]
    ask = question('catch', needs, ['book/total', 'book/sport'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [rule('sport', 'total')]).build('catch')).package
    line, = rule_lines(package)
    assert line.endswith(' for the same keys. Between these two tables this rule marks nothing and compares no sums: '
                         'they can count the same fish.')


def test_two_blank_keys_in_two_tables_do_not_meet(tmp_path):
    """Two rows without a population name are not rows of the same population, and they can be."""
    rows = [['', 1990, 'pink', '', 10], ['', 1990, 'pink', 100, ''], ['R', 1990, 'chum', 200, 20]]
    records = [record(name, base=CATCH, column=name, fishery=fishery, keys={'species': 'fish'})
               for name, fishery in (('total', 'all'), ('sport', 'sport'))]
    made = {'book': source(rows, *records, columns=('pop', 'year', 'fish', 'total', 'sport'))}
    needs = [need('sport_only', base=CATCH, fishery='sport', species=['pink']),
             need('all_gear', base=CATCH, fishery='all', species=['pink'])]
    ask = question('catch', needs, ['book/total', 'book/sport'])
    package = assert_passes(make_workspace(tmp_path, made, [ask], [rule('sport', 'total')]).build('catch')).package
    line, = rule_lines(package)
    assert line.endswith(': total has sport. Some rows of book/sport in table sport_only, or of book/total in table '
                         'all_gear, have a blank key of this rule. For them the program cannot tell.')


def test_order_of_the_parts_of_a_rule_does_not_change_the_sheet(tmp_path):
    """The digest of the rule was the same, and the sheet named the parts in another order."""
    names, sheets = ('region', 'stock', 'sport'), []
    for parts in ('stock sport', 'sport stock'):
        records = [record(name, base=CATCH, column=name, level='region' if name == 'region' else 'stock')
                   for name in names]
        made = {'book': source([['P', 1990, 100, 60, 10]], *records, columns=('pop', 'year', *names))}
        ask = question('catch', [need('stocks', base=CATCH), need('regions', base=CATCH, level='region')],
                       ['book/region', 'book/stock'])
        workspace = make_workspace(tmp_path / parts, made, [ask], [rule(parts, 'region', why='The region has both.')])
        sheets.append(assert_passes(workspace.build('catch')).package.readme)
    assert sheets[0] == sheets[1] and 'has rows of book/sport and book/stock, and table' in sheets[0]


@pytest.mark.parametrize('case', ['two species', 'another population'])
def test_two_tables_with_other_fish_do_not_count_the_same_fish(tmp_path, case):
    """The sheet compared only the names of the records. One table had only sockeye, and the other one only chum."""
    one, two = ('sockeye', 'chum') if case == 'two species' else ('sockeye', 'sockeye')
    rows = [[pop, 1990 + step, fish, 100 + step, 10 + step, gear] for step in range(3)
            for pop, gear in (('Seymour', 'net'), ('Fraser', 'rod')) for fish in sorted({one, two})]
    keys = {'species': 'fish'}
    sport = record('sport', base=CATCH, column='sport', keys=keys, sex='=sexes',
                   codes={'sex': {'net': 'both', 'rod': 'female'}}, level='stream')
    made = {'book': source(rows, record('total', base=CATCH, column='total', keys=keys), sport,
                           columns=('pop', 'year', 'fish', 'total', 'sport', 'sexes'))}
    other = case == 'another population'
    sexes = {'sex': 'female'} if other else {}
    ask = question('catch', [need('streams', base=CATCH, level='stream', species=[one], **sexes),
                             need('stocks', base=CATCH, species=[two])], ['book/total', 'book/sport'])
    rules = [rule('sport', 'total', **({'population': 'Seymour'} if other else {}))]
    package = assert_passes(make_workspace(tmp_path, made, [ask], rules).build('catch')).package
    assert {row['population'] for row in package.table('streams')} == ({'Fraser'} if other else {'Fraser', 'Seymour'})
    line, = rule_lines(package)
    assert line.endswith(': total has sport.')


def test_rule_names_exact_records_and_a_rule_can_name_one_population(tmp_path):
    rows = [['P', 1990, 100, 60, 61], ['Q', 1990, 200, 70, 71]]
    workspace = book(tmp_path, rows, [rule('part', 'total', population='P')], names=('total', 'part', 'part-two'),
                     use=['book/total', 'book/part'])
    package = assert_passes(workspace.build('catch')).package
    assert kept(package) == [('part', 'Q', '1990'), ('part-two', 'P', '1990'), ('part-two', 'Q', '1990'),
                             ('total', 'P', '1990'), ('total', 'Q', '1990')]


@pytest.mark.parametrize('mode', ['default', 'mark'])
def test_rule_can_name_the_population_of_the_whole(tmp_path, mode):
    """A part with another name than its whole: every population of the whole record matched its species and year."""
    rows = [['Lake', 1991, 100, ''], ['Other', 1990, 200, ''], ['Other', 1991, 201, ''], ['North Arm', 1990, '', 30],
            ['North Arm', 1991, '', 31]]
    within = rule('part', 'total', 'species', 'year', population='North Arm', whole_population='Lake')
    workspace = book(tmp_path, rows, [within], names=('total', 'part'), use=['book/total', 'book/part'],
                     **({'overlap': 'mark'} if mode == 'mark' else {}))
    package = assert_passes(workspace.build('catch')).package
    assert '- book/part [North Arm] in book/total [Lake] (proposed): total has part.' in package.readme.splitlines()
    if mode == 'mark':
        marks = {(row['population'], row['year']): row['also_counted_in'] for row in package.table('fish')}
        assert marks == {('Lake', '1991'): 'book/part', ('North Arm', '1991'): 'book/total',
                         ('North Arm', '1990'): 'none', ('Other', '1990'): 'none', ('Other', '1991'): 'none'}
    else:
        assert kept(package) == [('part', 'North Arm', '1990'), ('total', 'Lake', '1991'), ('total', 'Other', '1990'),
                                 ('total', 'Other', '1991')]
    assert 'within: book/part [North Arm] in book/total [Lake]: digest' in assert_passes(workspace.check('catch')).out


def test_population_of_the_whole_that_has_no_row_is_a_fault(tmp_path):
    rows = [['Lake', 1991, 100, ''], ['North Arm', 1991, '', 31]]
    within = rule('part', 'total', 'species', 'year', population='North Arm', whole_population='Lak')
    workspace = book(tmp_path, rows, [within], names=('total', 'part'), use=['book/total', 'book/part'])
    assert_fault(workspace.check(), 'relations.toml', 'rule 1', "'book/part' [North Arm]", "'book/total' [Lak]",
                 'share no row', 'that a record leaves out')


def test_rule_that_meets_only_in_rows_of_a_species_outside_the_list_is_a_fault(tmp_path):
    """No question can use such a row, so the rule marked nothing, and check said nothing."""
    rows = [['P', 1990, 'mixed', 100, 60], ['P', 1991, 'pink', 100, ''], ['P', 1992, 'pink', '', 60]]
    records = [record(name, base=CATCH, column=name, keys={'species': 'fish'},
                      codes={'species': {'mixed': 'other', 'pink': 'pink'}}) for name in ('total', 'middle')]
    made = {'book': source(rows, *records, columns=('pop', 'year', 'fish', 'total', 'middle'))}
    ask = question('catch', [need(base=CATCH)], ['book/total', 'book/middle'])
    assert_fault(make_workspace(tmp_path, made, [ask], [rule('middle', 'total')]).check(), 'relations.toml', 'rule 1',
                 'share no row')


def test_rule_whose_rows_meet_only_by_a_blank_key_is_a_fault_that_names_this_cause(tmp_path):
    """Both rows have a number and a year, and no record leaves them out: the fault named only these causes."""
    rows = [['P', 1990, 'E', 100, ''], ['P', 1990, '', '', 60]]
    workspace = book(tmp_path, rows, [rule('middle', 'total', 'population', 'species', 'region', 'year')],
                     names=('total', 'middle'), region=True)
    assert_fault(workspace.check(), 'relations.toml', 'rule 1', 'share no row', 'region', 'or a blank key')


@pytest.mark.parametrize('sibling', [True, False])
def test_two_splits_of_one_whole_need_a_rule_between_them(tmp_path, sibling):
    """Gear and zone both add up to the total, which is blank in 1991. The manual gives the rule."""
    rows = [['P', 1990, 100, 60, 70], ['P', 1991, '', 61, 71]]
    rules = [rule('gear', 'total'), rule('zone', 'total'), *([rule('zone', 'gear', partly=True)] if sibling else [])]
    workspace = book(tmp_path, rows, rules, names=('total', 'gear', 'zone'),
                     use=['book/total', 'book/gear', 'book/zone'])
    package = assert_passes(workspace.build('catch')).package
    assert kept(package) == [('gear', 'P', '1991'), ('total', 'P', '1990'), ('zone', 'P', '1991')]
    marks = {row['record']: row.get('also_counted_in', 'none') for row in package.table('fish')}
    assert marks == {'book/total': 'none', 'book/gear': 'book/zone' if sibling else 'none',
                     'book/zone': 'book/gear' if sibling else 'none'}


# --- Step 5: join -----------------------------------------------------------------------------------------------------

JOIN = {'left': 'spawners', 'right': 'children', 'assumption': 'The spawners are the parents of the recruits.'}


def join_workspace(folder, left, right, use=('left/count', 'right/count'), left_basis='spawning', **join):
    needs = [need('spawners', year_basis=left_basis), need('children', base=RECRUITS)]
    ask = question('pair', needs, list(use), join=JOIN | join)
    return make_workspace(folder, left | right, [ask])


def test_join_needs_the_same_authority_population_species_and_year(tmp_path):
    """Two offices can use one name for two stocks, so an equal name of another authority is no partner."""
    columns = ('pop', 'year', 'species', 'n')
    keys = {'species': 'species'}
    left = {'left': source([['P', 1990, 'pink', 51], ['P', 1991, 'pink', 52], ['P', 1992, 'chum', 53],
                            ['Lone', 1990, 'pink', 54]], record(keys=keys), columns=columns, authority='One')}
    right = {'right': source([['P', 1990, 'pink', 151], ['P', 1992, 'pink', 153], ['P', 1995, 'pink', 155]],
                             record(base=RECRUITS, keys=keys), columns=columns, authority='One'),
             'far': source([['P', 1991, 'pink', 161]], record(base=RECRUITS, keys=keys), columns=columns,
                           authority='Two')}
    workspace = join_workspace(tmp_path, left, right, same_source=False)
    package = assert_passes(workspace.build('pair')).package
    unit, = package.table('units')
    assert (unit['population'], unit['species'], unit['year']) == ('P', 'pink', '1990')
    assert {'51', '151', 'left/count#2', 'right/count#2'} <= set(unit.values())
    without = {(row['need'], row['record'], row['population'], row['species']): (int(row['rows']), row['years'][:4])
               for row in package.provenance('left_out.csv')}
    assert without == {
        ('spawners', 'left/count', 'P', 'pink'): (1, '1991'), ('spawners', 'left/count', 'P', 'chum'): (1, '1992'),
        ('spawners', 'left/count', 'Lone', 'pink'): (1, '1990'),
        ('children', 'right/count', 'P', 'pink'): (2, '1992'), ('children', 'far/count', 'P', 'pink'): (1, '1991')}


def test_join_pairs_two_rows_without_a_species_and_the_reading_sheet_counts_these_pairs(tmp_path):
    """The two rows can be two species, so a person must see how many pairs have no species. Blank is not pink."""
    columns = ('pop', 'year', 'species', 'n')
    keys = {'species': 'species'}
    left = [['P', 1990, 'pink', 51], ['P', 1991, '', 52], ['P', 1992, '', 53], ['', 1993, 'pink', 54]]
    right = [['P', 1990, 'pink', 151], ['P', 1991, '', 152], ['P', 1992, 'pink', 153], ['', 1993, 'pink', 154]]
    for name, rows in (('some', (left, right)), ('none', (left[:1], right[:1]))):
        workspace = join_workspace(
            tmp_path / name, {'left': source(rows[0], record(keys=keys), columns=columns, authority='One')},
            {'right': source(rows[1], record(base=RECRUITS, keys=keys), columns=columns, authority='One')},
            same_source=False)
        package = assert_passes(workspace.build('pair')).package
        pairs = {(unit['species'], unit['year']) for unit in package.table('units')}
        lines = [line for line in package.readme.splitlines() if 'does not state the species' in line]
        if name == 'some':
            assert pairs == {('pink', '1990'), ('not_stated', '1991')}
            assert len(lines) == 1 and ': 1. They are paired' in lines[0], lines
        else:
            assert pairs == {('pink', '1990')} and not lines, lines


@pytest.mark.parametrize('join, partners', [
    ({}, {'one/young#2'}), ({'same_source': True}, {'one/young#2'}),
    ({'same_source': False}, {'one/young#2', 'two/count#2'})])
def test_join_stays_inside_one_source_if_the_question_does_not_open_it(tmp_path, join, partners):
    """Two sources use the same names. One right row from each source is no repeat."""
    one = source([['P', 1990, 51, 151]], record(), record('young', base=RECRUITS, column='m'),
                 columns=('pop', 'year', 'n', 'm'), authority='One')
    two = source([['P', 1990, 161]], record(base=RECRUITS), authority='One')
    workspace = join_workspace(tmp_path, {'one': one}, {'two': two}, use=['one/count', 'one/young'], **join)
    units = assert_passes(workspace.build('pair')).package.table('units')
    assert len(units) == len({unit['unit_id'] for unit in units}) == len(partners)
    assert {cell for unit in units for cell in unit.values() if cell in ('one/young#2', 'two/count#2')} == partners


@pytest.mark.parametrize('side', ['left', 'right'])
def test_join_with_a_repeat_on_one_side_stops(tmp_path, side):
    """A repeat makes a number count two times in every sum."""
    single, double = [['P', 1990, 51]], [['P', 1990, 51], ['P', 1990, 52]]
    left = {'left': source(double if side == 'left' else single, record(row='one visit'), authority='One')}
    right = {'right': source([[stock, year, number + 100] for stock, year, number in
                              (double if side == 'right' else single)],
                             record(base=RECRUITS, row='one visit'), authority='One')}
    result = join_workspace(tmp_path, left, right, same_source=False).build('pair')
    assert_fault(result, 'join')
    assert not result.package.folder.exists()


def test_join_of_a_row_with_itself_is_a_fault(tmp_path):
    """Both needs accepted a source that does not state the sex, so each number was paired with itself."""
    made = {'river': source(series('Bear', numbers(500, 3)), record(sex='?'))}
    needs = [need('everyone', sex=['both', '?']), need('females', sex=['female', '?'])]
    ask = question('share', needs, ['river/count'], join={'left': 'females', 'right': 'everyone',
                                                          'assumption': 'The two counts are of one stock.'})
    workspace = make_workspace(tmp_path, made, [ask])
    result = workspace.build('share')
    assert_fault(result, 'join', 'one number of a source answers both needs')
    assert not result.package.folder.exists()


def test_join_of_a_number_with_itself_under_two_records_is_a_fault(tmp_path):
    """One record had the year basis brood and the other spawning, which a join takes as the same year."""
    made = {'river': source(series('Bear', numbers(500, 3)), record('a', RECRUITS),
                            record('b', RECRUITS, year_basis='spawning'))}
    needs = [need('one', RECRUITS, year_basis='brood'), need('two', RECRUITS, year_basis='spawning')]
    ask = question('share', needs, ['river/a'], join={'left': 'one', 'right': 'two', 'assumption': 'One stock.'})
    assert_fault(make_workspace(tmp_path, made, [ask]).build('share'), 'one number of a source answers both needs')


def test_blank_key_gives_no_partner_in_a_join(tmp_path):
    """Two rows without a population name are not rows of the same population."""
    left = {'left': source([['P', 1990, 51], ['', 1991, 52]], authority='One')}
    right = {'right': source([['P', 1990, 151], ['', 1991, 152]], record(base=RECRUITS), authority='One')}
    package = assert_passes(join_workspace(tmp_path, left, right, same_source=False).build('pair')).package
    assert [unit['year'] for unit in package.table('units')] == ['1990']


def test_join_takes_the_recruits_on_the_left_or_on_the_right(tmp_path):
    """With the recruits on the left the build stopped: `brood and spawning are not the same year`."""
    both = source([['P', 1990, 51, 151]], record(), record('young', base=RECRUITS, column='m'),
                  columns=('pop', 'year', 'n', 'm'))
    needs = [need('spawners', year_basis='spawning'), need('children', base=RECRUITS)]
    ask = question('pair', needs, ['both/count', 'both/young'], join=JOIN | {'left': 'children', 'right': 'spawners'})
    unit, = assert_passes(make_workspace(tmp_path, {'both': both}, [ask]).build('pair')).package.table('units')
    assert (unit['children'], unit['spawners']) == ('151', '51')


@pytest.mark.parametrize('key', ['part', 'region'])
@pytest.mark.parametrize('places, pairs', [(('north', 'south'), 0), (('north', 'north'), 1), (('north', ''), 1)])
def test_join_does_not_pair_two_different_parts_or_regions(tmp_path, key, places, pairs):
    """One stock name in two places: the spawners of the north were paired with the recruits of the south."""
    rows = [['Bear', 1990, places[0], 51, ''], ['Bear', 1990, places[1], '', 151]]
    records = [record(keys={key: 'place'}), record('young', base=RECRUITS, column='m', keys={key: 'place'})]
    one = {'left': source(rows, *records, columns=('pop', 'year', 'place', 'n', 'm'))}
    result = join_workspace(tmp_path, one, {}, use=['left/count', 'left/young']).build('pair')
    if pairs:
        assert len(assert_passes(result).package.table('units')) == pairs
    else:
        assert_fault(result, 'join', key)
        assert 'north' not in result.text and not result.package.folder.exists()


def test_join_of_two_different_kinds_of_year_is_a_fault(tmp_path):
    """Spawning year of the parents = brood year of the recruits. A return year is another year."""
    left = {'left': source([['P', 1990, 51]], record(year_basis='return'), authority='One')}
    right = {'right': source([['P', 1990, 151]], record(base=RECRUITS), authority='One')}
    result = join_workspace(tmp_path, left, right, left_basis='return', same_source=False).build('pair')
    assert_fault(result, 'return', 'brood')


@pytest.mark.parametrize('left_basis, right_basis', [('?', '?'), ('spawning', '?'), ('?', 'brood')])
def test_join_of_a_year_that_the_source_does_not_explain_is_a_fault(tmp_path, left_basis, right_basis):
    """Two times "not stated" was taken for the same kind of year, and the pair came without a warning."""
    left = {'left': source([['P', 1990, 51]], record(year_basis=left_basis), authority='One')}
    right = {'right': source([['P', 1990, 151]], record(base=RECRUITS, year_basis=right_basis), authority='One')}
    result = join_workspace(tmp_path, left, right, left_basis=left_basis, same_source=False).build('pair')
    assert_fault(result, 'pair.toml: join', 'does not state the year basis')


def test_units_keep_what_both_sides_do_not_state_and_both_flags(tmp_path):
    rows = [['P', 1990, 51, 151, 'not surveyed before', 'one scale only']]
    records = [record(sex='?', keys={'flag': 'a'}),
               record('young', base=RECRUITS, column='m', origin='?', keys={'flag': 'b'})]
    one = {'left': source(rows, *records, columns=('pop', 'year', 'n', 'm', 'a', 'b'))}
    workspace = join_workspace(tmp_path, one, {}, use=['left/count', 'left/young'])
    unit, = assert_passes(workspace.build('pair')).package.table('units')
    assert {'sex', 'origin', 'not surveyed before', 'one scale only', 'left/count#2', 'left/young#2'} <= set(
        unit.values())
    assert list(unit.values()).count('left') == 2, 'the source of both sides'


# --- Step 6: terms ----------------------------------------------------------------------------------------------------

TERM_CELLS = ('term_iri', 'term_type', 'property_iri', 'entity_iri', 'constraint_iri', 'statistical_modifier_iri')
# name of the need: facets of the record, the limit that the description must name
NO_TERM = {
    'females': ({'sex': 'female'}, 'sex'), 'silent': ({'sex': '?'}, 'sex'),
    'worded': ({'sex': '!males seen from the air'}, 'sex'), 'wild': ({'origin': 'natural'}, 'origin'),
    'eggs': ({'adjustment': 'effective'}, 'adjustment'), 'age': ({'maturity': '?'}, 'maturity'),
    'jacks': ({'maturity': 'all'}, 'maturity'), 'index': ({'scale': 'relative'}, 'scale'),
    'peak': ({'statistic': 'peak'}, 'statistic'), 'unsaid': ({'statistic': '?'}, 'statistic'),
    'walks': ({'statistic': '!the mean of three walks'}, 'statistic'),
}


@pytest.fixture(scope='module')
def terms(tmp_path_factory, network):  # noqa: F811
    """One need and one source for each case, all in one package.

    The needs of NO_TERM accept only their own facets, so each takes only its own source. The need for `!words` must
    accept any sex; it takes only its own source because that source is the only one about coho. The same holds for
    the statistic in other words, with chum.
    """
    sources, needs = {}, []
    strict = {'sex': 'both', 'adjustment': 'none', 'origin': 'all', 'maturity': 'adults', 'made_by': 'expanded'}
    for step, (name, (facets, _)) in enumerate(NO_TERM.items()):
        fish = {'worded': 'coho', 'walks': 'chum'}.get(name, 'sockeye')
        made = record(made_by='expanded', keys={'species': f'={fish}'}, **facets)
        sources[f'{name}-source'] = source([['P', 1901 + step, 301 + step]], made)
        accepts = {facet: 'any' if value.startswith('!') else [value] for facet, value in facets.items()}
        needs.append(need(name, **(strict | accepts), species=[fish]))
    sources['plain'] = source([['P', 1950, 401]], record(year_basis='return'))
    sources['caught'] = source([['P', 1950, 402]], record(base=CATCH))
    sources['sport'] = source([['P', 1951, 403]], record(base=CATCH, fishery='sport'))
    sources['young'] = source([['P', 1950, 404]], record(base=RECRUITS))
    sources['basis'] = source([['P', 1952, 405]], record(made_by='modelled', year_basis='survey'))
    sources['later'] = source([['P', 1953, 406]], record(made_by='modelled', year_basis='return'))
    sources['sum'] = source([['P', 1954, 407]], record(level='area'))
    sources['mean'] = source([['P', 1955, 408]], record(level='area', statistic='mean'))
    needs += [need('plain', made_by='counted'), need('caught', base=CATCH, fishery='all'),
              need('sport', base=CATCH, fishery='sport'), need('all_catch', base=CATCH), need('young', base=RECRUITS),
              need('mixed', made_by='modelled'), need('statistics', level='area')]
    ask = question('terms', needs, [f'{name}/count' for name in ('plain', 'caught', 'sport', 'young', 'basis')])
    return assert_passes(make_workspace(tmp_path_factory.mktemp('terms'), sources, [ask]).build('terms')).package


@pytest.mark.parametrize('name, term, stage, basis', [
    ('plain', GCDFO + 'SpawnerAbundance', SMN + 'SpawnerStageContext', SMN + 'ReturnYearBasis'),
    ('young', SMN + 'RecruitAbundance', GCDFO + 'RecruitStageContext', SMN + 'BroodYearBasis'),
    ('caught', SMN + 'CatchAbundance', SMN + 'CatchContext', SMN + 'CatchYearBasis')])
def test_value_has_a_shared_term_if_the_term_says_all_limits(terms, name, term, stage, basis):
    column = terms.column(name, 'value')
    assert column['column_role'] == 'measurement'
    assert column['term_iri'] == term
    assert column['property_iri'] == SMN + 'Abundance'
    assert column['entity_iri'] and column['unit_iri'] and column['unit_label']
    assert stage in column['constraint_iri'] and basis in column['constraint_iri']
    assert column['statistical_modifier_iri'] == SMN + 'TotalStatisticalModifier'
    assert not column['column_description'].startswith('No term of the closed list')


@pytest.mark.parametrize('name, missing', [(name, case[1]) for name, case in NO_TERM.items()] + [
    ('sport', 'fishery'), ('all_catch', 'fishery')])
def test_value_has_no_shared_term_if_a_limit_is_missing(terms, name, missing):
    """A nearby term alone would let a join mix effective females with all spawners.

    `jacks`: the shared term says adult salmon, so a count with jacks is not what it says.
    """
    column = terms.column(name, 'value')
    assert column['column_role'] == 'attribute'
    assert [column[cell] for cell in TERM_CELLS] == [''] * 6
    text = column['column_description']
    assert text.startswith('No term of the closed list states this meaning.')
    assert missing in text and 'does not mean the same: do not join on it' in text
    assert 'The nearest term of the list, ' in text and 'No shared term' not in text, 'the vocabularies can have one'
    assert ('CatchAbundance' if 'catch' in name or name == 'sport' else 'SpawnerAbundance') in text
    assert column['unit_label'] and column['unit_iri']


def test_text_names_a_limit_in_the_words_of_the_list_or_of_the_source(terms):
    """A reader of the dictionary must not need records.json to learn what the source says."""
    assert 'sex: females only' in terms.column('females', 'value')['column_description']
    assert 'sex: not stated' in terms.column('silent', 'value')['column_description']
    assert 'sex: the record says "males seen from the air"' in terms.column('worded', 'value')['column_description']
    assert 'statistic: the record says "the mean of three walks"' in terms.column('walks', 'value')[
        'column_description']


def test_meaning_without_a_compound_term_names_its_limits(tmp_path):
    """Mean fork lengths of females. The closed list has no compound term for a length, so the text says it all."""
    made = record(base=LENGTH, sex='female', origin='!fish of the spring run')
    workspace = make_workspace(tmp_path, {'alpha': source(series('P', [601, 602]), made)},
                               [question('all', [need(base=LENGTH)], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    column = package.column('fish', 'value')
    text = column['column_description']
    assert column['column_role'] == 'attribute' and [column[cell] for cell in TERM_CELLS] == [''] * 6
    assert text.startswith('The closed list has no shared term for this property and stage. It is: length of a fish, '
                           'in millimetre, with ')
    assert 'No shared term states this meaning' not in text, 'the program knows only its own list'
    for words in ('stage: fish that came back to the river', 'sex: females only', 'statistic: mean',
                  'origin: the record says "fish of the spring run"', 'length_type: fork length',
                  'year_basis: the year in which the fish came back'):
        assert words in text, words
    assert f'The value: {text}' in package.readme
    links = package.provenance_path('links.nq').read_text(encoding='utf-8')
    assert text.replace('"', '\\"') in links, 'a quote mark is written as \\" in N-Quads'
    plain = make_workspace(tmp_path / 'plain', {'alpha': source(series('P', [601, 602]), record(base=LENGTH))},
                           [question('all', [need(base=LENGTH)], ['alpha/count'])])
    text = assert_passes(plain.build('all')).package.column('fish', 'value')['column_description']
    assert 'sex:' not in text and 'origin:' not in text, 'both sexes and all origins together are no limit'
    rows = [['P', 1990, 'F', 601], ['P', 1991, 'T', 702]]
    made = record(base=LENGTH, length_type='=kind', codes={'length_type': {'F': 'fork', 'T': 'total'}})
    mixed = make_workspace(tmp_path / 'mixed', {'alpha': source(rows, made, columns=('pop', 'year', 'kind', 'n'))},
                           [question('all', [need(base=LENGTH)], ['alpha/count'])])
    text = assert_passes(mixed.build('all')).package.column('fish', 'value')['column_description']
    assert 'length_type: fork length (some rows); length_type: total length (some rows)' in text


def test_two_stages_in_one_column_do_not_say_that_the_list_lacks_a_term(tmp_path):
    """The list has a term for spawners. It has none for a column with spawners and runs."""
    sources = {'a': source([['P', 1990, 41]]), 'b': source([['P', 1990, 52]], record(stage='run'))}
    ask = question('all', [need(stage=['spawner', 'run'])], ['a/count', 'b/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    column = package.column('fish', 'value')
    assert column['column_description'].startswith('No term of the closed list states this meaning. It is: ')
    assert 'The closed list has no shared term' not in package.readme
    assert [column[cell] for cell in TERM_CELLS] == [''] * 6
    # The list has no term for a length at any stage, and the program knows only its own list.
    sources = {name: source([['P', 1990, value]], record(base=LENGTH, stage=stage))
               for name, value, stage in (('a', 601, 'returning_adult'), ('b', 602, 'catch'))}
    ask = question('all', [need(base=LENGTH, stage=['returning_adult', 'catch'])], ['a/count', 'b/count'])
    package = assert_passes(make_workspace(tmp_path / 'length', sources, [ask]).build('all')).package
    assert package.column('fish', 'value')['column_description'].startswith('The closed list has no shared term for ')


def test_only_a_constant_meaning_goes_into_the_term_cells(terms):
    """The need `mixed` has two year bases. They are a column, and no cell claims one of them."""
    column = terms.column('mixed', 'value')
    assert SMN + 'SpawnerStageContext' in column['constraint_iri']
    assert 'YearBasis' not in column['constraint_iri']
    assert column['statistical_modifier_iri'] == SMN + 'TotalStatisticalModifier'
    assert {row['year_basis'] for row in terms.table('mixed')} == {'survey', 'return'}


def test_two_statistics_in_one_column_give_no_term(terms):
    """A mean of counts is not the number of spawners, so a column with totals and means gets no shared term.

    The text says that only some rows are means: without these words it says that all are.
    """
    column = terms.column('statistics', 'value')
    assert column['column_role'] == 'attribute' and [column[cell] for cell in TERM_CELLS] == [''] * 6
    assert 'statistic: mean (some rows)' in column['column_description']
    assert '(some rows)' not in terms.column('females', 'value')['column_description']
    assert {row['statistic'] for row in terms.table('statistics')} == {'total', 'mean'}


def test_recruits_with_jacks_are_not_called_adult(terms):
    """The term for recruits is written for adults and jacks together, so its text must not say adult."""
    assert terms.column('young', 'value')['column_description'] == (
        'Number of recruits, in fish, with stage: recruits; level: one stock, as the authority names it; scale: an '
        'absolute amount, not an index; year_basis: the year in which the parents of the counted fish spawned.')


def test_text_names_the_limits_also_if_a_shared_term_is_written(terms):
    """The text was `Number of fish that are present, in fish.`, without a word on jacks or on the kind of year."""
    text = terms.column('plain', 'value')['column_description']
    for words in ('Number of fish that are present, in fish, with ', 'stage: fish on the spawning grounds',
                  'level: one stock', 'maturity: adults without jacks and jills', 'scale: an absolute amount',
                  'year_basis: the year in which the fish came back'):
        assert words in text, words
    assert 'made_by' not in text and 'sex' not in text
    mixed = terms.column('mixed', 'value')
    assert mixed['term_iri'] and mixed['column_description'].count('(some rows)') == 2, 'two kinds of year'


def test_recruits_by_return_year_are_not_said_to_be_of_one_brood_year(tmp_path):
    made = record(base=RECRUITS, year_basis='return')
    workspace = make_workspace(tmp_path, {'alpha': source([['P', 1990, 41]], made)},
                               [question('all', [need(base=RECRUITS)], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    text = package.column('fish', 'value')['column_description']
    assert 'brood' not in text and 'parents' not in text and 'brood' not in package.readme
    assert 'year_basis: the year in which the fish came back' in text


def test_age_class_or_another_part_gives_no_term(tmp_path):
    """Recruits of one age had the term and the text of all recruits of the brood year."""
    rows = [['P', 1990, age, number] for age, number in (('4', 41), ('5', 42))]
    made = source(rows, record(base=RECRUITS, keys={'part': 'age'}), columns=('pop', 'year', 'age', 'n'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need(base=RECRUITS)], ['alpha/count'])])
    column = assert_passes(workspace.build('all')).package.column('fish', 'value')
    assert column['column_role'] == 'attribute' and [column[cell] for cell in TERM_CELLS] == [''] * 6
    assert 'part: a row can be only a part of the population or year, see the column part' in column[
        'column_description']


def test_no_cell_has_a_wider_or_an_invented_term(terms):
    """Each address in the dictionary and in the codes is in the vocabulary files, or is a unit or a taxon."""
    text = ''.join((SNAPSHOT.parent / one['commit'] / one['file'].split('/')[-1]).read_text(encoding='utf-8')
                   for one in json.loads(SNAPSHOT.read_text(encoding='utf-8')))
    cells = [cell for name in ('column_dictionary', 'codes') for row in terms.metadata(name)
             for key, cell in row.items() if key.endswith('_iri') and cell]
    for address in {part for cell in cells for part in cell.replace(';', ' ').split()}:
        assert address.startswith('http'), address
        if address.startswith((SMN, GCDFO)):
            name = address.removeprefix(SMN).removeprefix(GCDFO)
            assert f':{name} ' in text or f'{name}>' in text, address
