"""Invented cohorts and empty monthly series: no index values in fixtures."""

import json
from datetime import date
from unittest.mock import Mock

import duckdb
import pytest

from cohort import exposure, release as rc, release_index as index
from cohort.exposure_windows import SYSTEM


@pytest.fixture
def admitted_window(monkeypatch):
    stock, year, age = 'Example:estuary', 2060, '1.2'
    monkeypatch.setitem(SYSTEM, stock, 'Bristol Bay')
    d1 = [dict(population=stock, brood_year=year, age='42', age_basis='Gilbert-Rich')]
    d1.extend([dict(d1[0], age='1', age_basis='freshwater only'), dict(d1[0], brood_year=year+1)])
    target = dict(stocks=[stock], brood_year_scope=[year, year])
    legacy = dict(stocks=[stock], brood_year_scope=[year+1, year+2])
    series = dict(pdo={}, npgo={}, npgo_final_month=date(year, 1, 1))
    names = [col.split()[0] for col in exposure.FIELDS.split(',')]
    rows = [dict(zip(names, r, strict=True)) for r in exposure.rows([(stock, year, age)], series,
            {k: ('index', 'invented', 'invented') for k in exposure.INDICES}, indices_only=True)]
    return d1, rows, target, legacy


def test_both_indices_for_each_admitted_window(admitted_window):
    d1, rows, target, legacy = admitted_window
    assert {r['variable'] for r in rows} == {'pdo', 'npgo'}
    for variable in exposure.INDICES:
        group = [r for r in rows if r['variable'] == variable]
        assert [(r['stage'], r['winter_ordinal']) for r in group] == [
            ('first_marine_summer', None), ('ocean_winter', 1), ('ocean_winter', 2), ('return_migration', None)]
        assert all(r['value'] is None and r['status'] == 'missing' for r in group)
        assert all(bool(r['note']) == (variable == 'npgo') for r in group)
    assert index.index_join(d1, rows, target, legacy)['matched'] == 1
    with pytest.raises(ValueError, match='stage-window mismatch'):
        index.index_join(d1, [r for r in rows if r['winter_ordinal'] != 2], target, legacy)
    with pytest.raises(ValueError, match='outside declared domains'):
        index.index_join(d1, rows + [dict(rows[0], variable='sst')], target, legacy)


@pytest.mark.parametrize('near_miss', ['shifted_start', 'duplicate'])
def test_index_join_rejects_stage_window_near_miss(admitted_window, near_miss):
    d1, rows, target, legacy = admitted_window
    if near_miss == 'shifted_start':
        row = next(r for r in rows if r['stage'] == 'first_marine_summer')
        start = row['window_start']
        row['window_start'] = start.replace(month=start.month + 1)
    else:
        rows.append(rows[0].copy())
    with pytest.raises(ValueError, match='index stage-window mismatch'):
        index.index_join(d1, rows, target, legacy)


def test_pins_bind_parsed_bytes_to_original_and_refetch(tmp_path):
    folder = tmp_path/rc.FETCH
    folder.mkdir(parents=True)
    (folder/'pdo.dat').write_text('Invented\nYear Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec\n', encoding='utf-8')
    (folder/'npgo.txt').write_text('# Last update invented\n# PRELIMINARY: Values after Jan-2060 are preliminary\n', encoding='utf-8')
    original = rc.tree(folder)
    receipt = {name: dict(url=url, group=v, sha256=original[name], retrieved='2060-01-01', bytes=(folder/name).stat().st_size)
               for v, name, url in index.FILES}
    (folder/'manifest.json').write_text(json.dumps(receipt), encoding='utf-8')
    d2 = tmp_path/'original.json'
    d2.write_text(json.dumps(dict(inputs=dict(raw=original))), encoding='utf-8')
    pins = rc.tree(tmp_path)
    data, _, versions = index.pinned_indices(tmp_path, pins, d2.name)
    assert not data['pdo'] and not data['npgo'] and versions['pdo'][0] == original['pdo.dat']
    wrong_hash = original | {'npgo.txt': original['pdo.dat']}
    d2.write_text(json.dumps(dict(inputs=dict(raw=wrong_hash))), encoding='utf-8')
    with pytest.raises(ValueError, match='original / re-fetch mismatch'):
        index.pinned_indices(tmp_path, rc.tree(tmp_path), d2.name)
    with pytest.raises(ValueError, match='input pin mismatch'):
        index.pinned_indices(tmp_path, pins, d2.name)

    d2.write_text(json.dumps(dict(inputs=dict(raw=original))), encoding='utf-8')
    receipt['pdo.dat']['bytes'] += 1
    (folder/'manifest.json').write_text(json.dumps(receipt), encoding='utf-8')
    with pytest.raises(ValueError, match='index original / re-fetch mismatch'):
        index.pinned_indices(tmp_path, rc.tree(tmp_path), d2.name)


