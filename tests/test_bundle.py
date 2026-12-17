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
            target[leaf] = value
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
                                     search_validation=[2006, 2007], sealed_test=[2008, 2009], no_target=[2010])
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
    # Re-pin, so the dictionary rules are tested and not only the byte pin.
    edit_contract(folder, lambda c: c['files'].update({'metadata/column_dictionary.csv': hashlib.sha256(path.read_bytes()).hexdigest()}))


def swap_year(contract):
    contract['split']['search_train'][-1], contract['split']['sealed_test'][0] = (
        contract['split']['sealed_test'][0], contract['split']['search_train'][-1])


@pytest.mark.parametrize('change, error', [
    (lambda c: c['split']['sealed_test'].append(c['split']['search_train'][0]), 'a year is in two parts'),
    (lambda c: c['split'].update(search_train=c['split']['sealed_test'], sealed_test=c['split']['search_train']), 'sealed test years must come last'),
    (swap_year, 'sealed test years must come last'),
    (lambda c: c['split'].update(search_validation=[]), 'empty part'),
    (lambda c: c['split'].update(sealed_test=[2008, 2009, 2010], no_target=[]), 'target presence'),
    (lambda c: c['split']['sealed_test'].pop(), 'not the brood years of the table'),
    (lambda c: c['split'].update(search_train=[2001], search_validation=[2002, 2003, 2004, 2005, 2006, 2007]), 'stated fractions'),
    (lambda c: c.pop('metric'), 'missing metric'),
    (lambda c: c.update(problem=''), 'missing problem'),
    (lambda c: c.update(direction='sideways'), 'direction'),
    (lambda c: c.update(holds='redistribution-unconfirmed;local-only'), 'noncanonical holds'),
    (lambda c: c.update(holds='invented-hold'), 'invalid holds'),
    (lambda c: c.update(code_commit='unknown'), 'code commit'),
    (lambda c: c['release'].update(manifest_sha256='0' * 64), None),
    (lambda c: c.update(target='smolts'), 'repeated column'),
    (lambda c: c['variables'].reverse(), 'columns differ'),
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
    ('index_a_winter1', dict(assumption='none'), 'neither an uncertainty nor the assumption'),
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
    edit_dictionary(fourth, 'smolts', column_label='edited label')
    bundle.check(fourth)
    with pytest.raises(ValueError, match='differs from a fresh export'):
        bundle.check(fourth, release)
