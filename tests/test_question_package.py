"""The package: tables, dictionary, provenance, reading sheet, second reading, installation and closed values.

The packages of the committed workspace are built one time for this file. The numbers in the assertions were counted by
hand from the invented tables in `tests/fixtures/question_package`.
"""

import contextlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import warnings
from collections import Counter
from datetime import date
from pathlib import Path

import duckdb
import metasalmonpy
import pyoxigraph
import pytest
from question_package_helpers import (CATCH, FIXTURE, RECRUITS, RELEASES, ROOT, SNAPSHOT, Package, assert_fault,
                                      assert_passes, copy_fixture, event_path, is_write, leaves, make_workspace, need,
                                      network, numbers, question, read_csv, record, run_main, series,  # noqa: F401
                                      sha256, source, total, watching, whole, write_csv)

QUESTIONS = ('effective-females', 'recruits-per-spawner', 'harvest', 'stream-spawners')
OFFICE = 'river-office/effective-females'
COPY = 'lake-archive/escapement'
CLOSED_WORDS = (b'Dellimar', b'closed fence')
CLOSED_NUMBER = re.compile(rb'(?<!\w)777[1-5]\d\d(?!\w)')


@pytest.fixture(scope='module')
def fixture_workspace(tmp_path_factory, network):  # noqa: F811
    return copy_fixture(tmp_path_factory.mktemp('fixture'))


@pytest.fixture(scope='module')
def results(fixture_workspace):
    return {name: assert_passes(fixture_workspace.build(name)) for name in QUESTIONS}


@pytest.fixture(scope='module')
def packages(results):
    return {name: result.package for name, result in results.items()}


@pytest.fixture
def females(packages):
    return packages['effective-females']


# --- Data tables ------------------------------------------------------------------------------------------------------

def test_columns_of_a_data_table(females):
    """In the order of section 9. The four facets vary or are not stated; no row has a part or a code that varies."""
    assert list(females.table('effective_females')[0]) == [
        'row_id', 'record', 'source', 'authority', 'population', 'region', 'species', 'year', 'value', 'unit',
        'printed_value', 'printed_unit', 'origin', 'scale', 'made_by', 'maturity', 'not_stated', 'same_numbers_as',
        'source_flag', 'source_table', 'source_column', 'source_record']


def test_each_number_is_the_number_of_its_source_cell(females):
    office = read_csv(FIXTURE / 'sources/river-office/annual.csv')
    archive = read_csv(FIXTURE / 'sources/lake-archive/broods.csv')
    expected = {}
    for place, row in enumerate(office, start=2):
        if row['Stock'] in ('Ambrel', 'Brantow') and row['Year'] < '2002' and row['EFS'] != 'NA':
            expected[f'{OFFICE}#{place}'] = (row['Stock'], row['Region'], row['Year'], row['EFS'], row['Comment'])
    for place, row in enumerate(archive, start=2):
        if row['Group'] != 'Corvane Lake':
            expected[f'{COPY}#{place}'] = (row['Group'], '', row['BroodYear'], row['Escapement'], '')
    rows = females.table('effective_females')
    assert len(rows) == 23 + 24
    assert {row['row_id']: (row['population'], row['region'], row['year'], row['printed_value'], row['source_flag'])
            for row in rows} == expected
    for row in rows:
        assert row['row_id'] == f'{row["record"]}#{row["source_record"]}'
        assert row['record'].startswith(row['source'] + '/')
        assert float(row['value']) == float(row['printed_value'])
        assert (row['species'], row['unit'], row['printed_unit']) == ('sockeye', 'fish', 'fish')
    first = next(row for row in rows if row['row_id'] == f'{OFFICE}#2')
    assert (first['authority'], first['source_table'], first['source_column']) == ('River-Office-stock', 'annual',
                                                                                   'EFS')


def test_rows_are_sorted_by_record_and_source_record(packages):
    for name, table in (('effective-females', 'effective_females'), ('recruits-per-spawner', 'spawners')):
        keys = [(row['record'], int(row['source_record'])) for row in packages[name].table(table)]
        assert keys == sorted(keys) and len(set(keys)) == len(keys)


def test_not_stated_is_written_on_each_row(packages):
    rows = packages['effective-females'].table('effective_females')
    missing = {row['source']: set(row['not_stated'].split('; ')) for row in rows}
    assert missing == {'river-office': {'origin', 'made_by'},
                       'lake-archive': {'origin', 'scale', 'made_by', 'maturity'}}
    assert {row['scale'] for row in rows} == {'absolute', 'not_stated'}
    streams = packages['stream-spawners'].table('stream_spawners')
    assert {row['not_stated'] for row in streams} == {'none'}


def test_facets_that_vary_by_row_are_columns_with_the_words_of_the_source(packages):
    rows = packages['stream-spawners'].table('stream_spawners')
    facts = [(row['population'], row['year'], row['value'], row['scale'], row['made_by']) for row in rows]
    outside = 'stated_outside_the_list'
    assert facts == [
        ('Upper Ambrel Brook', '1995', '212', 'absolute', 'counted'),
        ('Upper Ambrel Brook', '1996', '187', 'absolute', 'counted'),
        ('Upper Ambrel Brook', '1997', '241', 'relative', 'expanded'),
        ('Upper Ambrel Brook', '1998', '199', 'relative', 'expanded'),
        ('Quill Beck', '1995', '64', 'relative', 'expanded'), ('Quill Beck', '1998', '0', 'absolute', 'counted'),
        ('Tarn Burn', '1996', '46', 'relative', outside)]
    assert 'scale: 1' in rows[0]['source_words'] and 'made_by: fence' in rows[0]['source_words']
    assert 'made_by: boat' in rows[-1]['source_words']
    assert packages['stream-spawners'].counts('stream-walks/adults') == {'missing': 1, 'species': 1, 'facet': 2,
                                                                         'used': 7}


def test_total_with_parts(packages):
    """The parts stay only in the year without a total. In South Reach 1992 the part is larger than the total."""
    package = packages['harvest']
    rows = {(row['fishery'], row['population'], row['year']): row['value'] for row in package.table('harvest')}
    assert len(package.table('harvest')) == len(rows) == 9
    assert {key: rows[key] for key in rows if key[0] != 'all'} == {
        ('commercial', 'North Reach', '1994'): '1184', ('sport', 'North Reach', '1994'): '121'}
    assert ('all', 'South Reach', '1992') not in rows
    assert package.counts('catch-book/total') == {'missing': 1, 'larger': 1, 'used': 7}
    assert package.counts('catch-book/commercial') == {'larger': 1, 'inside': 7, 'used': 1}
    assert package.counts('catch-book/sport') == {'missing': 2, 'inside': 6, 'used': 1}


def test_copies_are_named_with_the_years_that_agree(females):
    marks = {row['population']: row['same_numbers_as'] for row in females.table('effective_females')}
    assert marks == {'Ambrel': f'{COPY} | Ambrel Lake (12 of 12 years)', 'Ambrel Lake': f'{OFFICE} | Ambrel (12 of 12 '
                     'years)', 'Brantow': f'{COPY} | Brantow Lake (10 of 11 years)',
                     'Brantow Lake': f'{OFFICE} | Brantow (10 of 11 years)'}


def test_planted_wrong_label_is_found(packages):
    """Coast Digest calls the effective females of Corvane `spawners`. All three sides are left out, in each table."""
    package = packages['effective-females']
    assert package.counts(OFFICE) == {'missing': 1, 'contradicted': 12, 'used': 23}
    assert package.counts(COPY) == {'contradicted': 12, 'used': 24}
    for name, population in ((OFFICE, 'Corvane'), (COPY, 'Corvane Lake')):
        rows = package.left_out(name, 'coast-digest/spawners', 'Corvane', 'sex', 'adjustment')
        assert {row['population'] for row in rows} == {population} and total(rows) == 12
    spawners = packages['recruits-per-spawner']
    assert spawners.counts('coast-digest/spawners') == {'contradicted': 12, 'used': 24}
    assert spawners.counts('river-office/total-spawners') == {'used': 39}


def test_joined_table(packages):
    """35 pairs: 39 spawner rows without the three rows of 2002 and without Ambrel 2001, whose recruits are blank."""
    package = packages['recruits-per-spawner']
    left = {row['row_id']: row for row in package.table('spawners')}
    right = {row['row_id']: row for row in package.table('recruits')}
    units = package.table('units')
    assert len(units) == len({unit['unit_id'] for unit in units}) == 35
    assert Counter(unit['population'] for unit in units) == {'Ambrel': 11, 'Brantow': 12, 'Corvane': 12}
    for unit in units:
        cells = list(unit.values())
        one, = {cell for cell in cells if cell in left}
        two, = {cell for cell in cells if cell in right}
        for key in ('authority', 'population', 'species', 'year'):
            assert unit[key] == left[one][key] == right[two][key]
        assert left[one]['value'] in cells and right[two]['value'] in cells
        assert cells.count('river-office') == 2
    without = Counter()
    for row in package.provenance('left_out.csv'):
        without[row['need'], row['record']] += int(row['rows'])
    assert without['spawners', 'river-office/total-spawners'] == 4
    assert without['spawners', 'coast-digest/spawners'] == 12 + 24
    assert without['spawners', 'field-survey/counts'] == 6 + 5
    assert without['recruits', 'river-office/recruits'] == 1


# --- Salmon Data Package ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize('name', QUESTIONS)
def test_package_is_a_valid_salmon_data_package(packages, name):
    package = packages[name]
    metasalmonpy.sdp_schema.set_sdp_schema_source('vendored')
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        metasalmonpy.validate_salmon_datapackage(package.folder, require_iris=False)
        metasalmonpy.validate_sdp_reproducibility_manifest(package.folder)
    columns = metasalmonpy.sdp_schema.sdp_schema_field_names('column_dictionary')
    assert len(columns) == 16 and set(package.metadata('column_dictionary')[0]) == set(columns)
    for table in package.metadata('tables'):
        described = [row['column_name'] for row in package.metadata('column_dictionary')
                     if row['table_id'] == table['table_id']]
        assert described == list(package.table(table['table_id'])[0])
        assert table['primary_key'] == ('unit_id' if table['table_id'] == 'units' else 'row_id')
        assert table['observation_unit'].strip() and table['observation_unit_iri'] == ''


