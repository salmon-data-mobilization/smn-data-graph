"""Invented first summers, source grids and release pins."""

import shutil
import sys
from datetime import date
from math import cos, radians

import duckdb
import pytest
from netCDF4 import Dataset

from cohort import exposure, release as rc, release_ersst as sst, release_index as index, release_rc3 as scored
from cohort.exposure_windows import SYSTEM
from cohort.release_rules import Evidence, NPGO, PDO
from test_derive_mappings import inputs as scored_inputs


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
                         dict(obs, brood_year=1951), dict(obs, brood_year=2018), dict(obs, age='43'),
                         dict(obs, population='Other')])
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
    # A summer for age 1.3 cannot witness the comparison selector for age 1.2.
    other = dict(obs, age='52')
    tables['observations'][2][0] = tuple(other.values())
    other_row, = sst.new_rows(sst.summers([other]), series)
    table[2][1] = tuple(other_row.values())
    with pytest.raises(ValueError, match='comparison age path missing'):
        audit()
    tables['observations'][2][0] = tuple(obs.values())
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


@pytest.mark.parametrize('field', ['license', 'units', 'dimensions'])
def test_wrong_grid_metadata(grid, field):
    if field == 'license':
        grid.license = 'Other terms'
    elif field == 'units':
        grid['sst'].units = 'degF'
    else:
        grid.renameDimension('lat', 'other')
    with pytest.raises(ValueError, match='unexpected ERSST metadata'):
        sst.grid_means(grid, MONTHS)


def test_southwestern_centres(grid):
    grid['lat'][1] = 52
    grid['lon'][1] = 224
    _, cells = sst.grid_means(grid, MONTHS)
    assert {(c['lat'], c['lon']) for c in cells} == {(52, -136), (52, -128), (58, -136), (58, -128)}
    assert next(c for c in cells if (c['lat'], c['lon']) == (52, -136))['half'] == pytest.approx(cos(radians(52)))


def refresh(out, manifest):
    scored.write_json(out/'join.json', manifest['join'])
    manifest['counts'] = index.counts(out, manifest)
    manifest['outputs'] = {k: v for k, v in rc.tree(out).items() if k != 'manifest.json'}
    scored.write_json(out/'manifest.json', manifest)


def package(out, tables, manifest):
    shutil.rmtree(out/'sdp')
    sst.write_package(out/'sdp', tables, manifest['rights'], manifest['assumptions'], dataset=manifest['profile'])


@pytest.fixture
def rc5(scored_inputs, monkeypatch):
    """Extend the invented recipe fixture with a complete set of monthly index windows."""
    prior = scored_inputs/'prior'
    old = rc.read_json(prior/'manifest.json')
    stock, = scored.SYSTEM
    monkeypatch.setattr(sst, 'STOCK', stock)
    monkeypatch.setitem(SYSTEM, stock, 'Fraser')
    domain = scored.domain()
    old.update(profile='cohort-rc5', mapping_layout=index.PROFILE, use='toy', keys=rc.KEYS,
               assumption_evidence={}, measure_id='aged', index_domain=domain)
    old['assumptions']['A3-calendar-month-windows'] = 'Toy months'
    old['rights'].update(NOAA='Toy NOAA', O3D='Toy O3D')
    series = dict(pdo={}, npgo={}, npgo_final_month=date(2022, 1, 1))
    sources = dict(pdo=('index', PDO, 'toy'), npgo=('index', NPGO, 'toy'))
    schema = [tuple(col.split()) for col in exposure.FIELDS.split(',')]
    rows = exposure.rows([(stock, 2017, '1.2')], series, sources, indices_only=True)
    with duckdb.connect() as db:
        rc.materialize(db, 'exposures', schema, (dict(zip((c for c, _ in schema), row, strict=True)) for row in rows),
                       Evidence([], [], [], None, {}, {}, [], {}), {'NOAA': {'none'}, 'O3D': {'none'}}, set(), [], [], set())
        db.sql('FROM exposures ORDER BY row_id').write_parquet(str(prior/'exposures.parquet'))
    tables = index.tables_at(prior)
    old['join'], old['native_only'] = index.audit(prior, tables, domain, domain)
    package(prior, tables, old)
    refresh(prior, old)
    rc.check(prior)
    raw = scored_inputs/'toy.nc'
    with Dataset(raw, 'w') as f:
        f.license = sst.LICENSE
        for name, values in [('time', [0, 30, 61, 92, 122]), ('lat', [52, 58]), ('lon', [224, 232])]:
            f.createDimension(name, len(values))
            f.createVariable(name, 'f8', (name,))[:] = values
        f['time'].units = 'days since 2019-06-01'
        v = f.createVariable('sst', 'f8', ('time', 'lat', 'lon'))
        v.units = 'degC'
        v[:] = [[1., 2.], [3., 4.]]
    monkeypatch.setattr(sst, 'PIN', rc.sha(raw))
    return prior


