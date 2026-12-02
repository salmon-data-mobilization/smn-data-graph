"""Invented values only. Exercise the same pin, inference, packaging and join gates as a local intake."""

import csv
import json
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


@pytest.fixture
def intake(tmp_path):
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
    write_json(root / rc.PSE_DIR / 'record.json', dict(file=PSE, sha256=pse_hash, updatedon='test date', doi='test DOI', name='Test survey'))
    originals, receipt = {PSE: pse_hash}, []
    for f in (PSC, DETAIL):
        p = root / rc.PSC_FETCH / f
        write_csv(p, [dict(production_stock_code='99', production_stock_name='Test', broodyr='2016', age='42', big_bar_flag='Affected',
                           exclude_SR_modelling_spawners='Exclude', exclude_SR_modelling_recruits='Include')])
        originals[f] = rc.sha(p)
        receipt.append(dict(file=f, sha256=originals[f], pinned_sha256=originals[f], match=True))
    write_json(root / rc.PSC_FETCH / 'refetch.json', {'files': receipt})
    write_csv(psc / 'observations.csv', [d1(), d1(source_column='different', detailed_recruit_record='', value='2'),
                                         d1(stage='smolt', age='1', age_basis='years rearing in freshwater', value='',
                                            status='source NA', source_column='smolt', detailed_recruit_record='')])
    write_csv(psc / 'reference_checks.csv', [reference('exact', PSC + ':3:testcol', 37, 39),
                                            reference('failed', DETAIL + ':records 2,9:num_recruits', 101, 70)])
    cell = dict(cell_id='A:test', table_label='Table X', row_label='test row', column_label='test age', pdf_file='FMR99-test.pdf',
                pdf_page_physical='7', unit='fish', value_as_printed='8')
    write_csv(ak / 'cells.csv', [cell])
    write_csv(root / rc.READS / 'cells.csv', [cell])
    write_csv(ak / 'observations.csv', [d1(source=cell['pdf_file'], source_record='7', source_column='Table X, test row, test age',
                                         method_detail='A:test; example', age='1.2', age_basis='European F.O', value='8', detailed_recruit_record='')])
    for directory in (psc, ak):
        write_json(directory / 'manifest.json', dict(inputs=originals, outputs={p.name: rc.sha(p) for p in directory.glob('*.csv')}))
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
    write_json(root / rc.USGS_FETCH, dict(site='USGS-15300300', retrieved_at='2031-01-01', files=[dict(file=proxy_file.name,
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
    held = row_id(dict(source=PSC, source_version='synthetic edition', source_record=3, source_column='testcol'), 'observations')
    write_csv(rules / 'held_values.csv', [{'row_id': held}])
    return root


def test_build_check_and_rules(intake, tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'
    rc.build(intake, first)
    rc.build(intake, second)
    rc.check(first, second)
    assert rc.tree(first) == rc.tree(second)
    m = rc.read_json(first / 'manifest.json')
    assert m['counts']['observations']['evidence_status'] == dict(two_read_agree=1, reference_consistent=1, reproduced=1, no_value=2, single_read=1)
    assert m['counts']['exposures']['evidence_status'] == dict(two_read_agree=1, reproduced=2, no_value=1)
    assert m['counts']['observations']['per_question'] == {'q:row': 4, 'q:zero': 0, 'q:other': 0}
    assert m['outside_scope'] == ['q:other'] and ['720', 2016] in m['absent_pse_cu_years']
    obs = list(d1_join.records(first / 'observations.parquet'))
    exact, = [r for r in obs if r['evidence_status'] == 'reference_consistent']
    assert exact['contested_by'] == 'check:failed;q:row' and exact['holds'] == 'decision-5'
    assert exact['age'] == '42' and exact['age_european'] == '1.2'
    assert exact['source_flags'] == 'big_bar_flag=Affected;exclude_SR_modelling_spawners=Exclude'
    smolt, = [r for r in obs if r['stage'] == 'smolt']
    assert smolt['age_european'] is None
    estimated, = [r for r in obs if r['source_column'] == 'estimated_count']
    assert estimated['value'] is None and estimated['rights'] == 'PSE' and estimated['holds'] == 'care;no-rehost'
    assert estimated['authority'] == 'Pacific Salmon Foundation' and 'test DOI' in estimated['citation']
    exp = list(d1_join.records(first / 'exposures.parquet'))
    assert {r['assumptions'] for r in exp if r['status'] == 'proxy'} == {'A1-kvichak-iliamna-proxy'}
    pkg = read_salmon_datapackage(str(first / 'sdp'))
    for t in rc.TABLES:
        assert pkg['dictionary'].query('table_id == @t').column_name.tolist() == list(pkg['resources'][t].columns)
    assert {'q:row', 'q:zero'} == set(m['scoped_questions'])
    assert pkg['codes'].query("column_name == 'assumptions' and code_value != 'none'").code_description.unique().tolist() == ['Invented proxy caveat.']
    assert m['rights']['PSE'] in set(pkg['codes'].code_description)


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
    evidence.psc_matches = False
    assert evidence.observation(dict(psc, value=99))[0] == 'single_read'
    unrelated = dict(psc, source_record=22, detailed_recruit_record=100)
    assert evidence.observation(unrelated)[3] == set()
    agreed = References([reference('agreed', DETAIL + ':records 2,9:num_recruits', 4, 4)])
    assert agreed.assess(psc) == ([], set())


def test_two_way_join(intake, tmp_path, monkeypatch, capsys):
    a, b = tmp_path / 'table.csv', tmp_path / 'd1.csv'
    write_csv(a, [dict(population='One', brood_year=2017, age='1.1'), dict(population='Two District', brood_year=2017, age='2.1')])
    write_csv(b, [dict(stock=p, brood_year=2017, age=age, age_basis=basis) for p, age, basis in
                  [('One', '32', 'Gilbert-Rich'), ('Two River', '43', 'Gilbert-Rich'), ('Skipped', '1', 'years rearing in freshwater')]])
    monkeypatch.setattr('sys.argv', ['join', str(a), str(b)])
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
    f = rc.SourceFlags([detailed('42', 2016, 'Affected', 'Include'), detailed('52', 2016, 'NA', 'Exclude'),
                        detailed('42', 2017, 'NA', 'Include')])
    parent = dict(population='PSC:99 Test', source=PSC, brood_year=2016, stage='parent spawner', detailed_recruit_record=None)
    assert f.for_row(parent) == 'big_bar_flag=Affected;exclude_SR_modelling_spawners=Exclude'
    assert f.for_row(dict(parent, brood_year=2017)) == 'none'
    assert f.for_row(dict(parent, stage='recruit', age='52', detailed_recruit_record=3)) == 'exclude_SR_modelling_spawners=Exclude'
    with pytest.raises(ValueError, match='identity mismatch'):
        f.for_row(dict(parent, stage='recruit', age='42', detailed_recruit_record=3))


def test_pins_and_held_rows_fail_closed(intake, tmp_path):
    write_csv(intake / rc.RULES / 'held_values.csv', [{'row_id': 'nonexistent'}])
    with pytest.raises(ValueError, match='unmatched held row'):
        rc.build(intake, tmp_path / 'bad')
    (intake / rc.D1[1] / 'observations.csv').write_bytes(b'bad export')
    with pytest.raises(ValueError, match='D1 output changed'):
        rc.build(intake, tmp_path / 'bad')
    assert not (tmp_path / 'bad').exists()