@pytest.mark.parametrize('name', QUESTIONS)
def test_categorical_columns_have_one_code_for_each_value(packages, name):
    package = packages[name]
    coded = {(row['table_id'], row['column_name']) for row in package.metadata('codes')}
    categorical = {(row['table_id'], row['column_name']) for row in package.metadata('column_dictionary')
                   if row['column_role'] == 'categorical'}
    assert coded == categorical and categorical
    for table, column in categorical:
        codes = [row['code_value'] for row in package.metadata('codes')
                 if (row['table_id'], row['column_name']) == (table, column)]
        assert sorted(codes) == sorted({row[column] for row in package.table(table)}), (table, column)


def test_codes_have_the_shared_term_or_none(packages):
    scale = packages['stream-spawners'].codes('stream_spawners', 'scale')
    assert scale['absolute']['term_iri'] == 'https://w3id.org/gcdfo/salmon#AbsoluteAbundanceDataType'
    assert scale['relative']['term_iri'] == 'https://w3id.org/gcdfo/salmon#RelativeIndexDataType'
    females = packages['effective-females'].codes('effective_females', 'scale')
    assert females['not_stated']['term_iri'] == '' and females['not_stated']['code_label']
    assert all(row['code_label'].strip() for row in packages['stream-spawners'].metadata('codes'))


