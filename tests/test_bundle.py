"""Model-input bundle. Every release row here is SYNTHETIC: invented stock, sources and numbers."""

import csv
import hashlib
import json
import shutil
import tomllib
from fractions import Fraction
from pathlib import Path

import duckdb
import pytest

from cohort import bundle

SPEC = Path(__file__).parent / 'fixtures/bundle/spec.toml'
STOCK = 'SYNTH:1 Invented Lake'
YEARS = range(2001, 2011)
PROPERTY = 'https://w3id.org/smn/Abundance'
COMMON = "'single_read', 'INV', 'local-only', {assumptions}, {contested}"


def invented_release(folder):
    """A release-shaped directory with only the columns the exporter reads. Invented values."""
    folder.mkdir()
    terms = json.dumps({'terms': [{'role': 'property_class', 'iri': PROPERTY}]})
    with duckdb.connect() as db:
        db.execute('''CREATE TABLE observations (population VARCHAR, brood_year INTEGER, source_column VARCHAR,
            value DECIMAL(38,12), unit VARCHAR, uncertainty VARCHAR, source VARCHAR, row_id VARCHAR, evidence_status VARCHAR,
            rights VARCHAR, holds VARCHAR, assumptions VARCHAR, contested_by VARCHAR, source_flags VARCHAR, recipe_evidence VARCHAR)''')
        db.execute('''CREATE TABLE exposures (population VARCHAR, brood_year INTEGER, variable VARCHAR, statistic VARCHAR,
            winter_ordinal INTEGER, value DOUBLE, unit VARCHAR, source VARCHAR, row_id VARCHAR, evidence_status VARCHAR,
            rights VARCHAR, holds VARCHAR, assumptions VARCHAR, contested_by VARCHAR)''')
        for stock in (STOCK, 'SYNTH:2 Other Invented Lake'):
            for i, year in enumerate(YEARS):
                cells = [('smolts', 1000 + 10 * i, 'invented CV 0.1', terms, 'reproduced', 'none'),
                         ('recruits_a', 40 + i, 'not supplied', None, 'single_read', 'none'),
                         ('recruits_b', None if year == 2010 else 7 + i, 'not supplied', None, 'single_read',
                          'invented_flag=Excluded: invented reason' if year == 2003 else 'none')]
                for column, value, uncertainty, proof, status, flags in cells:
                    db.execute("INSERT INTO observations VALUES (?, ?, ?, ?, 'fish', ?, 'invented-table.csv', ?, ?, 'INV', "
                               "'local-only;redistribution-unconfirmed', 'none', ?, ?, ?)",
                               [stock, year, column, value, uncertainty, f'o-{stock[6]}-{year}-{column}', status,
                                'Q-invented' if year == 2002 and column == 'smolts' else 'none', flags, proof])
                for ordinal in (1, 2):
                    db.execute("INSERT INTO exposures VALUES (?, ?, 'index_a', 'mean', ?, ?, 'index units', 'invented index', ?, "
                               "'reproduced', 'INV2', 'local-only', 'A1-invented', 'none')",
                               [stock, year, ordinal, 0.25 * i - ordinal, f'e-{stock[6]}-{year}-{ordinal}'])
        for table in ('observations', 'exposures'):
            db.sql(f'FROM {table} ORDER BY row_id').write_parquet(str(folder / f'{table}.parquet'))
    pin_manifest(folder)
    return folder


def pin_manifest(folder):
    outputs = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.glob('*.parquet'))}
    (folder / 'manifest.json').write_text(json.dumps(dict(
        profile='synthetic-test', outputs=outputs, assumptions={'A1-invented': 'Invented assumption statement.'})), encoding='utf-8')


def spec_file(tmp_path, **changes):
    spec = tomllib.loads(SPEC.read_text(encoding='utf-8'))
    for key, value in changes.items():
        target = spec
        *parents, leaf = key.split('__')
        for part in parents:
            target = target[int(part) if part.isdecimal() else part]
        if value is None:
            del target[leaf]
        else:
            target[int(leaf) if leaf.isdecimal() else leaf] = value
    path = tmp_path / f'spec-{len(list(tmp_path.glob("spec-*")))}.json'
    path.write_text(json.dumps(spec), encoding='utf-8')
    return path, spec


def export(tmp_path, release, name='bundle', **changes):
    _, spec = spec_file(tmp_path, **changes)
    out = tmp_path / name
    bundle.build(release, spec, out, 'c' * 40)
    return out


def table(path):
    with path.open(encoding='utf-8', newline='') as fp:
        return list(csv.DictReader(fp))


