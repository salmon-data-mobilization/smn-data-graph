import csv
import json

import pytest

from cohort import oracle, recipe
from cohort.oracle_score import score
from test_recipe import invented, replace_rows


def sample(tmp):
    conf = invented(tmp); conf['row_set'] = 'summary'; conf['censor']['years'] = []
    conf['measure'][-1]['compare'] = 'exact token'; conf['measure'][0]['pending'] = ['unresolved']
    conf['added_broods'] = dict(through=2001,pending=['omitted'],source='detail'); conf['expect']['added_years']=[2001]
    for m in conf['measure']: m['added_column'] = m.get('witness',m['column'])
    rows = [dict(v,total_broodyr_spawners='0', stock_broodyr_age='_'.join([v['production_stock_name'],v['broodyr'],v['age']]))
            for _,v in recipe.records(tmp/'detail.csv')]
    rows[0]['num_recruits']='12.00'; rows[1]['dataset_version']=''; replace_rows(tmp,conf,'detail',rows)
    spec = dict(edition=conf['edition'],sources=conf['sources'],ages=conf['ages'],through=2001,flags=conf['flags'],
                brood_columns=['total_broodyr_spawners'],pending={'P1':'unresolved','P6':'omitted'},facts={'brood_groups':2},
                recruit=dict(stage='recruit',estimand='returning recruits',basis='return',age_basis='Gilbert-Rich'),
                stocks={'88':dict(name='Invented',summary_years=[2000],added_years=[2001],censor={'2000':'R','2001':'N'},
                                  columns={'total_broodyr_spawners':dict(pending=['P1'],stage='parent spawner',estimand='total spawners',basis='spawning',offset=0)})})
    path = tmp/'spec.json'; oracle.dump(path,spec)
    d1 = tmp/'d1'; d1.mkdir(); obs,pros,*_ = recipe.extract(conf,tmp)
    with (d1/'observations.csv').open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f, fieldnames=obs[0]); w.writeheader(); w.writerows(obs)
    oracle.write_lines(d1/'evidence.jsonl',(dict(stock=r['stock'],year=r['brood_year'],column=r['source_column'],age=r['age'],**p)
                                           for r,p in zip(obs,pros,strict=True)))
    return path,conf,d1


def test_build_score_and_corruption(tmp_path):
    path,_,d1 = sample(tmp_path); first=tmp_path/'first'; second=tmp_path/'second'
    oracle.build(path,tmp_path,first); oracle.build(path,tmp_path,second)
    assert {p.name:p.read_bytes() for p in first.iterdir()} == {p.name:p.read_bytes() for p in second.iterdir()}
    def run(): return score(path,first,'88',d1)
    assert not run()['failures']
    row = next(v for v in run()['slots'] if v['table']=='absent_recruit'); assert row['pending']==['P6'] and row['status']=='censored' and row['censor_reason']=='N'
    assert not any(v['table']=='absent_recruit' for v in run()['cells'])
    ev = d1/'evidence.jsonl'; data = list(oracle.lines(ev)); data[0]['pending']=[]; data[0]['flags']['brood'][0]['record'] = -1
    ev.write_text(''.join(json.dumps(v)+'\n' for v in data),encoding='utf-8')
    csvfile = d1/'observations.csv'; rows = [r for _,r in recipe.records(csvfile)]
    rows[0]['value']='9'; rows[1]['value']='12'; del rows[-1]; rows.append(dict(rows[0],age='extra'))
    with csvfile.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f, fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
    failures = run()['failures']
    assert {f['class'] for f in failures} == {'format differs','number differs','state differs','row missing','row extra'}
    assert {'pending','flags','joined records/tokens'} <= {f['field'] for f in failures}


@pytest.mark.parametrize('mutation,error', [('duplicate','duplicate detail key'),('brood','conflicting tokens'),
                                          ('return','conflicting tokens'),('numeric','invalid numeric token'),
                                          ('edition','edition placement'),('count','target fact')])
def test_inventory_refusals(tmp_path,mutation,error):
    path,conf,_ = sample(tmp_path); rows = [r for _,r in recipe.records(tmp_path/'detail.csv')]
    if mutation=='duplicate': rows.append(rows[-1])
    if mutation in ('brood','return'):
        year = 2001 if mutation=='brood' else 1999
        rows.append(dict(rows[-1],age='52',broodyr=str(year),returnyr=str(year+5),stock_broodyr_age=f'Invented_{year}_52',
                         total_broodyr_spawners='9',event='conflict'))
    if mutation=='numeric': rows[-1]['num_recruits']='-1'
    if mutation=='edition': rows[-1]['dataset_version']='again'
    replace_rows(tmp_path,conf,'detail',rows); spec=json.loads(path.read_bytes()); spec['sources']=conf['sources']
    if mutation=='count': spec['facts']['brood_groups']+=1
    oracle.dump(path,spec)
    with pytest.raises(ValueError, match=error): oracle.build(path,tmp_path,tmp_path/'oracle')


def test_exact_decimal_format_rule():
    assert oracle.comparison('123.49','123',brood=True)=='rounded'
    assert oracle.comparison('123.49','123',brood=False)=='number differs'
    assert oracle.comparison('123.0','123',brood=True)=='format differs'


def test_slot_fields_and_evidence_order(tmp_path):
    path,_,d1 = sample(tmp_path); inventory = tmp_path/'oracle'; oracle.build(path,tmp_path,inventory)
    csvfile = d1/'observations.csv'; rows = [r for _,r in recipe.records(csvfile)]
    rows[0]['source_column']='wrong'; rows[1]['event_year_basis']='wrong'; rows[2]['estimand']='unexpected measure'
    with csvfile.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
    proof = d1/'evidence.jsonl'; data = list(oracle.lines(proof)); data[3]['pending'].reverse()
    proof.write_text(''.join(json.dumps(v)+'\n' for v in data),encoding='utf-8')
    failures=score(path,inventory,'88',d1)['failures']
    assert {'source_column','event_year_basis','pending'} <= {f['field'] for f in failures}
    assert {'row missing','row extra'} <= {f['class'] for f in failures}