def test_extend_preserves_prior_and_rewrites_new_missing_basis(tmp_path):
    prior, out = tmp_path/'prior', tmp_path/'out'
    prior.mkdir()
    out.mkdir()
    legacy = dict(stocks=['Example:estuary'], brood_year_scope=[2060, 2060])
    with duckdb.connect() as db:
        db.sql("""SELECT 'old' AS row_id, 'Example:estuary' AS population, 2060 AS brood_year,
                         NULL::DOUBLE AS value, 'legacy basis' AS evidence_basis,
                         'invented series' AS citation, 'no months' AS reason""").write_parquet(str(prior/'exposures.parquet'))
    names, types, (old,) = index.rc3.parquet(prior, 'exposures')

    def changed(**fields):
        return tuple(fields.get(name, value) for name, value in zip(names, old, strict=True))

    with pytest.raises(ValueError, match='recomputed prior exposure differs'):
        index.extend(prior, out, (names, types, [changed(reason='different reason')]), legacy)
    with pytest.raises(ValueError, match='missing index row in predecessor domain'):
        index.extend(prior, out, (names, types, [changed(row_id='new')]), legacy)
    new = dict(row_id='new', brood_year=2061)
    index.extend(prior, out, (names, types, [old, changed(**new)]), legacy)
    assert index.rc3.parquet(out, 'exposures')[2] == [changed(**new, evidence_basis='invented series: no months'), old]


def test_build_selects_full_age_paths_and_records_requested_domain(tmp_path, monkeypatch):
    stock, years = 'Example:estuary', (2060, 2061)
    monkeypatch.setitem(SYSTEM, stock, 'Bristol Bay')
    prior, root, out = tmp_path/'prior', tmp_path/'inputs', tmp_path/'out'
    prior.mkdir()
    root.mkdir()
    with duckdb.connect() as db:
        db.sql("""SELECT * FROM (VALUES (2059, '42', 'Gilbert-Rich'), (2060, '42', 'Gilbert-Rich'),
                  (2061, '42', 'Gilbert-Rich'), (2061, '1', 'freshwater only'), (2062, '42', 'Gilbert-Rich'))
                  AS obs(brood_year, age, age_basis)""").project("*, 'Example:estuary' AS population").write_parquet(str(prior/'observations.parquet'))
    # Isolate selection and manifest assembly from assessment, auditing and packaging.
    for name in ('native_only.parquet', 'inventory.json'):
        (prior/name).touch()
    for name in ('original.json', *(f'{rc.FETCH}/{n}' for n in ('manifest.json', 'pdo.dat', 'npgo.txt'))):
        (root/name).parent.mkdir(parents=True, exist_ok=True)
        (root/name).touch()
    join = dict(domain=index.rc3.domain())
    old = dict(profile=index.rc3.PROFILE, join=join, inputs=rc.tree(root), outputs=rc.tree(prior),
               use={}, keys={}, rights={}, assumptions={'toy':'Toy ruling.'}, questions=[], native_only={},
               assumption_evidence={'toy':dict(kind='coordinator-inference', terms=[], ruled_by='toy authority')})
    index.rc3.write_json(prior/'manifest.json', old)
    assess = Mock(return_value=None)
    monkeypatch.setattr(index, 'assessed', assess)
    for name in ('extend', 'tables_at', 'write_package', 'counts'):
        monkeypatch.setattr(index, name, Mock(return_value=None))
    monkeypatch.setattr(index, 'audit', Mock(return_value=(dict(legacy=join), {})))

    index.build(prior, root, out, rc.sha(prior/'manifest.json'), stock, years, 'rules', 'original.json')
    assert rc.read_json(out/'manifest.json').get('assumption_evidence') == old['assumption_evidence']
    assert rc.read_json(out/'manifest.json')['index_domain'] == dict(
        stocks=[stock], brood_year_scope=list(years), age_bases=sorted(index.FULL_AGES))
    assess.assert_called_once_with(root, old, [(stock, 2060, '1.2'), (stock, 2061, '1.2')], 'rules', 'original.json')