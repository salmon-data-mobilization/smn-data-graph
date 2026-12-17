"""Invented first summers, source grids and release pins."""

from datetime import date
from math import cos, radians

import pytest
from netCDF4 import Dataset

from cohort import release_ersst as sst


@pytest.fixture
def grid(tmp_path):
    with Dataset(tmp_path/'invented.nc', 'w') as f:
        f.license = sst.LICENSE
        for name, values in [('time', [0, 30]), ('lat', [58, 56, 50]), ('lon', [222, 230, 232])]:
            f.createDimension(name, len(values))
            f.createVariable(name, 'f8', (name,))[:] = values
        f['time'].units = 'days since 2002-06-01'
        v = f.createVariable('sst', 'f8', ('time', 'lat', 'lon'), fill_value=-999)
        v.units = 'degC'
        v.valid_range = [-1.8, 45]
        v[:] = [[[40, 4, 8], [40, 0, 12], [40, 40, 40]],
                [[40, 5, 9], [40, 1, 13], [40, 40, 40]]]
        yield f


MONTHS = {date(2002, m, 1) for m in (6, 7)}


def test_half_edges_quarter_corner_and_longitude_wrap(grid):
    series, cells = sst.grid_means(grid, MONTHS)
    assert len(cells) == 4
    a, b = cos(radians(58)), cos(radians(56))
    june = series[date(2002, 6, 1)]
    assert june['half'] == pytest.approx((4*a + 6*b) / (.75*a + 1.5*b))
    assert june['full'] == pytest.approx((12*a + 12*b) / (2*a + 2*b))
    assert series[date(2002, 7, 1)]['half'] == pytest.approx(june['half'] + 1)


def test_native_mask_and_bad_months(grid):
    grid['sst'][:, 0, 2] = -999
    grid['sst'][:, 1, 1] = 46
    assert len(sst.grid_means(grid, MONTHS)[1]) == 2
    grid['sst'][1, 0, 1] = -999
    with pytest.raises(ValueError, match='changing'):
        sst.grid_means(grid, MONTHS)
    grid['time'][1] = 1
    with pytest.raises(ValueError, match='duplicate'):
        sst.grid_means(grid, MONTHS)
    grid['time'][1] = 61
    with pytest.raises(ValueError, match='incomplete'):
        sst.grid_means(grid, MONTHS)


def test_full_ages_only_and_equal_months():
    obs = dict(population=sst.STOCK, age='42', age_basis='Gilbert-Rich', brood_year=2000)
    paths = sst.summers([obs, obs, dict(obs, age='31'), dict(obs, age='1', age_basis='freshwater only'),
                         dict(obs, brood_year=1951), dict(obs, population='Other')])
    series = {date(2002, m, 1): dict(half=float(m), full=m-1.) for m in range(6, 11)}
    row, = sst.new_rows(paths, series)
    assert (row['window_start'], row['window_end']) == (date(2002, 6, 1), date(2002, 10, 31))
    assert (row['age'], row['value'], row['n_obs'], row['coverage_fraction']) == ('1.2', 8., 5, 1.)
    assert row['variable'] == 'sst_ersstv5' and row['region'] == 'bc_seak_shelf'
    assert row['evidence_status'] == 'single_read' and row['holds'] == 'local-only;redistribution-unconfirmed'
    assert sst.comparison(series, [2000])['half_minus_full_mean_degC'] == 1
    with pytest.raises(ValueError, match='invalid comparison'):
        sst.comparison(series, [2000, 2000])
    series.pop(date(2002, 9, 1))
    with pytest.raises(ValueError, match='incomplete'):
        list(sst.new_rows(paths, series))


def test_audit_refuses_changed_rc5_or_bad_extension(tmp_path):
    for name in (*sst.COPIED, 'sdp/data/observations.csv', 'sdp/data/native_only.csv'):
        path = tmp_path/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'invented')
    csv = tmp_path/'sdp/data/exposures.csv'
    csv.write_bytes(b'header\nold\n')
    obs = dict(population=sst.STOCK, age='42', age_basis='Gilbert-Rich', brood_year=2000)
    series = {date(2002, m, 1): dict(half=float(m), full=1.) for m in range(6, 11)}
    evidence = sst.provenance(series, [sst.ocean_cell(58, -130)], [2000])
    row, = sst.new_rows(sst.summers([obs]), series)
    old = dict(row, variable='sst', row_id='old')
    table = (list(row), [], [tuple(old.values())])
    before = sst.inherited(tmp_path, table)
    tables = dict(observations=(list(obs), [], [tuple(obs.values())]), exposures=table)

    def audit():
        return sst.audit(tmp_path, tables, before, evidence)

    with pytest.raises(ValueError, match='stage'):
        audit()
    csv.write_bytes(b'header\nold\nnew\n')
    table[2].append(tuple(row.values()))
    assert audit()['matched'] == 1
    for bad in (dict(row, n_obs=4), dict(row, window_end=date(2002, 10, 30)), dict(row, value=7.)):
        table[2][1] = tuple(bad.values())
        with pytest.raises(ValueError, match='stage'):
            audit()
    table[2][1] = tuple(row.values())
    table[2][0] = tuple(dict(old, holds='none').values())
    with pytest.raises(ValueError, match='inherited'):
        audit()
    table[2][0] = tuple(old.values())
    (tmp_path/'observations.parquet').write_bytes(b'flag changed')
    with pytest.raises(ValueError, match='inherited'):
        audit()


def test_release_input_pins_before_decoding(tmp_path, monkeypatch):
    prior = tmp_path/'prior'
    prior.mkdir()
    raw, contract, out = (tmp_path/n for n in ('input.nc', 'contract.json', 'output'))
    raw.write_bytes(b'invented pin')
    manifest = prior/'manifest.json'
    sst.rc3.write_json(manifest, dict(profile='cohort-rc5', mapping_layout='cohort-rc4', outputs={}))
    digest = sst.rc.sha(manifest)
    sst.rc3.write_json(contract, dict(release=dict(manifest_sha256='another release')))
    pin = sst.rc.sha(contract)
    monkeypatch.setattr(sst, 'PIN', sst.rc.sha(raw))
    with pytest.raises(ValueError, match='manifest pin'):
        sst.build(prior, raw, contract, out, 'wrong', pin)
    with pytest.raises(ValueError, match='contract pin'):
        sst.build(prior, raw, contract, out, digest, 'wrong')
    with pytest.raises(ValueError, match='same RC5'):
        sst.build(prior, raw, contract, out, digest, pin)
    raw.write_bytes(b'changed')
    with pytest.raises(ValueError, match='ERSST or comparison'):
        sst.build(prior, raw, contract, out, digest, pin)
    assert not out.exists()