def rewrite(path, rows):
    with path.open('w', encoding='utf-8', newline='') as fp:
        writer = csv.DictWriter(fp, rows[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def test_export_carries_table_dictionary_and_contract(tmp_path):
    release = invented_release(tmp_path / 'release')
    out = tmp_path / 'bundle'
    contract = bundle.export(release, SPEC, out)
    assert bundle.check(out) == bundle.check(out, release) == contract

    rows = table(out / 'data/units.csv')
    assert list(rows[0]) == ['id', 'by', 'smolt_to_adult', 'smolts', 'index_a_winter1']
    assert [r['by'] for r in rows] == [str(y) for y in YEARS] and rows[0]['id'] == f'{STOCK}/2001'
    # A derived cell equals its operands; a missing operand gives a missing cell, never a partial sum.
    for i, row in enumerate(rows[:-1]):
        expected = Fraction(40 + i + 7 + i, 1000 + 10 * i)
        assert float(row['smolt_to_adult']) == float(format(expected, '.12f'))
        assert float(row['smolts']) == 1000 + 10 * i and float(row['index_a_winter1']) == 0.25 * i - 1
    assert rows[-1]['smolt_to_adult'] == '' and rows[-1]['smolts'] != ''

    described = {r['column_name']: r for r in table(out / 'metadata/column_dictionary.csv')}
    assert list(described) == list(rows[0])
    target, smolts, index = (described[c] for c in ('smolt_to_adult', 'smolts', 'index_a_winter1'))
    assert target['unit_label'] == 'fish per fish' and target['release_terms'] == 'none' and target['uncertainty'] == 'none stated in release'
    assert target['evidence_status'] == 'reproduced=10;single_read=20' and target['assumption'].startswith('Invented')
    assert json.loads(smolts['release_terms']) == {'property_class': PROPERTY} and smolts['property_iri'] == PROPERTY
    assert smolts['uncertainty'] == 'invented CV 0.1' and smolts['assumption'] == 'none' and not smolts['term_iri']
    assert index['source'] == 'invented index' and index['release_assumptions'] == 'A1-invented' and index['unit_label'] == 'index units'

    assert {k: contract[k] for k in ('problem', 'target', 'by', 'id', 'metric', 'direction', 'holds')} == dict(
        problem='Predict the invented smolt-to-adult ratio of an invented stock by brood year.', target='smolt_to_adult',
        by='by', id='id', metric='rmse', direction='minimize', holds='local-only;redistribution-unconfirmed')
    assert contract['split'] == dict(method='brood-year order', fractions=[0.6, 0.2, 0.2], search_train=[2001, 2002, 2003, 2004, 2005],
                                     search_validation=[2006, 2007], sealed_test=[2008, 2009], excluded=[], no_target=[2010])
    assert contract['release']['manifest_sha256'] == hashlib.sha256((release / 'manifest.json').read_bytes()).hexdigest()
    assert len(contract['code_commit']) == 40 and contract['rights'] == ['INV', 'INV2'] and contract['contested_by'] == 'Q-invented'
    assert contract['assumptions'] == {'A1-invented': 'Invented assumption statement.'}
    assert contract['source_flags'] == {'invented_flag=Excluded: invented reason': [2003]}

    # A second export of the same release and specification is byte-identical.
    again = tmp_path / 'again'
    bundle.export(release, SPEC, again)
    assert bundle.tree(out) == bundle.tree(again)
    with pytest.raises(ValueError, match='fresh output'):
        bundle.export(release, SPEC, out)


@pytest.mark.parametrize('changes, error', [
    ({'variable__0__where': {'source_column': 'absent'}}, 'selects no release rows'),
    ({'variable__0__where': {'no_such_column': 'x'}}, 'release has no column'),
    ({'variable__0__where': {'unit': 'fish'}}, 'more than one release row'),
    ({'variable__1__where': {'variable': 'index_a', 'statistic': 'mean'}}, 'more than one release row'),
    ({'brood_years': [2001, 2002]}, 'empty split part'),
    ({'brood_years': [1901, 1902]}, 'no rows for stock'),
    ({'stock': 'SYNTH:9 Absent'}, 'no rows for stock'),
    ({'target__assumption': None}, 'states no uncertainty'),
    ({'split': [0.5, 0.2, 0.2]}, 'sum to 1'),
    ({'direction': 'up'}, 'direction'),
    ({'metric': None}, 'expected the keys'),
    ({'variable__0__name': 'by'}, 'reserved'),
    ({'target__per': [{'variable': 'index_a'}]}, 'release has no column'),
    ({'target__sum': [{'source_column': 'recruits_a'}, {'source_column': 'recruits_a', 'unit': 'fish'}]}, 'selectors overlap'),
    ({'target__per': [{'source_column': 'recruits_a', 'unit': 'fish'}]}, 'selectors overlap'),
    ({'target__assumption': 'None'}, 'placeholder'),
    ({'exclude_flags': ['absent_flag']}, 'no release row used carries'),
    ({'exclude_flags': ['invented_flag=Excluded: invented reason']}, 'flag keys'),
])
def test_export_fails_loudly(tmp_path, changes, error):
    release = invented_release(tmp_path / 'release')
    with pytest.raises(ValueError, match=error):
        export(tmp_path, release, **changes)
    assert not (tmp_path / 'bundle' / bundle.CONTRACT).exists()


def test_export_refuses_changed_release_and_mixed_units(tmp_path):
    release = invented_release(tmp_path / 'release')
    with duckdb.connect() as db:
        db.sql(f"SELECT * REPLACE (CASE WHEN source_column = 'recruits_b' THEN 'kg' ELSE unit END AS unit) "
               f"FROM read_parquet('{release / 'observations.parquet'}')").write_parquet(str(tmp_path / 'mixed.parquet'))
    shutil.move(tmp_path / 'mixed.parquet', release / 'observations.parquet')
    with pytest.raises(ValueError, match='pin mismatch'):
        export(tmp_path, release)
    pin_manifest(release)
    with pytest.raises(ValueError, match='mix units'):
        export(tmp_path, release, name='mixed')
    # A term that the release binds to only some of a column's rows is not the column's term.
    with duckdb.connect() as db:
        db.sql(f"SELECT * REPLACE (CASE WHEN brood_year = 2004 THEN NULL ELSE recipe_evidence END AS recipe_evidence) "
               f"FROM read_parquet('{release / 'observations.parquet'}')").write_parquet(str(tmp_path / 'terms.parquet'))
    shutil.move(tmp_path / 'terms.parquet', release / 'observations.parquet')
    pin_manifest(release)
    with pytest.raises(ValueError, match='carry different terms'):
        export(tmp_path, release, name='terms', target__sum=[{'source_column': 'recruits_a'}], target__per=None)


@pytest.mark.parametrize('table_name, replace, changes, error', [
    ('exposures', 'CAST(brood_year AS DOUBLE) + CASE WHEN brood_year = 2004 THEN 0.5 ELSE 0 END AS brood_year', {}, 'not a whole number'),
    ('exposures', 'CAST(brood_year AS DOUBLE) + CASE WHEN brood_year = 2010 THEN 0.5 ELSE 0 END AS brood_year', {}, 'not a whole number'),
    ('observations', "CASE WHEN source_column = 'smolts' THEN NULL ELSE unit END AS unit", {}, 'has no unit'),
    ('exposures', "CASE WHEN brood_year = 2004 THEN ' ' ELSE unit END AS unit", {}, 'has no unit'),
    ('observations', "CASE WHEN brood_year = 2004 THEN 'not supplied' ELSE uncertainty END AS uncertainty",
     {'variable__0__assumption': 'none'}, 'placeholder'),
])
def test_export_refuses_release_rows_it_cannot_use(tmp_path, table_name, replace, changes, error):
    release = invented_release(tmp_path / 'release')
    path = release / f'{table_name}.parquet'
    with duckdb.connect() as db:
        db.sql(f"SELECT * REPLACE ({replace}) FROM read_parquet('{path}')").write_parquet(str(tmp_path / 'changed.parquet'))
    shutil.move(tmp_path / 'changed.parquet', path)
    pin_manifest(release)
    with pytest.raises(ValueError, match=error):
        export(tmp_path, release, **changes)


def test_partial_uncertainty_is_recorded_as_partial(tmp_path):
    release = invented_release(tmp_path / 'release')
    path = release / 'observations.parquet'
    with duckdb.connect() as db:
        db.sql(f"SELECT * REPLACE (CASE WHEN brood_year = 2004 THEN 'not supplied' ELSE uncertainty END AS uncertainty) "
               f"FROM read_parquet('{path}')").write_parquet(str(tmp_path / 'partial.parquet'))
    shutil.move(tmp_path / 'partial.parquet', path)
    pin_manifest(release)
    with pytest.raises(ValueError, match='states no uncertainty'):
        export(tmp_path, release)
    out = export(tmp_path, release, name='stated', variable__0__assumption='Invented: the count is treated as exact.')
    smolts = next(r for r in table(out / 'metadata/column_dictionary.csv') if r['column_name'] == 'smolts')
    assert smolts['uncertainty'] == 'invented CV 0.1; none stated in release'
    bundle.check(out, release)
    # The dictionary cannot drop the assumption that the specification records.
    edit_dictionary(out, 'smolts', assumption='none')
    with pytest.raises(ValueError, match='assumption'):
        bundle.check(out)


def test_flagged_broods_leave_the_split_and_keep_their_row(tmp_path):
    release = invented_release(tmp_path / 'release')
    out = export(tmp_path, release, exclude_flags=['invented_flag'])
    contract = bundle.check(out, release)
    assert [r['by'] for r in table(out / 'data/units.csv')] == [str(y) for y in YEARS]
    # The flagged brood is not counted when the parts are formed: eight broods, not nine, fill 60/20/20.
    assert contract['split'] == dict(
        method='brood-year order', fractions=[0.6, 0.2, 0.2], search_train=[2001, 2002, 2004, 2005], search_validation=[2006, 2007],
        sealed_test=[2008, 2009], excluded=[dict(by=2003, reasons=['invented_flag=Excluded: invented reason'])], no_target=[2010])

    def back_in_training(c):
        c['split']['search_train'] = [2001, 2002, 2003, 2004, 2005]

    def never_excluded(c):
        c['split'].update(search_train=[2001, 2002, 2003, 2004, 2005], excluded=[])

    def other_reason(c):
        c['split']['excluded'][0]['reasons'] = ['invented_flag=Another invented reason']

    def flag_removed(c):
        c['source_flags'].clear()

    for i, change in enumerate((back_in_training, never_excluded, other_reason, flag_removed)):
        edited = shutil.copytree(out, tmp_path / f'edited-{i}')
        edit_contract(edited, change)
        with pytest.raises(ValueError, match='split: differs|no release row used carries'):
            bundle.check(edited)


SCENARIO = dict(name='scenario_count', given={'2004': 12, '2006': 3.5}, unit='fish', source='invented scenario note, item 1',
                description='Invented scenario count.', assumption='Invented: the scenario count is treated as exact.')


def with_given(**fields):
    column = {k: v for k, v in {**SCENARIO, **fields}.items() if v is not None}
    return [*tomllib.loads(SPEC.read_text(encoding='utf-8'))['variable'], column]


def test_given_column_carries_the_specified_values_and_no_release_evidence(tmp_path):
    release = invented_release(tmp_path / 'release')
    out = export(tmp_path, release, variable=with_given())
    contract = bundle.check(out, release)
    assert bundle.check(out) == contract and contract['variables'][-1] == 'scenario_count'
    # Each cell is the value that the specification gives for that brood year; every other year is missing.
    cells = {int(r['by']): r['scenario_count'] for r in table(out / 'data/units.csv')}
    assert {y: float(v) for y, v in cells.items() if v} == {int(y): v for y, v in SCENARIO['given'].items()} and len(cells) == len(YEARS)
    row = next(r for r in table(out / 'metadata/column_dictionary.csv') if r['column_name'] == 'scenario_count')
    assert (row['unit_label'], row['source'], row['assumption']) == (SCENARIO['unit'], SCENARIO['source'], SCENARIO['assumption'])
    assert (row['evidence_status'], row['uncertainty'], row['release_terms']) == ('not_in_release', 'none stated in release', 'none')
    assert row['column_description'].startswith('Invented scenario count. Given in the export specification for the brood years 2004, 2006;')
    # The descriptor has no evidence field, so the description that it repeats names the evidence status.
    assert descriptor_field(out, 'scenario_count')['description'] == row['column_description'] and 'not_in_release' in row['column_description']
    # It adds no release pin, hold, right or flag: those record release rows only.
    plain = bundle.check(export(tmp_path, release, name='plain'))
    assert all(contract[k] == plain[k] for k in ('release', 'holds', 'rights', 'source_flags', 'split', 'assumptions'))

    # A bundle that has only given variables pins only the target's release table.
    alone = bundle.check(export(tmp_path, release, name='alone', variable=with_given()[-1:]), release)
    assert list(alone['release']['tables']) == ['observations.parquet']


def descriptor_field(folder, column):
    descriptor = json.loads((folder / 'datapackage.json').read_text(encoding='utf-8'))
    return next(f for r in descriptor['resources'] if r['name'] == 'units' for f in r['schema']['fields'] if f['name'] == column)


def given_bundle(tmp_path):
    return export(tmp_path, invented_release(tmp_path / 'release'), variable=with_given())


# Row 3 is brood year 2004, which the specification gives; rows 0 and 4 are years that it does not give.
@pytest.mark.parametrize('row, cell, as_text', [
    (3, '13.0', False),  # a given year with another number
    (3, '', False),  # a given year left empty
    (4, '12.0', False),  # a number in a year that the specification does not give
    (0, 'bogus', True),  # text in such a year, with the dictionary changed to declare text
    (0, 'True', True),
    (0, 'nan', True),
    (0, ' ', True),
])
def test_check_rejects_a_given_cell_that_the_specification_does_not_state(tmp_path, row, cell, as_text):
    out = given_bundle(tmp_path)
    rows = table(out / 'data/units.csv')
    rows[row]['scenario_count'] = cell
    rewrite(out / 'data/units.csv', rows)
    if as_text:  # so that the package validation accepts the cell, and only this rule can refuse it
        edit_dictionary(out, 'scenario_count', value_type='string')
        descriptor = json.loads((out / 'datapackage.json').read_text(encoding='utf-8'))
        next(f for r in descriptor['resources'] if r['name'] == 'units' for f in r['schema']['fields'] if f['name'] == 'scenario_count')['type'] = 'string'
        (out / 'datapackage.json').write_text(json.dumps(descriptor), encoding='utf-8')
    repin(out)
    with pytest.raises(ValueError, match='values differ from those that the recorded specification gives'):
        bundle.check(out)


@pytest.mark.parametrize('column, fields, error', [
    ('scenario_count', dict(source='another invented note'), 'a given column carries the unit, source and description'),
    ('scenario_count', dict(unit_label='kg'), 'a given column carries the unit, source and description'),
    ('scenario_count', dict(evidence_status='reproduced=2'), 'a given column carries the unit, source and description'),
    ('scenario_count', dict(column_description='An invented release observation.'), 'a given column carries the unit, source and description'),
    ('scenario_count', dict(value_type='string'), 'the dictionary must declare a number'),
    ('smolts', dict(value_type='integer'), 'the dictionary must declare a number'),
])
def test_check_rejects_a_dictionary_row_that_contradicts_the_specification(tmp_path, column, fields, error):
    out = given_bundle(tmp_path)
    edit_dictionary(out, column, **fields)
    with pytest.raises(ValueError, match=error):
        bundle.check(out)


def retitle(descriptor):
    descriptor['title'] = 'Another invented title'


@pytest.mark.parametrize('column, change', [
    ('scenario_count', lambda f: f.update(type='integer')),
    ('scenario_count', lambda f: f.update(description='An invented release observation.')),
    ('scenario_count', lambda f: f.update(evidence_status='reproduced=2')),
    ('smolts', lambda f: f.update(type='string')),
    ('by', lambda f: f.pop('constraints')),
    (None, retitle),
])
def test_check_rejects_a_descriptor_that_contradicts_the_metadata_tables(tmp_path, column, change):
    out = given_bundle(tmp_path)
    bundle.check(out)
    path = out / 'datapackage.json'
    descriptor = json.loads(path.read_text(encoding='utf-8'))
    change(descriptor if column is None else next(
        f for r in descriptor['resources'] if r['name'] == 'units' for f in r['schema']['fields'] if f['name'] == column))
    path.write_text(json.dumps(descriptor, indent=2), encoding='utf-8')  # no pinned file changes, so no hash is updated
    with pytest.raises(ValueError, match='the package descriptor differs from the one that the metadata tables give'):
        bundle.check(out)


@pytest.mark.parametrize('changes, error', [
    ({'variable': with_given(given={'2011': 1})}, 'given maps brood years'),
    ({'variable': with_given(given={'04': 1})}, 'given maps brood years'),
    ({'variable': with_given(given={'02004': 1})}, 'given maps brood years'),
    ({'variable': with_given(given={'2004': True})}, 'given maps brood years'),
    ({'variable': with_given(given={'2004': None, '2006': 1})}, 'given maps brood years'),
    ({'variable': with_given(given=[2004, 2006])}, 'given maps brood years'),
    ({'variable': with_given(given={'2004': 'many'})}, 'given maps brood years'),
    ({'variable': with_given(given={'2004': float('inf')})}, 'given maps brood years'),
    ({'variable': with_given(given={})}, 'given maps brood years'),
    ({'variable': with_given(unit=None)}, 'spec: a column has'),
    ({'variable': with_given(source=None)}, 'spec: a column has'),
    ({'variable': with_given(assumption=None)}, 'spec: a column has'),
    ({'variable': with_given(table='observations')}, 'spec: a column has'),
    ({'variable': with_given(source=' ')}, 'source must be one non-empty line'),
    ({'variable': with_given(unit='')}, 'unit must be one non-empty line'),
    ({'variable': with_given(unit=' ')}, 'unit must be one non-empty line'),
    ({'variable': with_given(unit=True)}, 'unit must be one non-empty line'),
    # A component of the target comes from release selectors: a numerator operand, then the divisor.
    ({'variable': with_given(name='recruits_a')}, 'cannot take the name of a target component'),
    ({'variable': with_given(name='smolts')[-1:]}, 'cannot take the name of a target component'),
    # A difference of case or punctuation does not make another name.
    ({'target__sum': [{'source_column': 'Recruits-A'}], 'variable': with_given(name='recruits_a')}, 'cannot take the name of a target component'),
    ({'target__per': [{'source_column': 'SMOLTS'}], 'variable': with_given(name='smolts')[-1:]}, 'cannot take the name of a target component'),
    # Runs of punctuation, punctuation at the ends and outer spaces do not make another name either.
    ({'variable': with_given(name='recruits__a')}, 'cannot take the name of a target component'),
    ({'target__sum': [{'source_column': 'Recruits (A)'}], 'variable': with_given(name='recruits_a')}, 'cannot take the name of a target component'),
    ({'target__per': [{'source_column': ' smolts '}], 'variable': with_given(name='smolts')[-1:]}, 'cannot take the name of a target component'),
    ({'variable': with_given(assumption='n/a')}, 'placeholder'),
    ({'variable': with_given(name='smolts')}, 'repeated column name'),
    ({'target': dict(SCENARIO, name='smolt_to_adult')}, 'the target is never given'),
])
def test_given_column_must_state_its_years_unit_source_and_assumption(tmp_path, changes, error):
    with pytest.raises(ValueError, match=error):
        bundle.check_spec(spec_file(tmp_path, **changes)[1])


INDEX_TARGET = dict(name='index_target', table='exposures', where={'statistic': 'mean', 'winter_ordinal': 1},
                    assumption='Invented: the index is treated as exact.')


@pytest.mark.parametrize('replace, changes', [
    # The divisor is selected through another column: only the smolt rows are 'reproduced'.
    (None, {'target__per': [{'evidence_status': 'reproduced'}], 'variable': with_given(name='smolts')[-1:]}),
    # A numerator operand is selected through another column, and the release writes its name in another case.
    ("CASE WHEN source_column = 'recruits_a' THEN 'Recruits-A' ELSE source_column END AS source_column, "
     "CASE WHEN source_column = 'recruits_a' THEN 'two_read_agree' ELSE evidence_status END AS evidence_status",
     {'target__sum': [{'evidence_status': 'two_read_agree'}, {'source_column': 'recruits_b'}], 'variable': with_given(name='recruits_a')}),
    # An exposure row is named by its variable.
    (None, {'target': INDEX_TARGET, 'variable': with_given(name='index_a')[-1:]}),
])
def test_given_column_cannot_take_the_name_of_a_release_row_that_the_target_selects(tmp_path, replace, changes):
    release = invented_release(tmp_path / 'release')
    if replace:
        path = release / 'observations.parquet'
        with duckdb.connect() as db:
            db.sql(f"SELECT * REPLACE ({replace}) FROM read_parquet('{path}')").write_parquet(str(tmp_path / 'changed.parquet'))
        shutil.move(tmp_path / 'changed.parquet', path)
        pin_manifest(release)
    _, spec = spec_file(tmp_path, **changes)
    bundle.check_spec(spec)  # no selector names the component, so only the selected release rows can show it
    with pytest.raises(ValueError, match='cannot take the name of a target component'):
        bundle.build(release, spec, tmp_path / 'bundle', 'c' * 40)
    assert not (tmp_path / 'bundle' / bundle.CONTRACT).exists()
    # The same column under a name that no selected row has is accepted.
    given = dict(spec['variable'][-1], name='scenario_count')
    bundle.build(release, dict(spec, variable=[*spec['variable'][:-1], given]), tmp_path / 'other', 'c' * 40)
    bundle.check(tmp_path / 'other', release)


def test_description_with_outer_whitespace_exports_and_checks(tmp_path):
    release = invented_release(tmp_path / 'release')
    out = export(tmp_path, release, target__description='  Invented ratio.\t', variable__1__description=' Invented winter index. ')
    bundle.check(out, release)
    _, spec = spec_file(tmp_path, variable=with_given(description='\t Invented scenario count.  '))
    bundle.build(release, spec, tmp_path / 'given', 'c' * 40)
    bundle.check(tmp_path / 'given', release)
    described = {r['column_name']: r['column_description'] for r in table(tmp_path / 'given/metadata/column_dictionary.csv')}
    assert described['scenario_count'].startswith('Invented scenario count. Given in the export specification')
    assert descriptor_field(tmp_path / 'given', 'scenario_count')['description'] == described['scenario_count']


def edit_contract(folder, change):
    path = folder / bundle.CONTRACT
    contract = json.loads(path.read_text(encoding='utf-8'))
    change(contract)
    path.write_text(json.dumps(contract), encoding='utf-8')


def edit_dictionary(folder, column, **fields):
    path = folder / 'metadata/column_dictionary.csv'
    rows = table(path)
    next(r for r in rows if r['column_name'] == column).update(fields)
    rewrite(path, rows)
    repin(folder)


def repin(folder):
    """Record the current bytes, so a rule is tested and not only the byte pin."""
    edit_contract(folder, lambda c: c['files'].update({name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in c['files']}))


def swap_year(contract):
    contract['split']['search_train'][-1], contract['split']['sealed_test'][0] = (
        contract['split']['sealed_test'][0], contract['split']['search_train'][-1])


@pytest.mark.parametrize('change, error', [
    (lambda c: c['split']['sealed_test'].append(c['split']['search_train'][0]), 'split: differs'),
    (lambda c: c['split'].update(search_train=c['split']['sealed_test'], sealed_test=c['split']['search_train']), 'split: differs'),
    (swap_year, 'split: differs'),
    (lambda c: c['split'].update(search_validation=[]), 'split: differs'),
    (lambda c: c['split'].update(sealed_test=[2008, 2009, 2010], no_target=[]), 'split: differs'),
    (lambda c: c['split']['sealed_test'].pop(), 'split: differs'),
    (lambda c: c['split'].update(search_train=[2001], search_validation=[2002, 2003, 2004, 2005, 2006, 2007]), 'split: differs'),
    (lambda c: c.pop('metric'), 'metric differs from the recorded specification'),
    (lambda c: c.update(problem=''), 'problem differs from the recorded specification'),
    (lambda c: c.update(direction='sideways'), 'direction'),
    (lambda c: c.update(holds='redistribution-unconfirmed;local-only'), 'noncanonical holds'),
    (lambda c: c.update(holds='invented-hold'), 'invalid holds'),
    (lambda c: c.update(code_commit='unknown'), 'code commit'),
    (lambda c: c['release'].update(manifest_sha256='0' * 64), None),
    (lambda c: c.update(target='smolts'), 'target differs from the recorded specification'),
    (lambda c: c['variables'].reverse(), 'variables differs from the recorded specification'),
])
def test_check_rejects_an_incomplete_or_inconsistent_contract(tmp_path, change, error):
    release = invented_release(tmp_path / 'release')
    out = export(tmp_path, release)
    bundle.check(out, release)
    edit_contract(out, change)
    if error is None:  # a well-formed but wrong release hash is only detectable against the release
        bundle.check(out)
        error = 'release hash differs'
    with pytest.raises(ValueError, match=error):
        bundle.check(out, release)


def other_fractions(contract):
    contract['split'].update(fractions=[0.8, 0.1, 0.1], search_train=list(range(2001, 2008)), search_validation=[2008], sealed_test=[2009])


@pytest.mark.parametrize('change, error', [
    (other_fractions, 'split: differs'),
    (lambda c: c.update(spec={'invented': True}), 'spec: expected the keys'),
    (lambda c: c['spec'].update(problem='Another invented problem.'), 'problem differs from the recorded specification'),
    (lambda c: c['spec'].update(stock='SYNTH:2 Other Invented Lake'), 'stock differs from the recorded specification'),
    (lambda c: c['release'].pop('tables'), 'table pins'),
    (lambda c: c['release']['tables'].pop('exposures.parquet'), 'table pins'),
    (lambda c: c.pop('source_flags'), 'source_flags'),
    (lambda c: c.update(source_flags={'invented_flag=Excluded: invented reason': [1903]}), 'source_flags'),
    (lambda c: c.pop('assumptions'), 'assumptions'),
    (lambda c: c.update(assumptions={}), 'assumptions'),
    (lambda c: c.update(rights=[]), 'rights'),
    (lambda c: c.update(invented_key='x'), 'invented_key'),
])
def test_check_alone_rejects_a_contract_that_its_own_record_contradicts(tmp_path, change, error):
    out = export(tmp_path, invented_release(tmp_path / 'release'))
    bundle.check(out)
    edit_contract(out, change)
    with pytest.raises(ValueError, match=error):
        bundle.check(out)


@pytest.mark.parametrize('column, fields, error', [
    ('smolts', dict(source=''), 'lacks source'),
    ('smolts', dict(unit_label=''), 'lacks unit_label'),
    ('smolts', dict(evidence_status=''), 'lacks evidence_status'),
    ('smolts', dict(evidence_status='invented_status=3'), 'invalid evidence status'),
    ('smolts', dict(release_terms=''), 'lacks release_terms'),
    ('smolts', dict(release_terms='none'), 'differs from release_terms'),
    ('index_a_winter1', dict(property_iri='https://example.org/invented'), 'differs from release_terms'),
    ('index_a_winter1', dict(term_iri='https://example.org/invented'), 'differs from release_terms'),
    ('index_a_winter1', dict(release_terms='{"invented_role": "https://example.org/x"}'), 'role-to-IRI'),
    ('index_a_winter1', dict(assumption='none'), 'assumption differs from the recorded specification'),
    ('smolts', dict(uncertainty='none stated in release'), 'neither an uncertainty for every value nor the assumption'),
    ('by', dict(evidence_status='reproduced=1'), 'key column'),
])
def test_check_rejects_a_column_without_its_evidence(tmp_path, column, fields, error):
    release = invented_release(tmp_path / 'release')
    out = export(tmp_path, release)
    edit_dictionary(out, column, **fields)
    with pytest.raises(ValueError, match=error):
        bundle.check(out)


def test_check_rejects_edited_data_and_an_invalid_package(tmp_path):
    release = invented_release(tmp_path / 'release')
    out = export(tmp_path, release)
    data = out / 'data/units.csv'
    rows = table(data)
    rows[0]['smolts'] = '1'
    rewrite(data, rows)
    with pytest.raises(ValueError, match='changed after export'):
        bundle.check(out)

    other = export(tmp_path, release, name='other')
    path = other / 'metadata/column_dictionary.csv'
    rewrite(path, [r for r in table(path) if r['column_name'] != 'smolts'])
    with pytest.raises(Exception, match='smolts'):  # metasalmonpy's own package validation
        bundle.check(other)

    third = export(tmp_path, release, name='third')
    (third / bundle.CONTRACT).unlink()
    with pytest.raises(ValueError, match='no model contract'):
        bundle.check(third)

    # The recorded hash matches, but the bundle no longer follows from the release.
    fourth = export(tmp_path, release, name='fourth')
    edit_dictionary(fourth, 'smolts', source='another invented table')
    bundle.check(fourth)
    with pytest.raises(ValueError, match='differs from a fresh export'):
        bundle.check(fourth, release)


def redirect_metadata(folder):
    tables = table(folder / 'metadata/tables.csv')
    tables[0]['file_name'] = 'data/altered.csv'
    rewrite(folder / 'metadata/tables.csv', tables)


def redirect_descriptor(folder):
    path = folder / 'datapackage.json'
    descriptor = json.loads(path.read_text(encoding='utf-8'))
    next(r for r in descriptor['resources'] if r['name'] == 'units')['path'] = 'data/altered.csv'
    path.write_text(json.dumps(descriptor), encoding='utf-8')


@pytest.mark.parametrize('redirect', [redirect_metadata, redirect_descriptor])
def test_check_rejects_a_table_redirected_to_other_data(tmp_path, redirect):
    out = export(tmp_path, invented_release(tmp_path / 'release'))
    rows = table(out / 'data/units.csv')
    rows[0]['smolts'] = '1'
    rewrite(out / 'data/altered.csv', rows)  # the pinned file keeps its bytes
    redirect(out)
    with pytest.raises(ValueError, match='pinned data table'):
        bundle.check(out)


def test_check_rejects_a_variable_that_repeats_the_target(tmp_path):
    release = invented_release(tmp_path / 'release')
    # The same derivation under another name, with its selectors reordered and one given a redundant key.
    renamed = dict(name='renamed', table='observations', sum=[{'source_column': 'recruits_b'}, {'source_column': 'recruits_a'}],
                   per=[{'source_column': 'smolts', 'unit': 'fish'}], assumption='Invented: the operands are treated as exact.')
    out = export(tmp_path, release, variable__1=renamed)
    for against in (None, release):
        with pytest.raises(ValueError, match='repeats the target'):
            bundle.check(out, against)


def swap_ids(rows, contract):
    rows[0]['id'], rows[1]['id'] = rows[1]['id'], rows[0]['id']


def shift_years(rows, contract):
    for row in rows:
        row['by'] = str(int(row['by']) + 100)
    for part in (*bundle.PARTS, 'no_target'):
        contract['split'][part] = [y + 100 for y in contract['split'][part]]
    contract['source_flags'] = {flag: [y + 100 for y in years] for flag, years in contract['source_flags'].items()}


@pytest.mark.parametrize('change', [swap_ids, shift_years])
def test_check_rejects_ids_and_years_that_are_not_the_specified_broods(tmp_path, change):
    out = export(tmp_path, invented_release(tmp_path / 'release'))
    rows = table(out / 'data/units.csv')
    edit_contract(out, lambda c: change(rows, c))
    rewrite(out / 'data/units.csv', rows)
    repin(out)
    with pytest.raises(ValueError, match='id and by'):
        bundle.check(out)
