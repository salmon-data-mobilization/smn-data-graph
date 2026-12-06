"""Invented cohorts and empty monthly series: no index values in fixtures."""

import json
from datetime import date

import pytest

from cohort import exposure, release as rc, release_index as index
from cohort.exposure_windows import SYSTEM


def test_both_indices_for_each_admitted_window(monkeypatch):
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
    original['npgo.txt'] = original['pdo.dat']
    d2.write_text(json.dumps(dict(inputs=dict(raw=original))), encoding='utf-8')
    with pytest.raises(ValueError, match='original / re-fetch mismatch'):
        index.pinned_indices(tmp_path, rc.tree(tmp_path), d2.name)
    with pytest.raises(ValueError, match='input pin mismatch'):
        index.pinned_indices(tmp_path, pins, d2.name)