def test_labels_of_maturity_name_jills_and_released_fish_are_not_called_hatchery_fish(tmp_path):
    """Some sources count early females (jills) with the jacks. Fish that were released can be of natural origin."""
    rows = [['P', 1990 + step, code, 41 + step] for step, code in enumerate('ajt')]
    ages = record(maturity='=age', codes={'maturity': {'a': 'adults', 'j': 'jacks', 't': 'all'}})
    sources = {'alpha': source(rows, ages, columns=('pop', 'year', 'age', 'n')),
               'beta': source([['P', 1990, 51]], record(base=RELEASES))}
    ask = question('all', [need(), need('young', base=RELEASES)], ['alpha/count', 'beta/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    assert {code: row['code_label'] for code, row in package.codes('fish', 'maturity').items()} == {
        'adults': 'adults without jacks and jills', 'jacks': 'jacks and jills only',
        'all': 'adults, jacks and jills together'}
    assert 'number of fish that were released, in fish' in package.column('young', 'value')['column_description']


def test_dataset_table_states_what_the_package_is(packages):
    females, = packages['effective-females'].metadata('dataset')
    assert (females['temporal_start'], females['temporal_end']) == ('1990', '2001')  # 2002 is closed
    assert (females['creator'], females['contact_name'], females['contact_email']) == (
        'Invented Fish Office', 'Test Reader', 'reader@example.org')
    assert 'The first line of README.md says if a person has read this package.' in females['description']
    assert females['license'] == '' and 'sources.csv' in females['provenance_note']  # one source states no licence
    assert not females.get('created') and not females.get('modified')
    harvest, = packages['harvest'].metadata('dataset')
    assert harvest['license'] == 'CC-BY-4.0' and 'sources.csv' not in harvest['provenance_note']
    spawners, = packages['recruits-per-spawner'].metadata('dataset')
    assert (spawners['temporal_start'], spawners['temporal_end']) == ('1990', '2002')  # the open column has 2002


def test_licence_of_a_source_that_nobody_confirmed_is_no_licence_of_the_package(tmp_path):
    """The metadata said CC-BY-4.0, and only sources.csv said that the redistribution is not confirmed."""
    workspace = copy_fixture(tmp_path)
    start, name, rest = workspace.read('sources.toml').partition('[catch-book]')
    assert 'redistribution = "confirmed"' in rest
    workspace.write('sources.toml', start + name + rest.replace('"confirmed"', '"unconfirmed"', 1))
    package = assert_passes(workspace.build('harvest')).package
    dataset, = package.metadata('dataset')
    assert dataset['license'] == '' and 'sources.csv' in dataset['provenance_note']
    assert 'licenses' not in json.loads((package.folder / 'datapackage.json').read_text(encoding='utf-8'))
    source_row, = package.provenance('sources.csv')
    assert (source_row['licence'], source_row['redistribution']) == ('CC-BY-4.0', 'unconfirmed')


@pytest.mark.parametrize('case', ['another licence', 'not confirmed', 'the same'])
@pytest.mark.parametrize('kind', ['expected refusal', 'no row', 'contradiction'])
def test_licence_of_the_package_holds_for_each_source_that_it_quotes(tmp_path, kind, case):
    """records.json had the words of a source with all rights reserved, and the package said CC-BY-4.0."""
    free = {'license': 'CC-BY-4.0', 'redistribution': 'confirmed'}
    other = {'another licence': free | {'license': 'All rights reserved'}, 'the same': free,
             'not confirmed': free | {'redistribution': 'unconfirmed'}}[case]
    same = numbers(1000)
    rows, meaning = {'expected refusal': (series('Hart', numbers(5000)), record(level='area')),
                     'no row': ([['Hart', 1990, '']], record()),
                     'contradiction': (series('Bear Lake', same), record(sex='female'))}[kind]
    sources = {'a': source([*series('Bear', same), *series('Elk', numbers(3000))], **free),
               'b': source(rows, meaning, **other)}
    refuse = [{'record': 'b/count', 'facets': ['level']}] if kind == 'expected refusal' else None
    ask = question('all', [need()], ['a/count'], refuse)
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    dataset, = package.metadata('dataset')
    assert dataset['license'] == ('CC-BY-4.0' if case == 'the same' else '')
    assert [(row['source'], row['gives_rows']) for row in package.provenance('sources.csv')] == [('a', 'yes'),
                                                                                                ('b', 'no')]


# --- Provenance -------------------------------------------------------------------------------------------------------

def test_question_is_copied(packages, fixture_workspace):
    for name, package in packages.items():
        copied = package.provenance_path('question.toml').read_text(encoding='utf-8')
        assert tomllib.loads(copied) == tomllib.loads(fixture_workspace.read(f'questions/{name}.toml'))


def test_sources_csv_lets_a_reader_find_the_source(females):
    rows = [list(row.values()) for row in females.provenance('sources.csv')]
    entries = tomllib.loads((FIXTURE / 'sources.toml').read_text(encoding='utf-8'))
    # The tables of each record in records.json: some give rows, one prints the same numbers with another meaning, and
    # the question expects the others to be refused.
    records = females.provenance_json('records.json')
    assert {row['source']: row['gives_rows'] for row in females.provenance('sources.csv')} == {
        'coast-digest': 'no', 'field-survey': 'no', 'lake-archive': 'yes', 'river-office': 'yes',
        'stream-walks': 'no'}
    assert {one['id'].split('/')[0] for one in records} == {row[0] for row in rows}
    for name, file, document in (('river-office', 'annual.csv', 'dictionary.txt'),
                                 ('lake-archive', 'broods.csv', 'readme.txt')):
        entry = entries[name]
        cells, = [cells for cells in rows if entry['title'] in cells]
        table, = entry['tables'].values()
        folder = FIXTURE / f'sources/{name}'
        assert {entry['publisher'], entry['citation'], entry['landing_page'], entry['license'], file,
                entry['redistribution'], table['publisher_file'], sha256((folder / file).read_bytes())} <= set(cells)
        assert any(sha256((folder / document).read_bytes()) in cell for cell in cells)
        assert not any('sources/' in cell for cell in cells), 'a local path'


def test_long_citations_are_complete_and_a_missing_landing_page_is_said(tmp_path):
    citations = {name: f'{name} ' + 'and many authors, ' * 90 + 'the end.' for name in ('one', 'two', 'three')}
    sources = {name: source([['P', 1990, 101 + place]], citation=text, landing_page='not stated',
                            redistribution='confirmed') for place, (name, text) in enumerate(citations.items())}
    ask = question('all', [need()], [f'{name}/count' for name in sources])
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package
    rows = [list(row.values()) for row in package.provenance('sources.csv')]
    assert len(rows) == 3
    for text in citations.values():
        cells, = [cells for cells in rows if text in cells]
        assert 'not stated' in cells


def test_decisions_csv_has_each_need_and_record_of_the_same_property(packages):
    package = packages['effective-females']
    rows = package.provenance('decisions.csv')
    refused = {row['record'] for row in rows if 'refused' in row['verdict'].lower()}
    assert len(rows) == 7
    assert refused == {'river-office/total-spawners', 'coast-digest/spawners', 'field-survey/counts',
                       'stream-walks/adults', 'stream-walks/effective-females'}
    assert 'level: needs stock, source says stream' in package.decision('stream-walks/effective-females')['reason']
    reason = package.decision('river-office/total-spawners')['reason']
    assert 'sex: needs female, source says both' in reason and 'adjustment: needs effective, source says none' in reason
    needs = Counter(row['need'] for row in packages['recruits-per-spawner'].provenance('decisions.csv'))
    assert needs == {'spawners': 7, 'recruits': 1}


def test_field_survey_counts(packages):
    """A left-out row, two blanks, no year, two other species. A zero is a number, and so is `1,045`."""
    package = packages['recruits-per-spawner']
    assert package.counts('field-survey/counts') == {'left_out': 1, 'missing': 2, 'no_year': 1, 'species': 2, 'used': 5}
    rows = {(row['population'], row['year']): (row['printed_value'], row['value'], row['sex'], row['source_flag'])
            for row in package.rows_of('spawners', 'field-survey/counts')}
    assert rows == {('Ambrel', '1990'): ('812', '812', 'not_stated', ''),
                    ('Ambrel', '1991'): ('1,045', '1045', 'not_stated', ''),
                    ('Brantow', '1991'): ('701', '701', 'not_stated', 'weir open'),
                    ('Etterly', '1990'): ('0', '0', 'not_stated', ''),
                    ('Etterly', '1992'): ('58', '58', 'not_stated', 'weir open')}


def test_left_out_csv_tells_what_a_refused_record_has(females):
    rows = females.left_out('stream-walks/effective-females')
    assert len(rows) == 1 and 'level' in rows[0]['reason']
    # All open rows, as in decisions.csv: also the five without a number.
    assert rows[0]['rows'] == '11' == females.decision('stream-walks/effective-females')['refused']
    assert rows[0]['years'] == '1995-1998'
    row, = females.left_out('river-office/total-spawners')  # one line, or its rows would seem to be out two times
    assert row['rows'] == '39'
    assert [facet for facet in ('sex', 'adjustment', 'origin', 'level') if f'{facet}: ' in row['reason']] == [
        'sex', 'adjustment']


def test_closed_rows_are_one_line_for_each_hold(females):
    for why, number in (('The owners of this stock keep its numbers closed.', '12'),
                        ('A study tests its forecast on these years.', '3')):
        rows = [row for row in females.provenance('left_out.csv') if why in row['reason']]
        assert [(row['rows'], row['population'], row['years']) for row in rows] == [(number, '', '')]
        # Three of the closed rows give the number of an open column, so the line says which columns stay open.
        opened = 'none' if number == '12' else 'Stock, Region, Year, Total, Comment'
        assert f'(columns that stay open: {opened}): {why}' in rows[0]['reason']
        assert f'- {number} rows: {rows[0]["reason"]}' in females.readme.splitlines()
    assert '## Rows with closed cells' in females.readme


def test_populations_csv(packages):
    package = packages['effective-females']
    office = package.population(OFFICE, 'Ambrel')
    assert office[:7] == ['effective_females', OFFICE, 'Ambrel', 'sockeye', '1990', '2001', '12']
    assert package.population(OFFICE, 'Brantow')[4:7] == ['1990', '2001', '11']
    assert f'{COPY} | Ambrel Lake (12 of 12 years)' in office
    changes = office[-1]
    assert 'changes:' not in changes
    assert {'origin', 'made_by'} <= facets_after('not known:', changes)
    assert 'scale' in facets_after('no change found in:', changes)


def facets_after(words, text):
    """The facets that one part of the last column of populations.csv names."""
    part = text.split(words)[1] if words in text else ''
    for other in ('no change found in:', 'changes:', 'not known:'):
        part = part.split(other)[0]
    return set(re.findall(r'[a-z_]+', part))


def test_changes_between_years(packages, tmp_path):
    """Sex varies inside each year in the same way, so it does not change between years. The method does."""
    package = packages['stream-spawners']
    assert facets_after('changes:', package.population('stream-walks/adults', 'Upper Ambrel Brook')[-1]) == {
        'scale', 'made_by'}
    assert package.population('stream-walks/adults', 'Tarn Burn')[-1] == 'one year only'
    rows = [['P', year, sex, method, number] for year, sex, method, number in (
        (1990, 'F', 'c', 41), (1990, 'M', 'c', 42), (1991, 'F', 'm', 43), (1991, 'M', 'm', 44))]
    codes = {'sex': {'F': 'female', 'M': 'male'}, 'made_by': {'c': 'counted', 'm': 'modelled'}}
    made = source(rows, record(sex='=sex', made_by='=how', codes=codes, row='one sex', origin='?'),
                  columns=('pop', 'year', 'sex', 'how', 'n'))
    small = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    text = assert_passes(small.build('all')).package.population('alpha/count', 'P')[-1]
    assert facets_after('changes:', text) == {'made_by'}
    assert facets_after('not known:', text) == {'origin'}


def test_words_outside_the_closed_list_are_not_called_steady(tmp_path):
    """The program cannot compare words that the closed list does not have, so it cannot say that nothing changed."""
    made = source(series('P', [41, 42, 43]), record(made_by='!the method changes between years'))
    small = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    text = assert_passes(small.build('all')).package.population('alpha/count', 'P')[-1]
    assert 'made_by' in facets_after('not known:', text)
    assert 'made_by' not in facets_after('no change found in:', text) and 'changes:' not in text


def test_population_with_a_copy_does_not_also_say_that_no_copy_was_found(tmp_path):
    """One part of the population has a copy in another source and the other part has none."""
    values = numbers(20001)
    rows = [['P', year, part, round(value * by)] for part, by in (('a', 1), ('b', 1.3))
            for _, year, value in series('P', values)]
    sources = {'alpha': source(rows, record(keys={'part': 'part'}), columns=('pop', 'year', 'part', 'n')),
               'beta': source(series('P', values))}
    small = make_workspace(tmp_path, sources, [question('all', [need()], ['alpha/count'])])
    package = assert_passes(small.build('all')).package
    assert package.population('alpha/count', 'P')[7] == 'beta/count | P (12 of 12 years)'
    assert {row['same_numbers_as'] for row in package.rows_of('fish', 'alpha/count')} == {
        'beta/count | P (12 of 12 years)', 'no copy found'}


def test_populations_csv_names_the_parts_that_nobody_compared(tmp_path):
    """`no copy found` stood for a population of which only one of three age classes could be tested."""
    values = {'4': numbers(20001), '3': [3 + step for step in range(12)], '5': [3001, 4001] * 6, '': [7] * 12}
    rows = [['P', year, age, value] for age, one in values.items() for _, year, value in series('P', one)]
    rows += [['Q', year, '3', value] for _, year, value in series('Q', values['3'])]
    made = source(rows, record(keys={'part': 'age'}), columns=('pop', 'year', 'age', 'n'))
    small = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    package = assert_passes(small.build('all')).package
    assert package.population('alpha/count', 'P')[7] == 'no copy found; not testable: 3, 5, rows without a part'
    assert package.population('alpha/count', 'Q')[7] == 'not testable'


def test_species_that_the_source_does_not_state_has_the_same_words_in_every_file(tmp_path):
    """`units.csv` said that both sides state all, and had a bare `?`. The tables of the needs said `not_stated`."""
    silent = {'species': '?'}
    records = [record(keys=silent), record('young', base=RECRUITS, column='m', keys=silent, sex='?')]
    made = source([['P', 1990, 41, 81], ['P', 1991, 42, '']], *records, columns=('pop', 'year', 'n', 'm'))
    join = {'left': 'spawners', 'right': 'recruits', 'assumption': 'Parents and children.'}
    ask = question('pair', [need('spawners'), need('recruits', base=RECRUITS)], ['alpha/count'], join=join)
    package = assert_passes(make_workspace(tmp_path, {'alpha': made}, [ask]).build('pair')).package
    unit, = package.table('units')
    assert (unit['species'], unit['spawners_not_stated'], unit['recruits_not_stated']) == (
        'not_stated', 'species', 'sex; species')
    assert {row['species'] for row in package.table('spawners')} == {'not_stated'}
    assert {row['species'] for row in package.provenance('populations.csv')} == {'not_stated'}
    assert {row['species'] for row in package.provenance('left_out.csv') if row['population']} == {'not_stated'}


def test_printed_species_that_has_no_code_is_not_called_not_stated(tmp_path):
    """The source prints cutthroat and kokanee. The rows are out for other reasons, so they need no code.

    The word is not `stated_outside_the_list`: the program does not know if the list has what a code means."""
    rows = [['P', 1990, 'sockeye', 41], ['P', 1991, 'cutthroat', 42], ['Q', 1990, 'kokanee', ''], ['Q', 1991, '', '']]
    made = source(rows, record(keys={'species': 'kind'}, leave_out={'where': "kind = 'cutthroat'", 'why': 'Trout.'}),
                  columns=('pop', 'year', 'kind', 'n'))
    small = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    package = assert_passes(small.build('all')).package
    assert {(row['population'], row['species'], row['rows']) for row in package.provenance('left_out.csv')
            if row['population']} == {('P', 'no_code_in_the_record', '1'), ('Q', 'no_code_in_the_record', '1'),
                                      ('Q', 'not_stated', '1')}


def test_joined_table_says_that_a_number_is_only_a_part(tmp_path):
    """All spawners of one river stood beside the recruits of one age class, and no cell of the row said it."""
    rows = [['A', 1990, 41, 81, ''], ['B', 1990, 42, '', 82]]
    records = [record(), record('young', base=RECRUITS, column='m'),
               record('four', base=RECRUITS, column='o', keys={'part': '=age 4'})]
    made = source(rows, *records, columns=('pop', 'year', 'n', 'm', 'o'))
    join = {'left': 'spawners', 'right': 'recruits', 'assumption': 'Parents and children.'}
    ask = question('pair', [need('spawners'), need('recruits', base=RECRUITS)], ['alpha/young'], join=join)
    package = assert_passes(make_workspace(tmp_path, {'alpha': made}, [ask]).build('pair')).package
    units = package.table('units')
    assert {row['population']: row.get('recruits_part') for row in units} == {'A': '', 'B': 'age 4'}
    assert 'spawners_part' not in units[0], 'no spawner number is a part'
    assert package.column('units', 'recruits_part')['column_role'] == 'attribute'


def test_copy_is_named_one_time_also_if_its_name_has_a_semicolon(tmp_path):
    """Two parts of a population have a copy in the same series."""
    values = numbers(20001)
    rows = [['P', year, part, value] for part in 'ab' for _, year, value in series('P', values)]
    sources = {'alpha': source(rows, record(keys={'part': 'part'}), columns=('pop', 'year', 'part', 'n')),
               'beta': source(series('North; South', values))}
    small = make_workspace(tmp_path, sources, [question('all', [need()], ['alpha/count'])])
    copies = assert_passes(small.build('all')).package.population('alpha/count', 'P')[7]
    assert copies == '; '.join(['alpha/count | P / a (12 of 12 years)', 'alpha/count | P / b (12 of 12 years)',
                                'beta/count | North; South (12 of 12 years)'])


def test_dictionary_says_where_a_name_comes_from_and_what_no_copy_means(females):
    """A population can be a fixed text or an expression of the record, and the number test does not always run."""
    for column in ('population', 'region'):
        assert females.column('effective_females', column)['column_description'] == (
            f'The {column}, as the record names it, with double spaces made single: see keys in records.json.')
    assert 'see "not testable" in populations.csv' in females.column('effective_females', 'same_numbers_as')[
        'column_description']


def test_records_json_has_the_complete_records(females):
    """Used and expected-to-be-refused records, and the one that contradicts two of them, with everything that the top
    of their file gives them."""
    content = females.provenance_json('records.json')
    text = json.dumps(content, ensure_ascii=False)
    entries = content if isinstance(content, list) else content.get('records', content)
    assert len(entries) == 6
    values = leaves(content)
    for words in ('River-Office-stock', 'Lake-Archive-group', 'EFS', 'effective female spawners, in fish, summed over '
                  'the season', 'The column name says escapement, but the numbers are effective females.', 'proposed'):
        assert words in values, words
    assert 'coast-digest/spawners' in text and 'stream-walks/adults' not in text


def test_both_sides_of_a_contradiction_are_in_records_json_and_in_sources_csv(tmp_path):
    """A person must decide which side is right, and could read neither: no row of them was used."""
    same = numbers(1000)
    sources = {'north': source(series('Bear', same)), 'south': source(series('Bear Lake', same), record(sex='female')),
               'west': source(series('Elk', numbers(3000))), 'east': source(series('Hart', [51]), record(level='area'))}
    ask = question('all', [need(sex=['both', 'female'])], ['west/count'])
    other = question('other', [need(level='area')], ['east/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask, other]).build('all')).package
    assert [one['id'] for one in package.provenance_json('records.json')] == ['north/count', 'south/count',
                                                                             'west/count']
    assert [row['source'] for row in package.provenance('sources.csv')] == ['north', 'south', 'west']


@pytest.mark.parametrize('case', ['refused', 'another property'])
def test_side_of_a_contradiction_that_the_question_does_not_read_is_in_the_provenance(tmp_path, case):
    """The sheet said `Decide which meaning is right`, and the quotes of the other side were in no file."""
    same, refused = numbers(1000), case == 'refused'
    other = record(sex='female') if refused else record(base=RECRUITS)
    sources = {'north': source(series('Bear', same)), 'south': source(series('Bear Lake', same), other),
               'west': source(series('Elk', numbers(3000)))}
    ask = question('all', [need(sex=['both'])], ['west/count'])
    more = question('other', [need(sex='female') if refused else need(base=RECRUITS)], ['south/count'])
    package = assert_passes(make_workspace(tmp_path, sources, [ask, more]).build('all')).package
    assert package.counts('north/count') == {'contradicted': 12}
    records = {one['id']: one for one in package.provenance_json('records.json')}
    assert sorted(records) == ['north/count', 'south/count', 'west/count']
    assert records['south/count']['review'] == 'proposed' and len(records['south/count']['sha256']) == 64
    assert [row['source'] for row in package.provenance('sources.csv')] == ['north', 'south', 'west']


@pytest.mark.parametrize('years, group', [(12, 'used'), (24, 'contradicted')])
def test_holds_of_the_table_of_a_copy_are_in_the_package(tmp_path, years, group):
    """An open table printed the numbers that a hold closes in another table. The package named the copy, and said that
    no hold closes a row, so nobody would look."""
    same = numbers(1000, years)
    hold = {'where': f'"year" >= \'{1986 + years}\'', 'rows': 4, 'open_columns': [],
            'why': 'A study tests its forecast.'}
    sources = {'a': source(series('Bear', same)), 'c': source([['Elk', 1990, 77]]),
               'b': source(series('Bear Lake', same), record(base=RECRUITS), holds=[hold])}
    asks = [question('all', [need()], ['c/count']), question('other', [need(base=RECRUITS)], ['b/count'])]
    package = assert_passes(make_workspace(tmp_path, sources, asks).build('all')).package
    assert package.counts('a/count') == {group: years}
    line = 'closed by hold b/t#1 (columns that stay open: none): A study tests its forecast.'
    assert f'- 4 rows: {line}' in package.readme.splitlines() and 'No hold closes' not in package.readme
    assert [row['rows'] for row in package.provenance('left_out.csv') if row['reason'] == line] == ['4']


@pytest.mark.parametrize('closed', ['part', 'whole'])
def test_holds_of_a_table_that_only_a_rule_names_are_in_the_package(tmp_path, closed):
    """The sheet printed the rule `The catch is a part of the run`, and said that no hold closes a row."""
    run = {'stage': 'run', 'year_basis': 'return'}
    hold = {'where': '"year" = \'1995\'', 'rows': 1, 'open_columns': [], 'why': 'Closed for a test.'}
    held = {closed: [hold]}
    sources = {'river': source(series('Bear', numbers(1000)), record(**run), holds=held.get('whole', [])),
               'fishery': source(series('Bear', numbers(300)), record(base=CATCH), holds=held.get('part', []))}
    asks = [question('runs', [need(**run)], ['river/count']), question('catches', [need(base=CATCH)],
                                                                       ['fishery/count'])]
    rule = {'part': ['fishery/count'], 'whole': 'river/count', 'on': ['population', 'year'],
            'why': 'The catch is a part of the run.'}
    workspace = make_workspace(tmp_path, sources, asks, [rule])
    package = assert_passes(workspace.build('catches' if closed == 'whole' else 'runs')).package
    table = {'part': 'fishery', 'whole': 'river'}[closed]
    assert f'- 1 rows: closed by hold {table}/t#1 (columns that stay open: none): Closed for a test.' in (
        package.readme.splitlines())


@pytest.mark.parametrize('case', ['the row is out', 'a weak copy of a contradicted row'])
def test_hold_of_a_table_that_the_package_does_not_name_is_not_in_the_sheet(tmp_path, case):
    """The number test found a copy, but no file named it: the row was out for another cause."""
    same = numbers(1000)
    hold = {'where': '"year" >= \'2000\'', 'rows': 2, 'open_columns': [], 'why': 'Closed for a test.'}
    weak = [*same[:6], *numbers(9999, 6)]  # five or more equal years are a copy, and ten a contradiction
    out = case == 'the row is out'
    copy = source(series('Bear W', same if out else weak), record(base=RECRUITS), holds=[hold])
    rows = [['Bear', year, value, 'F'] for _, year, value in series('Bear', same)] + [['Elk', 1990, 77, 'T']]
    first = source(rows, record(sex='=sexes', codes={'sex': {'F': 'female', 'T': 'both'}}),
                   columns=('pop', 'year', 'n', 'sexes'))
    sources = {'a': first, 'w': copy} | ({} if out else {'b': source(series('Bear L', same), record(base=RECRUITS))})
    asks = [question('all', [need(sex='both' if out else 'any')], ['a/count']),
            question('other', [need(base=RECRUITS)], ['w/count'])]
    package = assert_passes(make_workspace(tmp_path, sources, asks).build('all')).package
    assert package.counts('a/count') == ({'facet': 12, 'used': 1} if out else {'contradicted': 12, 'used': 1})
    assert not [name for name, content in package.files().items() if b'w/count' in content]
    assert '- No hold closes a row of a table that this package names.' in package.readme.splitlines()


def test_sheet_says_that_no_hold_closes_a_row_only_of_the_tables_that_it_names(tmp_path):
    hold = {'where': '"pop" = \'Bear\'', 'rows': 1, 'open_columns': [], 'why': 'Closed for a test.'}
    sources = {'a': source([['Elk', 1990, 77]]),
               'b': source([['Bear', 1990, 78], ['Elk', 1990, 79]], record(base=RECRUITS), holds=[hold])}
    asks = [question('all', [need()], ['a/count']), question('other', [need(base=RECRUITS)], ['b/count'])]
    package = assert_passes(make_workspace(tmp_path, sources, asks).build('all')).package
    assert '- No hold closes a row of a table that this package names.' in package.readme.splitlines()


@pytest.mark.parametrize('blank', [4, 12])
def test_population_that_is_not_stated_is_counted(tmp_path, blank):
    """The sheet said `Not stated by the source: nothing` for a table whose rows have no population."""
    rows = [['' if step < blank else 'Bear', year, value]
            for step, (_, year, value) in enumerate(series('Bear', numbers(1000)))]
    package = assert_passes(make_workspace(tmp_path, {'a': source(rows)}, [question('all', [need()], ['a/count'])])
                            .build('all')).package
    assert f'Not stated by the source: population: {blank} rows.' in package.readme.splitlines()
    assert Counter((row['population'], row['not_stated']) for row in package.table('fish')) == Counter(
        ('', 'population') if step < blank else ('Bear', 'none') for step in range(12))


@pytest.mark.parametrize('silent', ['nothing', 'population', 'species'])
def test_number_of_populations_says_what_is_not_known(tmp_path, silent):
    """The set of names changed only because the source does not state one of them."""
    rows = [['Bear', 1990, 'pink', 101], ['' if silent == 'population' else 'Bear', 1991,
                                          '' if silent == 'species' else 'pink', 102], ['Elk', 1990, 'pink', 103]]
    made = source(rows, record(keys={'species': 'fish'}), columns=('pop', 'year', 'fish', 'n'))
    package = assert_passes(make_workspace(tmp_path, {'a': made}, [question('all', [need()], ['a/count'])])
                            .build('all')).package
    lines = package.readme.splitlines()
    more = 'In each number of populations, a species that the source does not state counts as one more species.'
    assert (more in lines) == (silent == 'species')
    line, = [line for line in lines if line.startswith('The set of populations changes over time')]
    assert line.startswith('The set of populations changes over time. ') == (silent == 'nothing')
    assert (', or is not known in some years. ' in line) == (silent != 'nothing')


@pytest.mark.parametrize('silent, years', [('nothing', 2), ('population', 2), ('species', 2), ('population', 1)])
def test_set_of_populations_that_nobody_knows_is_in_the_sheet(tmp_path, silent, years):
    """Each year had the same known name and one row without a name, which can be another population each year."""
    pop, fish = '' if silent == 'population' else 'Elk', '' if silent == 'species' else 'pink'
    rows = [row for step in range(years) for row in (['Bear', 1990 + step, 'pink', 101 + step],
                                                     [pop, 1990 + step, fish, 205 + step])]
    made = source(rows, record(keys={'species': 'fish'}), columns=('pop', 'year', 'fish', 'n'))
    package = assert_passes(make_workspace(tmp_path, {'a': made}, [question('all', [need()], ['a/count'])])
                            .build('all')).package
    said = ('The set of populations is not known in some years. Do not add or average over populations by year without '
            'a fixed set.')
    found = [line for line in package.readme.splitlines() if line.startswith('The set of populations')]
    assert found == ([said] if silent != 'nothing' and years > 1 else [])


def test_two_records_of_one_cell_name_each_other(tmp_path):
    """One record gave the brood year and the other the return year of one number. Both rows said `no copy found`."""
    rows = [['Bear', 1990 + step, 1994 + step, value] for step, value in enumerate(numbers(500))]
    records = [record('by-brood', RECRUITS, keys={'year': 'brood'}),
               record('by-return', RECRUITS, keys={'year': 'back'}, year_basis='return')]
    made = {'river': source([*rows, ['Elk', 1990, '', 71]], *records, columns=('pop', 'brood', 'back', 'n'))}
    ask = question('young', [need(base=RECRUITS)], ['river/by-brood', 'river/by-return'])
    package = assert_passes(make_workspace(tmp_path, made, [ask]).build('young')).package
    names = {'river/by-brood': 'river/by-return', 'river/by-return': 'river/by-brood'}
    assert {(row['record'], row['population'], row['same_numbers_as']) for row in package.table('fish')} == {
        ('river/by-brood', 'Elk', 'no copy found')} | {
        (one, 'Bear', f'{other} (the same cells)') for one, other in names.items()}
    assert package.population('river/by-brood', 'Bear')[7] == 'river/by-return (the same cells)'
    assert '24 rows are in a series that another series repeats' in package.readme
    assert 'two records that differ only in the year' in package.column('fish', 'same_numbers_as')['column_description']


def test_series_that_nobody_can_test_says_so_beside_the_record_of_the_same_cells(tmp_path):
    """With one record the cell was `not testable`. A second record on the column took these words away."""
    rows = [['Bear', 1990 + step, 1994 + step, value] for step, value in enumerate(numbers(500, 3))]
    records = [record('by-brood', RECRUITS, keys={'year': 'brood'}),
               record('by-return', RECRUITS, keys={'year': 'back'}, year_basis='return')]
    made = {'river': source(rows, *records, columns=('pop', 'brood', 'back', 'n'))}
    ask = question('young', [need(base=RECRUITS)], ['river/by-brood', 'river/by-return'])
    package = assert_passes(make_workspace(tmp_path, made, [ask]).build('young')).package
    assert package.population('river/by-brood', 'Bear')[7] == 'river/by-return (the same cells); not testable'


def test_number_that_is_contradicted_under_one_year_says_so_under_the_other_year(tmp_path):
    """The number test took twelve numbers out by brood year. By return year they stayed, with `no copy found`."""
    rows = [['Bear', 1990 + step, 1994 + step, value] for step, value in enumerate(numbers(500))]
    records = [record('by-brood', RECRUITS, keys={'year': 'brood'}, sex='female'),
               record('by-return', RECRUITS, keys={'year': 'back'}, year_basis='return', sex='female')]
    made = {'river': source(rows, *records, columns=('pop', 'brood', 'back', 'n')),
            'digest': source(series('Bear Lake', numbers(500)), record(base=RECRUITS))}
    ask = question('young', [need(base=RECRUITS)], ['river/by-return'])
    package = assert_passes(make_workspace(tmp_path, made, [ask]).build('young')).package
    assert package.counts('river/by-brood') == package.counts('digest/count') == {'contradicted': 12}
    words = 'river/by-brood (the same cells, left out as contradicted)'
    assert {row['same_numbers_as'] for row in package.table('fish')} == {words}
    assert package.population('river/by-return', 'Bear')[7] == words
    assert '12 rows are in a series that another series repeats' in package.readme


@pytest.mark.parametrize('years', [6, 4])
def test_sources_csv_says_who_a_named_copy_is(tmp_path, years):
    """The package printed a population name of a source with all rights reserved, and said CC-BY-4.0."""
    free = {'license': 'CC-BY-4.0', 'redistribution': 'confirmed'}
    same = numbers(1000)
    sources = {'a': source(series('Bear', same), **free),
               'b': source(series('Bear Lake', [*same[:years], *numbers(9999, 12 - years)]), record(base=RECRUITS),
                           license='All rights reserved')}
    asks = [question('all', [need()], ['a/count']), question('other', [need(base=RECRUITS)], ['b/count'])]
    package = assert_passes(make_workspace(tmp_path, sources, asks).build('all')).package
    named = any(b'b/count' in content for content in package.files().values())
    assert named == (years == 6)
    assert [row['source'] for row in package.provenance('sources.csv')] == ['a', 'b'][:1 + named]
    assert package.metadata('dataset')[0]['license'] == ('' if named else 'CC-BY-4.0')
    assert [one['id'] for one in package.provenance_json('records.json')] == ['a/count']


def test_record_with_rows_in_another_table_has_no_row_in_this_table(tmp_path):
    """The sheet said `no row in the package` for a record whose rows were in the second table."""
    rows = [['Bear', 1990, 101, 'F'], ['Bear', 1991, 102, 'F']]
    made = {'a': source(rows, record(sex='=s', codes={'sex': {'F': 'female'}}), columns=('pop', 'year', 'n', 's')),
            'b': source([['Elk', 1990, 77]])}
    asks = question('all', [need('all_fish', sex='both'), need('females', sex='female')], ['a/count', 'b/count'])
    package = assert_passes(make_workspace(tmp_path, made, [asks]).build('all')).package
    assert package.counts('a/count', need='females') == {'used': 2}
    lines = package.readme.splitlines()
    head = 'Sources with no row in this table:'
    assert head in lines and lines[lines.index(head) + 1].startswith('- a/count: ')


def test_build_json_names_every_input(females, fixture_workspace):
    content = females.provenance_json('build.json')
    values = set(leaves(content))
    vocabularies = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    files = [fixture_workspace.path(name) for name in ('questions/effective-females.toml', 'holds.toml',
                                                       'relations.toml')]
    for path in [*files, ROOT / 'question_package/meanings.toml', females.folder / 'data/effective_females.csv']:
        assert sha256(path.read_bytes()) in values, path.name
    for vocabulary in vocabularies:
        assert {vocabulary['commit'], vocabulary['sha256']} <= values
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, encoding='utf-8', check=True)
    changed = subprocess.run(['git', 'status', '--porcelain', 'question_package'], cwd=ROOT, capture_output=True,
                             encoding='utf-8', check=True).stdout.strip()
    assert head.stdout.strip() + ('-dirty' if changed else '') in values
    assert {duckdb.__version__, 'metasalmonpy', 'pandas', 'pyoxigraph'} <= values
    assert any('taxon' in value.lower() for value in values), 'it must say that taxon addresses were not tested'


def test_build_json_says_what_the_second_reading_compares(females):
    content = females.provenance_json('build.json')
    compared = [value for value in content['not_tested'] if 'second reading compares' in value]
    assert compared and all(word in compared[0] for word in ('printed value', 'year', 'population', 'species'))
    assert not any('person' in value for value in content['not_tested']), 'the first line of README.md says it'


def test_links_hold_meanings_and_no_number_and_no_population(packages):
    for name, package in packages.items():
        text = package.provenance_path('links.nq').read_text(encoding='utf-8')
        store = pyoxigraph.Store()
        store.load(text.encode('utf-8'), format=pyoxigraph.RdfFormat.N_QUADS)
        assert len(store) > 10
        lines = text.splitlines()
        assert lines == sorted(lines) and 'urn:question-package:' in text and 'iadopt' in text
        assert 'file:' not in text
        tokens = set(re.findall(r'[\w.,]+', text))
        for table in package.metadata('tables'):
            for row in package.table(table['table_id']):
                printed = row.get('printed_value', '')
                assert len(printed) < 3 or printed not in tokens, (name, row['row_id'])
                assert row['population'] not in text
    females = packages['effective-females'].provenance_path('links.nq').read_text(encoding='utf-8')
    assert 'level: needs stock, source says stream' in females
    assert 'catch-book' not in females, 'only the tables that the package uses'


# --- Reading sheet ----------------------------------------------------------------------------------------------------

def test_reading_sheet_of_the_copies(females, fixture_workspace):
    text = females.readme
    lines = text.splitlines()
    assert lines[0] == 'No person has read this package.'
    assert text.rstrip().endswith('Local use only.')
    assert len(lines) <= 150
    for words in ('How many effective female spawners did each sockeye stock have in each year?',
                  'Do not count them as independent evidence.',
                  'The column name says escapement, but the numbers are effective females.',
                  'metasalmonpy', 'python -m question_package build', 'DIGEST --vocabulary snapshot', 'proposed',
                  'fence damaged'):
        assert words in text, words
    assert 'do not add the rows' in text.lower()
    assert 'shared term' in text
    assert fixture_workspace.digest not in text


@pytest.mark.parametrize('name, words, number', [
    ('effective-females', ['river-office'], 23), ('effective-females', ['lake-archive'], 24),
    ('effective-females', ['The owners of this stock keep its numbers closed.'], 12),
    ('effective-females', ['A study tests its forecast on these years.'], 3),
    ('stream-spawners', ['relative'], 4), ('stream-spawners', ['low water'], 3), ('stream-spawners', ['zero'], 1),
    ('recruits-per-spawner', ['weir open'], 2), ('recruits-per-spawner', ['fence damaged'], 2),
    ('harvest', ['catch-book'], 9), ('effective-females', ['stock, river-office'], 23)])
def test_reading_sheet_has_the_numbers_of_the_tables(packages, name, words, number):
    lines = packages[name].readme.splitlines()
    assert any(all(word.lower() in line.lower() for word in words) and whole(number).search(line) for line in lines)


@pytest.mark.parametrize('name, words', [
    ('effective-females', ['stream-walks', 'level']), ('effective-females', ['field-survey', 'sex']),
    ('effective-females', ['coast-digest', 'sex']), ('stream-spawners', ['river-office', 'level'])])
def test_reading_sheet_names_each_refused_source_with_its_reason(packages, name, words):
    text = packages[name].readme
    assert any(all(word in line for word in words) for line in text.splitlines()), text


def test_reading_sheet_says_the_assumption_of_the_join(packages):
    assert 'The spawners of a year are the parents of the recruits of that brood year.' in packages[
        'recruits-per-spawner'].readme


def test_reading_sheet_asks_a_person_to_decide_a_contradiction(tmp_path, packages):
    """North and south print the same numbers, one for both sexes and one for females. West is not involved."""
    same = numbers(1000)
    sources = {'north': source(series('Bear', same)), 'south': source(series('Bear Lake', same), record(sex='female')),
               'west': source(series('Elk', numbers(3000)))}
    ask = question('all', [need(sex=['both', 'female'])], ['west/count'])
    lines = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package.readme.splitlines()
    for name in ('north', 'south'):
        assert f'- {name}/count: accepted, but no row is used: contradicted: 12 rows' in lines
    assert lines.index('- north/count: accepted, but no row is used: contradicted: 12 rows') > lines.index(
        'Sources refused:')
    first = lines[lines.index('## What a person must check') + 2]
    assert first == ('- Two sources print the same numbers with different meanings. Decide which meaning is right, or '
                     'leave both out: see left_out.csv.')
    harvest = packages['harvest'].readme
    assert 'no row is used' not in harvest and 'different meanings' not in harvest


def test_reading_sheet_counts_only_rows_that_another_record_also_counts(tmp_path):
    """The second stock has no region, so nobody can tell if the region counts it. The rule names a refused record
    in the second question: it was not applied there, and the sheet must not say so."""
    columns, keys = ('pop', 'year', 'n', 'reg'), {'region': 'reg'}
    parts = [['Bear', 1990, 500, 'N'], ['Bear', 1991, 510, 'N'], ['Elk', 1990, 300, '']]
    wholes = [['All', 1990, 900, 'N'], ['All', 1991, 910, 'N']]
    sources = {'alpha': source(parts, record(keys=keys), columns=columns),
               'beta': source(wholes, record(level='region', keys=keys), columns=columns)}
    rule = {'part': ['alpha/count'], 'whole': 'beta/count', 'on': ['region', 'year'], 'why': 'Stocks lie in regions.'}
    marked = question('marked', [need(level=['stock', 'region'])], ['alpha/count'], overlap='mark')
    stocks = question('stocks', [need()], ['alpha/count'])
    workspace = make_workspace(tmp_path, sources, [marked, stocks], within=[rule])
    package = assert_passes(workspace.build('marked')).package
    marks = Counter(row['also_counted_in'] for row in package.rows_of('fish', 'alpha/count'))
    assert marks == {'beta/count': 2, 'not known: blank region': 1}
    assert '"not known": a key of an overlap rule is blank.' in package.column('fish', 'also_counted_in')[
        'column_description']
    lines = package.readme.splitlines()
    assert any(line.startswith('4 rows are also counted in another record') for line in lines), 'parts and wholes'
    assert any(line.startswith('For 1 rows the program cannot tell') for line in lines), package.readme
    text = assert_passes(workspace.build('stocks')).package.readme
    assert '## Overlap rules that name these records' in text and 'were applied' not in text
    assert 'beta/count: level' in text, 'the whole is refused, so the rule did nothing'


def test_reading_sheet_counts_the_populations_of_each_source_and_compares_their_names(tmp_path):
    """Alpha and beta name the same fish, so their names are not added. Beta has one population in each decade, but
    not the same one."""
    sources = {'alpha': source(series('Bear', [41, 42, 43], first=1998) + series('Elk', [51, 52, 53], first=1998)),
               'beta': source(series('Bear Lake', [61, 62], first=1998) + series('Elk Lake', [71, 72], first=2000))}
    ask = question('all', [need()], ['alpha/count', 'beta/count'])
    text = assert_passes(make_workspace(tmp_path, sources, [ask]).build('all')).package.readme
    assert 'alpha: 1990s: 2; 2000s: 2' in text and 'beta: 1990s: 1; 2000s: 1' in text
    assert '1990s: 3' not in text and 'two sources can name the same fish' in text
    assert 'The set of populations changes over time.' in text
    steady = {'alpha': source(series('Bear', [41, 42, 43], first=1998) + series('Elk', [51, 52, 53], first=1998))}
    ask = question('steady', [need()], ['alpha/count'])
    text = assert_passes(make_workspace(tmp_path / 'steady', steady, [ask]).build('steady')).package.readme
    assert 'alpha: 1990s: 2; 2000s: 2' in text and 'The set of populations changes over time.' not in text
    # Two populations in each decade, but not in each year: a mean by year would compare different sets.
    gaps = {'alpha': source(series('Bear', [41, 42, 43], first=1990) + series('Elk', [51, 52], first=1990))}
    text = assert_passes(make_workspace(tmp_path / 'gaps', gaps, [ask]).build('steady')).package.readme
    assert 'alpha: 1990s: 2.' in text and 'The set of populations changes over time.' in text


def test_reading_sheet_counts_two_species_in_one_river_as_two_populations(tmp_path):
    """populations.csv had four rows, and the sheet said `2 populations` and no word about the pink that stopped."""
    rows = [[name, year, kind, 41 + step] for kind, last in (('sockeye', 2003), ('pink', 1995))
            for name in ('Bear', 'Elk') for step, year in enumerate(range(1990, last))]
    made = source(rows, record(keys={'species': 'fish'}), columns=('pop', 'year', 'fish', 'n'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    assert len(package.provenance('populations.csv')) == 4
    assert '36 rows, 4 populations' in package.readme and 'alpha: 1990s: 4; 2000s: 2.' in package.readme
    assert 'The set of populations changes over time.' in package.readme


def test_reading_sheet_has_each_count_in_the_line_that_says_what_it_counts(packages):
    """A looser test finds the number 5 in any line. Here each line is whole, with its counts in their order."""
    lines = packages['recruits-per-spawner'].readme.splitlines()
    for line in (
            '## Table spawners: 68 rows',
            '50 rows are in a series that another series repeats, in full or in part. Do not count them as independent '
            'evidence. See populations.csv for the years that agree, or for the record that reads the same cells.',
            '- field-survey/counts (proposed): 5 rows, 3 populations, 1990 to 1992, 1 zero values. One row: one value '
            'for this stock and year',
            'Not stated by the source: made_by: 63 rows; origin: 44 rows; adjustment: 5 rows; maturity: 5 rows; scale: '
            '5 rows; sex: 5 rows.',
            'Left out of the records that are not refused: contradicted: 12 rows; species not accepted: the source '
            'states another one: 2 rows; value missing: 2 rows; left out by the record: 1 rows; no year: 1 rows. See '
            'left_out.csv, which also has the rows of the refused records.',
            '## Table units: 35 rows'):
        assert line in lines, line


def test_long_lists_of_the_reading_sheet_end_with_the_number_of_the_rest(tmp_path):
    """The sheet stays short. It says how many entries it does not show, and where they are."""
    flags = [['P', 1990 + step, 41 + step, f'flag {step}'] for step in range(6)]
    sources = {'used': source(flags, record(keys={'flag': 'note'}), columns=('pop', 'year', 'n', 'note'))}
    sources |= {f'other{step}': source([['P', 1990, 51 + step]], record(sex='female')) for step in range(10, 23)}
    ask = question('all', [need(sex='both')], ['used/count'], [{'record': 'other10/count', 'facets': ['sex']}])
    other = question('other', [need(sex='female')], ['other10/count'])
    text = assert_passes(make_workspace(tmp_path, sources, [ask, other]).build('all')).package.readme
    assert 'flag 4: 1 rows; and 1 more: see the CSV files.' in text, 'six flags, and five are shown'
    assert 'other21/count: sex: needs both, source says female\n- and 1 more: see decisions.csv' in text


def test_reading_sheet_cuts_a_long_source_flag(tmp_path):
    """A source can print a paragraph as a flag. The sheet stays short, and the data table keeps the full text."""
    flag = 'The fence was open for nine days in the high water of the first week. ' * 3
    made = source([['P', 1990, 41, flag], ['P', 1991, 42, 'short']], record(keys={'flag': 'note'}),
                  columns=('pop', 'year', 'n', 'note'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    package = assert_passes(workspace.build('all')).package
    line, = [line for line in package.readme.splitlines() if line.startswith('Most frequent source flags')]
    assert f'{flag[:80]}…: 1 rows' in line and flag[:81] not in line and 'short: 1 rows' in line
    assert 'the full text is in the column source_flag' in line
    assert package.table('fish')[0]['source_flag'] == flag.strip()


def test_reading_sheet_says_what_a_row_is_if_the_key_repeats(tmp_path):
    """It counts the rows of the table. The two rows of pink are not in the table for sockeye."""
    rows = [['P', 1990, 'sockeye', 41], ['P', 1990, 'sockeye', 43], ['P', 1991, 'sockeye', 44], ['P', 1990, 'pink', 45],
            ['P', 1990, 'pink', 46]]
    made = source(rows, record(row='one visit to the stock', keys={'species': 'fish'}),
                  columns=('pop', 'year', 'fish', 'n'))
    asks = [question(name, [need(species=[name])], ['alpha/count']) for name in ('sockeye', 'pink')]
    workspace = make_workspace(tmp_path, {'alpha': made}, asks)
    text = assert_passes(workspace.build('sockeye')).package.readme
    assert 'one visit to the stock' in text
    assert '  - 2 rows repeat the key of population, species, year and part.' in text.splitlines()


def test_reading_sheet_does_not_count_marks_that_are_not_there(tmp_path):
    """`0 rows are also counted in another record` made a reader look for them. Here only pink has a whole."""
    columns, keys = ('pop', 'year', 'n', 'reg', 'fish'), {'region': 'reg', 'species': 'fish'}
    sources = {'alpha': source([['Bear', 1990, 41, 'N', 'pink'], ['Elk', 1990, 42, '', 'coho']], record(keys=keys),
                               columns=columns),
               'beta': source([['All', 1990, 90, 'N', 'pink'], ['All', 1990, 80, 'S', 'coho']],
                              record(level='region', keys=keys), columns=columns)}
    rule = {'part': ['alpha/count'], 'whole': 'beta/count', 'on': ['region', 'year'], 'why': 'Stocks lie in regions.'}
    asks = [question(fish, [need(level=['stock', 'region'], species=[fish])], ['alpha/count'], overlap='mark')
            for fish in ('coho', 'pink')]
    text = assert_passes(make_workspace(tmp_path, sources, asks, within=[rule]).build('coho')).package.readme
    assert 'For 1 rows the program cannot tell' in text
    assert 'also counted in another record' not in text and 'repeats' not in text


def test_all_overlap_rules_are_in_the_reading_sheet(tmp_path):
    """No file of the package has the other rules, so the list has no end after 12."""
    rows = [['All', 1990, 9000], *[[f'S{step}', 1990, 41 + step] for step in range(14)]]
    records = [record('total', base=CATCH, where='"pop" = \'All\''),
               record('stocks', base=CATCH, where='"pop" <> \'All\'')]
    rules = [{'part': ['alpha/stocks'], 'population': f'S{step}', 'whole': 'alpha/total', 'on': ['species', 'year'],
              'why': f'Reason {step}.'} for step in range(14)]
    ask = question('all', [need(base=CATCH)], ['alpha/total'])
    workspace = make_workspace(tmp_path, {'alpha': source(rows, *records)}, [ask], within=rules)
    text = assert_passes(workspace.build('all')).package.readme
    assert all(f'Reason {step}.' in text for step in range(14))


@pytest.mark.parametrize('same_source', [True, False])
def test_joined_table_says_that_it_has_no_marks(tmp_path, same_source):
    """A reader who opens only units.csv did not learn that its rows can be copies, or overlap."""
    sources = {'alpha': source([['P', 1990, 41, 81]], record(), record('young', base=RECRUITS, column='m'),
                               columns=('pop', 'year', 'n', 'm'), authority='One'),
               'beta': source([['P', 1990, 42]], record(base=RECRUITS), authority='One')}
    join = {'left': 'spawners', 'right': 'recruits', 'same_source': same_source, 'assumption': 'Parents and children.'}
    ask = question('pair', [need('spawners'), need('recruits', base=RECRUITS)], ['alpha/count'], join=join)
    package = assert_passes(make_workspace(tmp_path, sources, [ask]).build('pair')).package
    words = 'are marked only in the tables of the two needs'
    description, = [row['description'] for row in package.metadata('tables') if row['table_id'] == 'units']
    assert words in description and words in package.readme
    between = 'An overlap between the left and the right number is marked in no table'
    assert between in description and between in package.readme
    assert len(package.table('units')) == (1 if same_source else 2)
    assert ('A left number stands one time for each source of its right number.' in package.readme) is not same_source


def test_dictionary_describes_the_row_id_of_the_joined_table(packages):
    assert packages['recruits-per-spawner'].column('units', 'unit_id')['column_description'] == (
        'The two row ids of the pair.')


def review_digest(package):
    """The digest that a reading is bound to, computed from the files of the package as a person would do it."""
    files, question = package.files(), 'reproducibility/provenance/question.toml'
    used = {row['record'] for name in files if name.startswith('data/') for row in read_csv(package.folder / name)
            if 'record' in row}
    records = sorted((one['id'], one['sha256']) for one in package.provenance_json('records.json'))
    lines = [f'{sha256(content)}  {name}\n' for name, content in files.items() if name.startswith('data/')]
    lines.append(f'{sha256(files[question])}  {question}\n')
    lines += [f'{digest}  record {name}\n' for name, digest in records if name in used]
    return sha256(''.join(lines).encode('utf-8'))


@pytest.mark.parametrize('name', ['effective-females', 'recruits-per-spawner'])
def test_a_person_can_compute_the_digest_of_a_reading(packages, name):
    assert packages[name].provenance_json('build.json')['data_review_sha256'] == review_digest(packages[name])


def test_reading_sheet_changes_only_with_a_review_of_this_data(tmp_path, packages):
    workspace = copy_fixture(tmp_path)
    data = packages['effective-females'].files()['data/effective_females.csv']
    digest = review_digest(packages['effective-females'])
    row = {'kind': 'package', 'id': 'effective-females', 'sha256': digest, 'test': 'effective-females',
           'test_output_sha256': sha256(packages['effective-females'].provenance_path('decisions.csv').read_bytes()),
           'author_family': 'family-one', 'reviewer': 'Ada Reader', 'reviewer_family': 'person', 'verdict': 'accept',
           'date': '2030-01-02'}
    write_csv(workspace.path('reviews.csv'), [row])
    package = assert_passes(workspace.build('effective-females', tmp_path / 'packages/read')).package
    assert package.readme.splitlines()[0] == 'Ada Reader read this package on 2030-01-02: accept.'
    assert package.files()['data/effective_females.csv'] == data
    assert sha256(workspace.path('reviews.csv').read_bytes()) in leaves(package.provenance_json('build.json'))
    write_csv(workspace.path('reviews.csv'), [row | {'sha256': 'a' * 64}])
    package = assert_passes(workspace.build('effective-females', tmp_path / 'packages/other')).package
    assert package.readme.splitlines()[0] == 'No person has read this package.'


def test_reading_counts_if_the_author_of_the_records_is_also_a_person(tmp_path, packages):
    """The rule that an author's own family gives no review is for records. Here it hid a reading that was done."""
    workspace = copy_fixture(tmp_path)
    write_csv(workspace.path('reviews.csv'), [
        {'kind': 'package', 'id': 'harvest', 'sha256': review_digest(packages['harvest']), 'test': 'harvest',
         'test_output_sha256': 'a' * 64, 'author_family': 'person', 'reviewer': 'Ada Reader',
         'reviewer_family': 'person', 'verdict': 'accept', 'date': '2030-01-02'}])
    package = assert_passes(workspace.build('harvest')).package
    assert package.readme.splitlines()[0] == 'Ada Reader read this package on 2030-01-02: accept.'


def test_reading_sheet_gives_the_words_of_the_source_for_how_the_numbers_were_made(packages):
    """It printed `stated_outside_the_list: 1 rows`. The words of the source were only in records.json."""
    lines = [line for line in packages['stream-spawners'].readme.splitlines() if line.startswith('How the numbers')]
    assert len(lines) == 1 and 'counted: 3 rows' in lines[0]
    assert re.search('the record says "[^"]+": 1 rows', lines[0])
    for package in packages.values():
        assert 'stated_outside_the_list' not in package.readme and 'not_stated:' not in package.readme


@pytest.mark.parametrize('file, old, new', [
    ('records/river-office.toml', 'row = "one value for this stock and year"', 'row = "one value for this stock"'),
    ('questions/effective-females.toml', 'How many effective female spawners', 'How many effective females')])
def test_reading_does_not_count_after_a_meaning_changed(tmp_path, packages, file, old, new):
    """The data files are the same, but the record or the question that the person read says something else now."""
    workspace = copy_fixture(tmp_path)
    row = {'kind': 'package', 'id': 'effective-females', 'sha256': review_digest(packages['effective-females']),
           'test': 'effective-females', 'test_output_sha256': 'a' * 64, 'author_family': 'family-one',
           'reviewer': 'Ada Reader', 'reviewer_family': 'person', 'verdict': 'accept', 'date': '2030-01-02'}
    write_csv(workspace.path('reviews.csv'), [row])
    read = assert_passes(workspace.build('effective-females', tmp_path / 'packages/read')).package
    assert read.readme.splitlines()[0] == 'Ada Reader read this package on 2030-01-02: accept.'
    assert 'no person' not in ''.join(leaves(read.provenance_json('build.json')) + leaves(read.metadata('dataset')))
    workspace.edit(file, old, new)
    package = assert_passes(workspace.build('effective-females', tmp_path / 'packages/changed')).package
    assert package.files()['data/effective_females.csv'] == read.files()['data/effective_females.csv']
    assert package.readme.splitlines()[0] == 'No person has read this package.'


# --- Closed values ----------------------------------------------------------------------------------------------------

def assert_nothing_closed(place, content):
    assert not CLOSED_NUMBER.search(content), place
    assert not any(word in content for word in CLOSED_WORDS), place


def test_closed_values_are_in_no_file_and_no_message(results, fixture_workspace):
    for name, result in results.items():
        assert_nothing_closed(name, result.text.encode('utf-8'))
        for path, content in result.package.files().items():
            assert_nothing_closed(path, content)
    for name in QUESTIONS:
        assert_nothing_closed(name, fixture_workspace.check(name).text.encode('utf-8'))


def test_build_prints_no_cell(results):
    for result in results.values():
        assert not any(name in result.text for name in ('Ambrel', 'Brantow', 'Corvane', 'North Reach', 'Quill'))
        assert not whole(4376).search(result.text) and not whole(8653).search(result.text)


def test_closed_values_are_in_no_message_of_a_fault(tmp_path):
    """The closed rows have text in the value column here. The same text in an open row is a fault."""
    workspace = copy_fixture(tmp_path)
    file = 'sources/river-office/annual.csv'
    workspace.edit(file, ',777400,', ',about 777400,')
    workspace.edit(file, '777112', 'secret 777112')
    workspace.pin()
    assert_passes(workspace.check())
    workspace.edit(file, ',4376,', ',about 4376,')
    workspace.pin()
    result = workspace.build('effective-females')
    assert_fault(result, 'river-office', 'effective-females', whole(1), whole(2))
    assert_nothing_closed('message', result.text.encode('utf-8'))
    assert 'secret' not in result.text and '4376' not in result.text
    assert not list(workspace.packages.iterdir())


def without_digests(files):
    return {name: re.sub(rb'(?<!\w)([0-9a-f]{64}|[0-9a-f]{40})(?!\w)', b'DIGEST', content)
            for name, content in files.items()}


def test_changed_closed_value_changes_only_digests(tmp_path, packages):
    """Closed rows leave before the number test, the rules and the join, so they can have no effect at all."""
    workspace = copy_fixture(tmp_path)
    for old, new in ((',777112,', ',4781,'), (',777403,', ',2768,'), (',777503,closed fence', ',29226,open fence')):
        workspace.edit('sources/river-office/annual.csv', old, new)
    workspace.pin()
    for name in ('effective-females', 'recruits-per-spawner'):
        changed = assert_passes(workspace.build(name)).package.files()
        before = packages[name].files()
        assert changed != before, 'the digest of the source is in the package'
        assert without_digests(changed) == without_digests(before)


# --- Second reading ---------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def tampered(monkeypatch, workspace, table, change):
    """Change one table of the new package after the program wrote it and before the program reads it again.

    The table is changed each time that the program is about to read: when Python opens the file, when DuckDB makes a
    connection, and when the SDK is called. So the test does not depend on the order of the steps in the program.
    Yields a list that has an entry for each change.
    """
    done = []
    changed = {}

    def attempt():
        for path in workspace.packages.rglob(f'data/{table}.csv'):
            content = path.read_bytes()
            if content.count(b'\n') > 1 and content != changed.get(path):
                rows = read_csv(path)
                header = list(rows[0])
                rows = change(rows)
                if rows:
                    write_csv(path, rows)
                else:
                    path.write_text(','.join(header) + '\n', encoding='utf-8')
                changed[path] = path.read_bytes()
                done.append(path)

    def on_event(event, arguments):
        if event == 'open' and not is_write(arguments) and event_path(arguments).name == f'{table}.csv':
            attempt()

    def before(function):
        def call(*arguments, **options):
            attempt()
            return function(*arguments, **options)
        return call

    program = [module for name, module in list(sys.modules.items()) if name.split('.')[0] == 'question_package']
    for owner, name in ((duckdb, 'connect'), (metasalmonpy, 'validate_salmon_datapackage'),
                        (metasalmonpy, 'write_sdp_reproducibility_manifest'),
                        (metasalmonpy, 'validate_sdp_reproducibility_manifest')):
        original = getattr(owner, name)
        wrapped = before(original)
        for module in [owner, *program]:
            for attribute, value in list(vars(module).items()):
                if value is original:
                    monkeypatch.setattr(module, attribute, wrapped)
    with watching(on_event):
        yield done


def with_cell(column, value):
    def change(rows):
        assert rows[0][column] != value
        return [rows[0] | {column: value}, *rows[1:]]
    return change


def other_joined_number(rows):
    """Change the recruits of Ambrel 1990, in whatever column of the joined table they are."""
    return [{key: '42284' if cell == '42283' else cell for key, cell in row.items()} for row in rows]


def test_unchanged_package_passes_the_same_test(tmp_path, monkeypatch, packages):
    """The control: the change is made, but it is no change, and the build passes."""
    assert packages, 'the program is loaded'
    workspace = copy_fixture(tmp_path)
    with tampered(monkeypatch, workspace, 'effective_females', lambda rows: rows) as done:
        assert_passes(workspace.build('effective-females'))
    assert done


@pytest.mark.parametrize('name, table, change', [
    ('effective-females', 'effective_females', with_cell('year', '1900')),
    ('effective-females', 'effective_females', with_cell('value', '4376.5')),
    ('effective-females', 'effective_females', with_cell('printed_value', '43760')),
    ('effective-females', 'effective_females', with_cell('population', 'Ambrell')),
    ('stream-spawners', 'stream_spawners', with_cell('species', 'coho')),
    ('effective-females', 'effective_females', lambda rows: rows[1:]),
    ('effective-females', 'effective_females', lambda rows: rows + rows[-1:]),
    ('effective-females', 'effective_females', lambda rows: []),
    ('recruits-per-spawner', 'units', other_joined_number),
    ('recruits-per-spawner', 'units', lambda rows: rows[1:]),
], ids=['year', 'value', 'printed value', 'population', 'species', 'deleted row', 'repeated row', 'no row',
        'joined number', 'deleted unit'])
def test_second_reading_finds_a_changed_package(tmp_path, monkeypatch, packages, name, table, change):
    """An earlier program ended with exit code 0 after its second reading had found wrong numbers."""
    assert packages, 'the program is loaded'
    workspace = copy_fixture(tmp_path)
    with tampered(monkeypatch, workspace, table, change) as done:
        result = workspace.build(name)
    assert done, 'the change was never made'
    assert result.code == 1, result.text
    assert not list(workspace.packages.iterdir())


def test_second_reading_finds_a_species_that_is_a_code_of_the_table(tmp_path, monkeypatch):
    """`coho` is a code of this table, so only the source file can show that the first row is about sockeye."""
    rows = [['P', 1990, 'sockeye', 41], ['Q', 1990, 'coho', 43]]
    made = source(rows, record(keys={'species': 'species'}), columns=('pop', 'year', 'species', 'n'))
    workspace = make_workspace(tmp_path, {'alpha': made}, [question('all', [need()], ['alpha/count'])])
    assert_passes(workspace.check())  # the program is loaded
    with tampered(monkeypatch, workspace, 'fish', with_cell('species', 'coho')) as done:
        result = workspace.build('all')
    assert done, 'the change was never made'
    assert result.code == 1, result.text
    assert not list(workspace.packages.iterdir())


@pytest.mark.parametrize('old, new', [(',4376,', ',4378,'), ('Ambrel,North Lakes,1990', 'Ambrel,North Lakes,1989'),
                                      ('Ambrel,North Lakes,1990', 'Ambrle,North Lakes,1990')])
def test_second_reading_reads_the_source_file_again(tmp_path, old, new):
    """The source changes after the first reading. A second reading of the first copy in memory would miss it."""
    workspace = copy_fixture(tmp_path)
    changed = []

    def on_event(event, arguments):
        if (event == 'open' and is_write(arguments) and not changed
                and workspace.packages in event_path(arguments).parents):
            workspace.edit('sources/river-office/annual.csv', old, new)
            changed.append(True)

    with watching(on_event):
        result = workspace.build('effective-females')
    assert changed and result.code == 1, result.text
    assert not list(workspace.packages.iterdir())


# --- Installation -----------------------------------------------------------------------------------------------------

def test_new_package_must_be_new_and_outside(tmp_path):
    workspace = copy_fixture(tmp_path)
    old = tmp_path / 'packages/old'
    old.mkdir()
    (old / 'keep.txt').write_text('keep', encoding='utf-8')
    before = {path: path.read_bytes() for path in workspace.folder.rglob('*') if path.is_file()}
    for target in (old, workspace.path('new'), workspace.path('sources/river-office/new')):
        assert workspace.build('harvest', target).code == 1
        assert target == old or not target.exists()
    assert [path.name for path in old.iterdir()] == ['keep.txt']
    assert {path: path.read_bytes() for path in workspace.folder.rglob('*') if path.is_file()} == before


def test_new_package_must_be_outside_a_source_folder_elsewhere(tmp_path):
    """The folder of a source can be absolute, so it can be outside the workspace."""
    workspace = copy_fixture(tmp_path)
    outside = tmp_path / 'elsewhere'
    shutil.move(workspace.path('sources/catch-book'), outside)
    workspace.edit('sources.toml', 'folder = "sources/catch-book"', f'folder = "{outside}"')
    assert_passes(workspace.build('harvest'))
    result = workspace.build('harvest', outside / 'new')
    assert result.code == 1, result.text
    assert sorted(path.name for path in outside.iterdir()) == ['book.txt', 'catch.csv']


def test_temporary_folder_is_private_and_goes_away(tmp_path, monkeypatch):
    """At the time of the rename all files exist. That is the last moment at which a temporary file can be seen."""
    workspace = copy_fixture(tmp_path)
    work, temporary = tmp_path / 'here', tmp_path / 'tmp'
    work.mkdir()
    temporary.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv('TMPDIR', str(temporary))
    monkeypatch.setattr(tempfile, 'tempdir', str(temporary))
    target = workspace.packages / 'effective-females'
    seen = []

    def on_event(event, arguments):
        if event == 'os.rename' and Path(os.fsdecode(arguments[1])) == target:
            inside = Path(os.fsdecode(arguments[0])).relative_to(workspace.packages)
            seen.append(stat.S_IMODE((workspace.packages / inside.parts[0]).stat().st_mode))
            for place in (workspace.packages, work, temporary):
                for path in place.rglob('*'):
                    if path.is_file():
                        assert_nothing_closed(path, path.read_bytes())

    with watching(on_event):
        assert_passes(workspace.build('effective-females'))
    assert seen == [0o700]
    assert [path.name for path in workspace.packages.iterdir()] == ['effective-females']
    assert not list(work.iterdir()) and not list(temporary.iterdir())


def test_two_folders_give_the_same_bytes(tmp_path, packages):
    workspace = copy_fixture(tmp_path / 'another/much longer/place')
    for name, package in packages.items():
        assert assert_passes(workspace.build(name)).package.files() == package.files()


def test_command_line_in_a_new_process(tmp_path, packages):
    """`python -m question_package`, with another hash seed, time zone, locale and user, gives the same bytes."""
    workspace = copy_fixture(tmp_path)
    blocked = tmp_path / 'blocked'
    blocked.mkdir()
    (blocked / 'sitecustomize.py').write_text(
        'import socket\ndef refuse(*arguments, **options):\n    raise SystemExit("the test has no network")\n'
        'socket.socket.connect = socket.getaddrinfo = refuse\n', encoding='utf-8')
    paths = [str(blocked), str(ROOT / 'python/src'), os.environ.get('PYTHONPATH', '')]
    environment = os.environ | {'PYTHONPATH': os.pathsep.join(filter(None, paths)), 'PYTHONHASHSEED': '7',
                                'TZ': 'Pacific/Auckland', 'LC_ALL': 'C', 'USER': 'invented-user',
                                'LOGNAME': 'invented-user', 'PYTHONDONTWRITEBYTECODE': '1'}

    def run(*arguments):
        return subprocess.run([sys.executable, '-m', 'question_package', *map(str, arguments), '--vocabulary',
                               'snapshot'], cwd=ROOT, env=environment, capture_output=True, encoding='utf-8')

    target = tmp_path / 'packages/new'
    done = run('build', workspace.folder, 'recruits-per-spawner', target, '--trusted-holds-sha256', workspace.digest)
    assert done.returncode == 0, done.stderr
    assert Package(target).files() == packages['recruits-per-spawner'].files()
    fault = run('check', workspace.folder, '--trusted-holds-sha256', 'f' * 64)
    assert fault.returncode == 1
    assert fault.stderr == 'question package: holds.toml is not the approved file\n'


def test_build_that_is_ended_removes_its_temporary_folder(tmp_path):
    """A time limit ends a job with SIGTERM. The folder beside the target then kept a package that nobody checked."""
    workspace = copy_fixture(tmp_path)
    ended = tmp_path / 'ended'
    ended.mkdir()
    (ended / 'sitecustomize.py').write_text(
        'import os, signal, sys\nsent = []\ndef end(event, arguments):\n'
        '    if event == "open" and ".question-package-" in str(arguments[0]) and not sent:\n'
        '        sent.append(True)\n        os.kill(os.getpid(), signal.SIGTERM)\nsys.addaudithook(end)\n',
        encoding='utf-8')
    paths = [str(ended), str(ROOT / 'python/src'), os.environ.get('PYTHONPATH', '')]
    done = subprocess.run([sys.executable, '-m', 'question_package', 'build', str(workspace.folder), 'harvest',
                           str(workspace.packages / 'harvest'), '--trusted-holds-sha256', workspace.digest,
                           '--vocabulary', 'snapshot'], cwd=ROOT, capture_output=True, encoding='utf-8',
                          env=os.environ | {'PYTHONPATH': os.pathsep.join(filter(None, paths))})
    assert done.returncode == 1, done.stderr
    assert not list(workspace.packages.iterdir())


def test_no_file_has_a_time_a_user_or_a_path_of_this_machine(packages, fixture_workspace):
    places = [str(fixture_workspace.folder), str(fixture_workspace.packages), str(ROOT), str(Path.home())]
    for name, package in packages.items():
        for path, content in package.files().items():
            text = content.decode('utf-8')
            assert not any(place in text for place in places), (name, path)
            assert date.today().isoformat() not in text and not re.search(r'\b\d\d:\d\d:\d\d\b', text), (name, path)


def test_main_vocabulary_without_a_network_stops(tmp_path, network):  # noqa: F811
    """The build must not use the snapshot in silence. The network is blocked, so `git ls-remote` fails here."""
    workspace = copy_fixture(tmp_path)
    code, _, err = workspace.run('build', 'harvest', workspace.packages / 'harvest', vocabulary='main')
    assert network, 'the program did not ask for the main branch'
    network.clear()
    assert code == 1 and err.startswith('question package: ')
    assert not list(workspace.packages.iterdir())


def test_wrong_command_line_is_a_fault_and_not_a_refusal(tmp_path):
    """Exit code 2 means only that a question is refused."""
    code, _, err = run_main(['build', tmp_path])
    assert code == 1 and err.startswith('question package: ')


@pytest.mark.parametrize('arguments', [['build', 'harvest'], ['build'], []])
def test_build_needs_one_question_and_one_new_path(tmp_path, arguments):
    """There is no build of all questions, and no default place that could hold an older package."""
    workspace = copy_fixture(tmp_path)
    code, _, _ = run_main([*arguments[:1], workspace.folder, *arguments[1:], '--trusted-holds-sha256',
                           workspace.digest, '--vocabulary', 'snapshot'])
    assert code != 0 and not list(workspace.packages.iterdir())