def derive(prior, monkeypatch, fault=None):
    root = prior.parent
    out, raw, contract = root/'rc6', root/'toy.nc', root/'contract.json'
    old = rc.read_json(prior/'manifest.json')
    digest = rc.sha(prior/'manifest.json')
    pins = {k: old['outputs'][k] for k in ('observations.parquet', 'exposures.parquet')}
    comparison = dict(format='model-input-bundle/1', stock=sst.STOCK,
                      release=dict(manifest_sha256=digest, profile=old['profile'], tables=pins),
                      split=dict(search_train=[2017], search_validation=[], sealed_test=[]))
    if fault == 'stock':
        comparison['stock'] = 'Other stock'
    elif fault == 'format':
        comparison['format'] = 'model-input-bundle/2'
    elif fault == 'tables':
        pins['observations.parquet'] = '0'*64
    elif fault == 'missing':
        del pins['exposures.parquet']
    scored.write_json(contract, comparison)
    monkeypatch.setattr(sys, 'argv', ['release', 'rc6', str(prior), str(raw), str(contract), str(out),
                                     '--trusted-manifest-sha256', digest, '--contract-sha256', rc.sha(contract)])
    rc.main()
    return out


def test_build_and_check_rc6(rc5, monkeypatch):
    before = rc.tree(rc5)
    out = derive(rc5, monkeypatch)
    monkeypatch.setattr(sys, 'argv', ['release', 'check', str(out)])
    rc.main()
    assert rc.tree(rc5) == before
    prior, joined = (rc.read_json(p/'join.json') for p in (rc5, out))
    assert joined['matched'] == 1 and joined['complete_months'] == 5
    assert joined['indices'] == prior['indices'] and joined['legacy'] == prior['legacy']


@pytest.mark.parametrize('fault', ['stock', 'format', 'tables', 'missing'])
def test_refuse_wrong_comparison_contract(rc5, monkeypatch, fault):
    with pytest.raises(ValueError, match='comparison contract'):
        derive(rc5, monkeypatch, fault)
    assert not (rc5.parent/'rc6').exists()


def test_check_rejects_rehashed_index_loss(rc5, monkeypatch):
    out = derive(rc5, monkeypatch)
    manifest = rc.read_json(out/'manifest.json')
    # Regenerate all the internally consistent receipts after deleting one driver.
    with duckdb.connect() as db:
        db.read_parquet(str(out/'exposures.parquet')).create('exposures')
        db.sql("FROM exposures WHERE variable <> 'pdo' ORDER BY row_id").write_parquet(str(out/'exposures.parquet'))
    tables = index.tables_at(out)
    package(out, tables, manifest)
    manifest['join']['inherited'] = sst.inherited(out, tables['exposures'])
    refresh(out, manifest)
    with pytest.raises(ValueError, match='index stage-window mismatch'):
        rc.check(out)


@pytest.mark.parametrize(('fault', 'error'), [
    ('native', 'native|admission'), ('profile', 'profile'), ('inventory', 'inventory'), ('csv', 'inherited'),
    ('url', 'provenance'), ('month', 'month domain'), ('weight', 'grid weights'), ('mean', 'monthly ERSST')])
def test_refuse_rehashed_rc6(rc5, monkeypatch, fault, error):
    out = derive(rc5, monkeypatch)
    manifest = rc.read_json(out/'manifest.json')
    evidence = rc.read_json(out/'ersst.json')
    if fault == 'native':
        manifest['native_only']['rows'] += 1
    elif fault == 'profile':
        manifest.update(profile='wrong', mapping_layout=sst.PROFILE)
    elif fault == 'inventory':
        scored.write_json(out/'inventory.json', [])
        manifest['join']['inherited']['files']['inventory.json'] = rc.sha(out/'inventory.json')
    elif fault == 'csv':
        csv = out/'sdp/data/exposures.csv'
        csv.write_bytes(csv.read_bytes().replace(b'population,', b'"population",', 1))
    elif fault == 'url':
        evidence['url'] = 'other'
    elif fault == 'month':
        evidence['monthly'].pop('2019-06-01')
    elif fault == 'weight':
        evidence['cells'][0]['half'] = 0.
    elif fault == 'mean':
        evidence['monthly']['2019-06-01']['full'] = 46.
    scored.write_json(out/'ersst.json', evidence)
    refresh(out, manifest)
    with pytest.raises(ValueError, match=error):
        rc.check(out)


@pytest.mark.parametrize(('fault', 'error'), [('profile', 'expected RC5'), ('tree', 'output pin'),
                                               ('sst', 'already contains'), ('native', 'native|admission')])
def test_refuse_bad_prior_before_rename(rc5, monkeypatch, fault, error):
    old = rc.read_json(rc5/'manifest.json')
    if fault == 'profile':
        old['profile'] = 'another release'
    elif fault == 'native':
        old['native_only']['rows'] += 1
    elif fault == 'sst':
        with duckdb.connect() as db:
            db.read_parquet(str(rc5/'exposures.parquet')).create('exposures')
            db.execute("UPDATE exposures SET variable = ? WHERE variable = 'pdo'", [sst.VARIABLE])
            db.sql('FROM exposures').write_parquet(str(rc5/'exposures.parquet'))
        old['outputs']['exposures.parquet'] = rc.sha(rc5/'exposures.parquet')
    elif fault == 'tree':
        (rc5/'extra').touch()
    scored.write_json(rc5/'manifest.json', old)
    with pytest.raises(ValueError, match=error):
        derive(rc5, monkeypatch)
    assert not (rc5.parent/'rc6').exists()
