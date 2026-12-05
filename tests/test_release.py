"""Invented values only. Exercise the same pin, inference, packaging and join gates as a local intake."""

import csv
import json
import subprocess
from datetime import date

import duckdb
import pytest
from metasalmonpy import read_salmon_datapackage

from cohort import d1_join, release as rc
from cohort.exposure import FIELDS as EXPOSURE_DDL
from cohort.exposure_fetch import canonical
from cohort.release_rules import (COMMON, DETAIL, PDO, PINK, PROXY, PSC, PSE, References, authority, bristol_agrees,
                                  holds_for, holds_map, parse_holds, row_id)


def write_csv(path, rows, names=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as fp:
        w = csv.DictWriter(fp, fieldnames=names or list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding='utf-8')


def d1(**kw):
    r = dict.fromkeys(rc.FIELDS, '')
    return dict(r, **dict(dict(brood_year='2016', event_year='2020', stage='recruit', estimand='test recruits',
                               age='42', age_basis='Gilbert-Rich', event_year_basis='return', value='37', unit='fish',
                               status='provisional', source=PSC, version='synthetic edition', source_record='3',
                               source_column='testcol', detailed_recruit_record='2', stock='PSC:99 Test'), **kw))


def reference(slot, locator, value, printed):
    return dict(slot=slot, source_cells=locator, psc=str(value), printed=str(printed), difference=str(value - printed),
                relative_tolerance='0.1', comparison='within tolerance' if abs(value - printed) <= printed/10 else 'outside tolerance; unresolved')


def ruling(slot, independent):
    return dict(slot=slot, independent=str(independent).lower(), reason='Invented lineage ruling')


def d2_manifest(parquet, raw_pin):
    write_json(parquet.with_name('manifest.json'), dict(outputs={parquet.name: rc.sha(parquet)},
               inputs={'pdo.dat': raw_pin}, code_commit='a' * 40))


@pytest.fixture
def intake(tmp_path, monkeypatch):
    monkeypatch.setattr(rc.exposure_usgs, 'ASSUMPTION', 'Invented proxy caveat.')
    root = tmp_path / 'intake'
    rules, ak, psc = root / rc.RULES, root / rc.D1[1], root / rc.D1[0]
    registry = dict(questions=[{'id': 'q:row'}, {'id': 'q:zero'}, {'id': 'q:other'}],
                    rights={k: 'Invented rights ' + k for k in ('PSE', 'AK', 'PSC', 'NPAFC', 'NOAA', 'USGS')})
    write_json(root / rc.REG, registry)
    write_csv(rules / 'holds_by_rights.csv', [dict(rights=k, holds='no-rehost;care' if k == 'PSE' else 'none') for k in registry['rights']])
    write_csv(rules / 'contested_scope.csv', [dict(table='observations', question_id='q:row', predicate="population IN ('PSC:99 Test', 'Two')"),
                                             dict(table='exposures', question_id='q:zero', predicate="region='elsewhere'")])
    write_csv(rules / 'assumptions.csv', [dict(id='A1-kvichak-iliamna-proxy', table='exposures', predicate="status = 'proxy'", statement='Invented proxy caveat.')])
    write_csv(root / rc.PSE_DIR / PSE, [dict(cuid='721', year='2016', cu_name_pse='Test CU', estimated_count='-989898', observed_count='37', source_id='upstream')])
    pse_hash = rc.sha(root / rc.PSE_DIR / PSE)
    write_json(root / rc.PSE_DIR / 'record.json', dict(file=PSE, sha256=pse_hash, updatedon='test edition',
               downloaded='2031-02-03', doi='test DOI', name='Test survey'))
    originals, receipt = {PSE: pse_hash}, []
    for f in (PSC, DETAIL):
        p = root / rc.PSC_FETCH / f
        if f == PSC:
            write_csv(p, [dict(testcol='12', different='8', smolt='10'), dict(testcol='37.0', different='2', smolt='NA')])
        else:
            write_csv(p, [dict(production_stock_code='99', production_stock_name='Test', broodyr='2016', age='42', big_bar_flag='Affected',
                               exclude_SR_modelling_spawners='Exclude: missing counts', exclude_SR_modelling_recruits='Include')])
        originals[f] = rc.sha(p)
        receipt.append(dict(file=f, sha256=originals[f], pinned_sha256=originals[f], match=True))
    write_json(root / rc.PSC_FETCH / 'refetch.json', {'files': receipt})
    write_csv(psc / 'observations.csv', [d1(), d1(source_column='different', detailed_recruit_record='', value='2'),
                                         d1(stage='smolt', age='1', age_basis='years rearing in freshwater', value='',
                                            status='source NA', source_column='smolt', detailed_recruit_record='')])
    write_csv(psc / 'reference_checks.csv', [reference('exact', PSC + ':3:testcol', 37, 39),
                                            reference('failed', DETAIL + ':records 2,9:num_recruits', 101, 70)])
    write_csv(rules / 'reference_independence.csv', [ruling('exact', True), ruling('failed', True)])
    cell = dict(cell_id='A:test', table_label='Table X', row_label='test row', column_label='test age', pdf_file='FMR99-test.pdf',
                pdf_page_physical='7', unit='fish', value_as_printed='8')
    write_csv(ak / 'cells.csv', [cell])
    write_csv(root / rc.READS / 'cells.csv', [cell])
    write_csv(ak / 'observations.csv', [d1(source=cell['pdf_file'], source_record='7', source_column='Table X, test row, test age',
                                         method_detail='A:test; example', age='1.2', age_basis='European F.O', value='8', detailed_recruit_record='')])
    for directory in (psc, ak):
        write_json(directory / 'manifest.json', dict(inputs=originals, outputs={p.name: rc.sha(p) for p in directory.glob('*.csv')}))
    monkeypatch.setattr(rc.policy, 'LEGACY_D1', {rc.sha(d / 'observations.csv') for d in (psc, ak)})
    write_csv(root / rc.PINK_JOIN, [dict(cell_id='TR17-article:2:2020:Total/Pink', builder_token='40', reader_token='40', agree='True')])
    fetched = root / rc.FETCH / 'pdo.dat'
    fetched.parent.mkdir(parents=True)
    fetched.write_bytes(b'invented series')
    digest = rc.sha(fetched)
    write_json(fetched.parent / 'manifest.json', {'pdo.dat': dict(group='pdo', sha256=digest, canonical_sha256=digest,
                                                                   retrieved='2031-01-03', dropped_root_fields=[], bytes=fetched.stat().st_size)})
    proxy_file = root / rc.RULES / 'raw-usgs' / 'response.json'
    write_json(proxy_file, {'synthetic': True})
    pin = rc.sha(proxy_file)
    canon = canonical(proxy_file.read_bytes(), ['timeStamp'])
    write_json(proxy_file.parent / 'manifest.json', {proxy_file.name: dict(sha256=pin, canonical_sha256=canon, retrieved='2031-01-01')})
    write_json(root / rc.USGS_FETCH, dict(site='USGS-15300300', retrieved_at='2031-01-01', value_check={'match': True}, files=[dict(file=proxy_file.name,
               parameter='00060', statistic='00003', sha256_original=pin, sha256_canonical=canon, refetch_sha256_canonical=canon, match=True)]))
    parquet = root / rc.D2
    parquet.parent.mkdir(parents=True)
    with duckdb.connect() as db:
        db.execute('CREATE TABLE x (' + EXPOSURE_DDL + ')')
        for source, variable, value, version, status in [
            (PDO, 'pdo', 0, 'sha256:' + digest, 'covered'), (PINK, 'pink_abundance', 40, 'synthetic edition', 'covered'),
            (PROXY, 'flow', 7, '2031-01-01', 'proxy'), (PROXY, 'water_temperature', None, '2031-01-01', 'proxy')]:
            db.execute('INSERT INTO x (population,brood_year,age,stage,statistic,region,source,variable,value,source_version,status,window_end) '
                       "VALUES ('PSC:99 Test',2016,'1.2','ocean_winter','max','test',?,?,?,?,?,?)", [source, variable, value, version, status, date(2020, 3, 1)])
        db.table('x').write_parquet(str(parquet))
    d2_manifest(parquet, digest)
    held = row_id(dict(source=PSC, source_version='synthetic edition', source_record=3, source_column='testcol'), 'observations')
    write_csv(rules / 'held_values.csv', [{'row_id': held}])
    return root


def test_assumption_drift_fails_closed(intake, tmp_path, monkeypatch):
    monkeypatch.setattr(rc.exposure_usgs, 'ASSUMPTION', 'Different invented statement.')
    with pytest.raises(ValueError, match='A1 differs'):
        rc.build(intake, tmp_path / 'release')
    assert not (tmp_path / 'release').exists()


def test_rc2_cli_requires_pse_refetch(intake, tmp_path, monkeypatch):
    monkeypatch.setattr('sys.argv', ['release', 'build', str(intake), str(tmp_path / 'out'), '--rc2'])
    with pytest.raises(ValueError, match='requires a PSE re-fetch'):
        rc.main()
    assert not (tmp_path / 'out').exists()


def test_csv_side_a1_must_match(intake, tmp_path):
    p = intake / rc.RULES / 'assumptions.csv'
    rows = list(d1_join.records(p))
    next(r for r in rows if r['id'] == 'A1-kvichak-iliamna-proxy')['statement'] = 'Another invented statement.'
    write_csv(p, rows)
    with pytest.raises(ValueError, match='A1 differs'):
        rc.build(intake, tmp_path / 'out')
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('change,match,expected', [({}, True, 'reproduced'),
    ({'source_id': 'revised'}, False, 'reproduced'), ({'observed_count': '38'}, False, 'single_read'),
    ({'year': '2014'}, False, 'single_read'), ({'observed_count': '38'}, True, 'inconsistent')])
def test_alternate_inputs_and_keyed_refetch(intake, tmp_path, change, match, expected):
    import shutil

    for old, new in [(rc.D1[0], 'wide'), (rc.D1[1], 'ak'), (rc.RULES, 'rules'), (rc.PSC_FETCH, 'psc')]:
        shutil.copytree(intake / old, intake / new)
    cfg = rc.Inputs(('wide', 'ak'), 'rules', 'psc', 'fresh')
    meta = rc.read_json(intake / rc.PSE_DIR / 'record.json')
    meta['datasetid'] = 1
    write_json(intake / rc.PSE_DIR / 'record.json', meta)
    p = intake / 'fresh' / PSE
    original, = d1_join.records(intake / rc.PSE_DIR / PSE)
    write_csv(p, [dict(original, **change)])
    assert (rc.sha(p) == meta['sha256']) == (not change)
    write_json(p.with_name('refetch.json'), dict(sha256=rc.sha(p), pinned_sha256=meta['sha256'], match=match,
               publisher_citation='Invented publisher, test DOI', retrieved_at='2031-05-01'))
    out = tmp_path / expected
    if expected == 'inconsistent':
        with pytest.raises(ValueError, match='inconsistent PSE receipt'):
            rc.build(intake, out, cfg=cfg, rc2=True)
        assert not out.exists()
        return
    rc.build(intake, out, cfg=cfg, rc2=True)
    row, = (r for r in d1_join.records(out / 'observations.parquet') if r['source_column'] == 'observed_count')
    assert row['evidence_status'] == expected and 'Invented publisher' in row['citation']
    assert meta['sha256'] in row['evidence_basis'] and rc.sha(p) in row['evidence_basis']
    if 'year' in change:
        assert 're-fetch value None' in row['evidence_basis']


def test_scoped_join_preserves_only_out_of_scope_d1():
    names = ['population', 'brood_year', 'age', 'age_basis']
    def table(years):
        return (names, (), [('Invented', y, '1.2', 'European F.O') for y in years])
    tables = dict(observations=table([2010, 2018]), exposures=table([2018]))
    assert rc.join_report(tables, (2015, 2019))['d1_paths_outside_scope'] == 1
    with pytest.raises(ValueError, match='outside declared'):
        rc.join_report(dict(tables, exposures=table([2010, 2018])), (2015, 2019))
    with pytest.raises(ValueError, match='join mismatch'):
        rc.join_report(dict(tables, observations=table([2010, 2017, 2018])), (2015, 2019))


def test_build_check_and_rules(intake, tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'
    rc.build(intake, first)
    rc.build(intake, second)
    rc.check(first, second)
    assert rc.tree(first) == rc.tree(second)
    m = rc.read_json(first / 'manifest.json')
    assert m['code_commit'] == subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    assert m['usgs_refetch'] == 'match'
    for pin in [f'{rc.RULES}/d2/manifest.json', f'{rc.RULES}/reference_independence.csv']:
        assert m['inputs'][pin] == rc.sha(intake / pin)
    assert m['counts']['observations']['evidence_status'] == dict(two_read_agree=1, reference_consistent=1, reproduced=1, no_value=2, single_read=1)
    assert m['counts']['exposures']['evidence_status'] == dict(two_read_agree=1, reproduced=2, no_value=1)
    assert m['counts']['observations']['per_question'] == {'q:row': 4, 'q:zero': 0, 'q:other': 0}
    assert m['outside_scope'] == ['q:other'] and ['720', 2016] in m['absent_pse_cu_years']
    obs = list(d1_join.records(first / 'observations.parquet'))
    exact, = [r for r in obs if r['evidence_status'] == 'reference_consistent']
    assert exact['contested_by'] == 'check:failed;q:row' and exact['holds'] == 'decision-5'
    assert exact['age'] == '42' and exact['age_european'] == '1.2'
    assert exact['source_flags'] == 'big_bar_flag=Affected;exclude_SR_modelling_spawners=Exclude: missing counts'
    smolt, = [r for r in obs if r['stage'] == 'smolt']
    assert smolt['age_european'] is None
    estimated, = [r for r in obs if r['source_column'] == 'estimated_count']
    assert estimated['value'] is None and estimated['rights'] == 'PSE' and estimated['holds'] == 'care;no-rehost'
    assert estimated['authority'] == 'Pacific Salmon Foundation' and 'test DOI' in estimated['citation']
    for r in obs:
        if r['source'] == PSE:
            assert r['source_status'] is None and 'downloaded 2031-02-03' in r['citation']
    exp = list(d1_join.records(first / 'exposures.parquet'))
    assert {r['assumptions'] for r in exp if r['status'] == 'proxy'} == {'A1-kvichak-iliamna-proxy'}
    pkg = read_salmon_datapackage(str(first / 'sdp'))
    for t in rc.TABLES:
        assert pkg['dictionary'].query('table_id == @t').column_name.tolist() == list(pkg['resources'][t].columns)
    assert {'q:row', 'q:zero'} == set(m['scoped_questions'])
    assert pkg['codes'].query("column_name == 'assumptions' and code_value != 'none'").code_description.unique().tolist() == ['Invented proxy caveat.']
    assert m['rights']['PSE'] in set(pkg['codes'].code_description)
    big_bar, = pkg['codes'].query("column_name == 'source_flags' and code_value == 'big_bar_flag=Affected'").code_description
    assert 'at least one return of this brood' in big_bar


def test_weaker_evidence_on_changed_witness(intake):
    evidence = rc.evidence_inputs(intake, rc.inventory(intake, rc.D2))
    exp = list(d1_join.records(intake / rc.D2))
    for field, value in [('source_version', 'changed pin'), ('source_version', None)]:
        assert evidence.exposure(dict(exp[0], **{field: value}))[0] == 'single_read'
    assert evidence.exposure(dict(exp[1], value=41))[0] == 'single_read'
    evidence.pink[next(iter(evidence.pink))]['agree'] = 'False'
    assert evidence.exposure(exp[1])[0] == 'single_read'
    evidence.proxy['files'][0]['match'] = False
    assert evidence.exposure(exp[2])[0] == 'single_read'
    evidence.proxy = None
    assert evidence.exposure(exp[2])[0] == 'single_read'
    row = list(rc.d1_rows(intake))[-1]
    assert bristol_agrees(row, evidence.cells, {}) is None
    assert bristol_agrees(dict(row, value=3), evidence.cells, evidence.reads) is None
    evidence.reads['A:test']['pdf_page_physical'] = '8'
    assert evidence.observation(row)[0] == 'single_read'
    psc = next(rc.d1_rows(intake))
    unrelated = dict(psc, source_record=22, detailed_recruit_record=100)
    assert evidence.observation(unrelated)[3] == set()
    agreed = References([reference('agreed', DETAIL + ':records 2,9:num_recruits', 4, 4)], [ruling('agreed', True)])
    assert agreed.assess(psc) == ([], [], set())


def test_changed_psc_value_alone_loses_reproduction(intake):
    evidence = rc.evidence_inputs(intake, rc.inventory(intake, rc.D2))
    row = list(rc.d1_rows(intake))[1]  # no reference check can promote this cell
    assert evidence.observation(row)[0] == 'reproduced'
    assert evidence.observation(dict(row, value=99))[0] == 'single_read'
    assert evidence.observation(dict(row, source_record=2))[0] == 'single_read'
    assert evidence.observation(dict(row, source_column='not_a_column'))[0] == 'single_read'


def test_changed_psc_receipt_alone_loses_reproduction(intake):
    # Same numeric tokens, different byte edition. Leave the intake observation unchanged.
    path = intake / rc.PSC_FETCH / PSC
    path.write_bytes(path.read_bytes().replace(b'37.0,', b'37.00,'))
    receipt = path.with_name('refetch.json')
    data = rc.read_json(receipt)
    next(r for r in data['files'] if r['file'] == PSC).update(match=False, sha256=rc.sha(path))
    write_json(receipt, data)
    evidence = rc.evidence_inputs(intake, rc.inventory(intake, rc.D2))
    assert evidence.observation(list(rc.d1_rows(intake))[1])[0] == 'single_read'


def test_dependent_reference_records_agreement_without_promoting(intake, tmp_path):
    write_csv(intake / rc.RULES / 'reference_independence.csv', [ruling('exact', False), ruling('failed', True)])
    rc.build(intake, tmp_path / 'out')
    exact, = (r for r in d1_join.records(tmp_path / 'out/observations.parquet') if r['source_column'] == 'testcol')
    assert exact['evidence_status'] == 'reproduced'
    assert exact['evidence_basis'] == f'psc-refetch/refetch.json {PSC}, record 3, testcol; consistent with dependent reference exact'


def test_missing_independence_ruling_fails_even_for_disagreement(intake, tmp_path):
    write_csv(intake / rc.RULES / 'reference_independence.csv', [ruling('exact', True)])
    with pytest.raises(ValueError, match='missing reference independence ruling: failed'):
        rc.build(intake, tmp_path / 'out')


def test_pink_missing_year_cites_absence(intake):
    evidence = rc.evidence_inputs(intake, rc.inventory(intake, rc.D2))
    pink = next(r for r in d1_join.records(intake / rc.D2) if r['source'] == PINK)
    status, _, citation, _ = evidence.exposure(dict(pink, value=None, window_end=date(2025, 3, 1)))
    assert status == 'no_value' and 'Table 1 prints no row for 2025' in citation


@pytest.mark.parametrize('change', ['value_check', 'file'])
def test_proxy_receipt_mismatch_reaches_manifest_and_row(intake, tmp_path, change):
    path = intake / rc.USGS_FETCH
    data = rc.read_json(path)
    (data['value_check'] if change == 'value_check' else data['files'][0])['match'] = False
    write_json(path, data)
    rc.build(intake, tmp_path / 'out')
    assert rc.read_json(tmp_path / 'out/manifest.json')['usgs_refetch'] == 'mismatch'
    flow, = (r for r in d1_join.records(tmp_path / 'out/exposures.parquet') if r['variable'] == 'flow')
    assert flow['evidence_status'] == 'single_read'


def test_two_way_join(intake, tmp_path, monkeypatch, capsys):
    a, b = tmp_path / 'table.csv', tmp_path / 'observations.csv'
    write_csv(a, [dict(population='One', brood_year=2017, age='1.1'), dict(population='Two District', brood_year=2017, age='2.1')])
    write_csv(b, [dict(stock=p, brood_year=2017, age=age, age_basis=basis) for p, age, basis in
                  [('One', '32', 'Gilbert-Rich'), ('Two River', '43', 'Gilbert-Rich'), ('Skipped', '1', 'years rearing in freshwater')]])
    monkeypatch.setattr('sys.argv', ['join', str(a), str(b)])
    monkeypatch.setattr(rc.policy, 'LEGACY_D1', {rc.sha(b)})
    assert d1_join.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report['only_table'] == [['Two District', 2017, '2.1']] and report['only_d1'] == [['Two River', 2017, '2.1']]
    allow = tmp_path / 'allow.csv'
    def item(side, key):
        return dict(side=side, population=key[0], brood_year=key[1], age=key[2])
    both = [item(side, report[side][0]) for side in ('only_d1', 'only_table')]
    write_csv(allow, both[:1])
    monkeypatch.setattr('sys.argv', ['join', str(a), str(b), '--allow', str(allow)])
    assert d1_join.main() == 1
    write_csv(allow, both)
    assert d1_join.main() == 0


@pytest.mark.parametrize('change,message', [('question_id', 'unknown table or question'), ('predicate', 'predicate')])
def test_invalid_scope(intake, tmp_path, change, message):
    path = intake / rc.RULES / 'contested_scope.csv'
    rows = list(d1_join.records(path))
    rows[0][change] = 'unregistered'
    write_csv(path, rows)
    with pytest.raises(ValueError, match=message):
        rc.build(intake, tmp_path / 'bad')
    assert not (tmp_path / 'bad').exists()


def test_partial_value_and_coverage_survive_release(intake, tmp_path):
    source = intake / rc.D2
    with duckdb.connect() as db:
        db.read_parquet(str(source)).create('x')
        db.execute("UPDATE x SET status='partial', value=0.25, coverage_fraction=0.125, n_obs=1 WHERE variable='pdo'")
        db.table('x').write_parquet(str(source))
    with pytest.raises(ValueError, match='D2 output pin mismatch'):
        rc.build(intake, tmp_path / 'out')
    assert not (tmp_path / 'out').exists()
    d2_manifest(source, rc.sha(intake / rc.FETCH / 'pdo.dat'))
    rc.build(intake, tmp_path / 'out')
    partial, = [r for r in d1_join.records(tmp_path / 'out/exposures.parquet') if r['status'] == 'partial']
    assert (partial['value'], partial['coverage_fraction'], partial['n_obs'], partial['evidence_status']) == (0.25, 0.125, 1, 'reproduced')


def test_authorities_and_holds():
    for src, key in [('FMR-test.pdf', 'AK'), (PROXY, 'USGS'), (PINK, 'NPAFC'), (PDO, 'NOAA'), (PSE, 'PSE'), (PSC, 'PSC'),
                     ('HYDAT 08MA002 hydrometric-daily-mean', 'ECCC'), ('ncdcOisst21Agg_LonPM180', 'NOAA'),
                     ('IYS Integrated CTD', 'IYS'), ('USGS daily values', 'USGS'), ('NPGO monthly', 'O3D')]:
        assert authority(src)[1] == key
    with pytest.raises(ValueError, match='unknown source'):
        authority('FMRish.unknown')
    with pytest.raises(ValueError, match='unknown rights key'):
        holds_map([{'rights': 'new', 'holds': 'none'}], {})
    with pytest.raises(ValueError, match='unmapped rights'):
        holds_for('new', {}, False)
    for h in ('CARE', '', 'none;care'):
        with pytest.raises(ValueError, match='invalid holds'):
            parse_holds(h)


def test_invalid_output_and_vocab(intake, tmp_path):
    rc.build(intake, tmp_path / 'out')
    m = rc.read_json(tmp_path / 'out/manifest.json')
    with duckdb.connect() as db:
        for table in rc.TABLES:
            db.read_parquet(str(tmp_path / 'out' / f'{table}.parquet')).create(table)
        for col, val, msg in [('authority', None, 'null/empty'), ('rights', 'unknown', 'unknown status or rights'),
                              ('evidence_status', 'validated', 'unknown status or rights'), ('assumptions', 'new', 'unknown/noncanonical')]:
            db.execute('BEGIN')
            db.execute(f'UPDATE observations SET {col}=?', [val])
            with pytest.raises(ValueError, match=msg):
                rc.counts(db, m['questions'], m['rights'], m['assumptions'])
            db.execute('ROLLBACK')
        db.execute('INSERT INTO observations SELECT * FROM observations LIMIT 1')
        with pytest.raises(ValueError, match='duplicate row ID'):
            rc.counts(db, m['questions'], m['rights'], m['assumptions'])
    assert tuple(r for r in m['keys']['observations']) == rc.D1_KEY and COMMON[-1] == 'assumptions'


def test_parent_flags_use_all_and_only_same_brood_records():
    def detailed(age, brood, bar, exclude):
        return dict(age=age, broodyr=brood, production_stock_code='99', production_stock_name='Test',
                    big_bar_flag=bar, exclude_SR_modelling_spawners=exclude, exclude_SR_modelling_recruits='Include')
    excluded = 'Excluded: uncertain estimate; survey incomplete'
    f = rc.SourceFlags([detailed('42', 2016, 'Affected', 'Include'), detailed('52', 2016, 'NA', excluded),
                        detailed('42', 2017, 'NA', 'NA')])
    parent = dict(population='PSC:99 Test', source=PSC, brood_year=2016, stage='parent spawner', detailed_recruit_record=None)
    assert f.for_row(parent) == 'big_bar_flag=Affected;exclude_SR_modelling_spawners=' + excluded
    assert f.for_row(dict(parent, brood_year=2017)) == 'none'
    assert f.for_row(dict(parent, stage='recruit', age='52', detailed_recruit_record=3)) == 'exclude_SR_modelling_spawners=' + excluded
    with pytest.raises(ValueError, match='identity mismatch'):
        f.for_row(dict(parent, stage='recruit', age='42', detailed_recruit_record=3))
    for field in ('exclude_SR_modelling_spawners', 'exclude_SR_modelling_recruits'):
        row = detailed('42', 2016, 'NA', 'NA')
        with pytest.raises(ValueError, match=f'unexpected {field}'):
            rc.SourceFlags([dict(row, **{field: 'unclear'})])
        assert rc.SourceFlags([dict(row, **{field: excluded})]).for_row(parent) == field + '=' + excluded
        included = 'Include: in-season data. Good sample sizes'
        assert rc.SourceFlags([dict(row, **{field: included})]).for_row(parent) == 'none'
        for malformed in ('Included', 'include', ' Include', 'Include:', 'Include: ', 'Include: reason ', 'Exclud', 'Excluded:',
                          'Exclude: survey\nincomplete'):
            with pytest.raises(ValueError, match=f'unexpected {field}'):
                rc.SourceFlags([dict(row, **{field: malformed})])
        exclude = 'Exclude: survey incomplete'
        assert rc.SourceFlags([dict(row, **{field: exclude})]).for_row(parent) == field + '=' + exclude


def test_unparsable_assumption_predicate_fails_build(intake, tmp_path):
    path = intake / rc.RULES / 'assumptions.csv'
    row, = d1_join.records(path)
    write_csv(path, [dict(row, predicate="status = 'proxy' AND (")])
    with pytest.raises(duckdb.ParserException):
        rc.build(intake, tmp_path / 'bad')
    assert not (tmp_path / 'bad').exists()


def test_pins_and_held_rows_fail_closed(intake, tmp_path):
    write_csv(intake / rc.RULES / 'held_values.csv', [{'row_id': 'nonexistent'}])
    with pytest.raises(ValueError, match='unmatched held row'):
        rc.build(intake, tmp_path / 'bad')
    (intake / rc.D1[1] / 'observations.csv').write_bytes(b'bad export')
    with pytest.raises(ValueError, match='D1 output changed'):
        rc.build(intake, tmp_path / 'bad')
    assert not (tmp_path / 'bad').exists()