import copy
import csv
import json

import pytest

from cohort import recipe


def invented(root):
    r=recipe.load(recipe.DEFAULT)
    r.pop('added_broods',None); r['expect'].pop('added_years',None)
    for m in r['measure']: m.pop('added_column',None)
    r['expect'].pop('censored_years',None); r['expect']['locators']=['summary:total_broodyr_spawners','detail:num_recruits']
    r.update(edition='test',row_set='detail',ages=['31','52'])
    r['identity'].update(code='88',name='Invented')
    r['flags']={'brood':['channel'],'return':['event']}
    r['censor']['years']=[2000]; r['sources']={k:r['sources'][k] for k in ('summary','detail')}; r['checks']=[]
    r['measure']=[r['measure'][0],dict(r['measure'][-1],compare='decimal')]
    r['expect'].update(stages=['parent spawner','recruit'])
    base=dict(dataset_version='test',production_stock_code='88',production_stock_name='Invented')
    s=dict(base,broodyr=2000,total_broodyr_spawners='0',recruits_age31='12.00',recruits_age52='NA')
    d=dict(base,broodyr=2000,age='31',returnyr=2003,num_recruits='12',run_size_type='fixture',age_comp_method='test',channel='alpha',event='beta')
    for name,rows in [('summary',[s]),('detail',[d,dict(d,broodyr=2001,returnyr=2004,num_recruits='')])]:
        p=root/(name+'.csv'); r['sources'][name]['path']=p.name
        with p.open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
        r['sources'][name]['sha256']=recipe.digest(p)
    return r


def replace_rows(root, conf, source, rows):
    path = root / conf['sources'][source]['path']
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader(); writer.writerows(rows)
    conf['sources'][source]['sha256'] = recipe.digest(path)


@pytest.mark.parametrize('table', ['identity','sources.summary','sources.detail','sources.note','censor','expect'])
def test_closed_keys(tmp_path, table):
    r = invented(tmp_path)
    r['sources']['note'] = dict(r['sources']['summary']); del r['sources']['note']['key']
    dest = r
    for part in table.split('.'):
        dest = dest[part]
    dest['typo'] = True
    with pytest.raises(ValueError, match='unknown .* key'):
        recipe.extract(r, tmp_path)


@pytest.mark.parametrize('source', ['summary','detail'])
def test_undeclared_recruit_age(tmp_path, source):
    r = invented(tmp_path)
    rows = [v for _,v in recipe.records(tmp_path/(source+'.csv'))]
    if source == 'summary':
        rows[0]['recruits_age61'] = '0'
    else:
        rows[-1].update(age='61', returnyr=str(int(rows[-1]['broodyr'])+6), num_recruits='NA')
    replace_rows(tmp_path, r, source, rows)
    with pytest.raises(ValueError, match='undeclared'):
        recipe.extract(r, tmp_path)


def test_added_broods_reject_unknown_key(tmp_path):
    r = invented(tmp_path); r['row_set'] = 'summary'
    r['added_broods'] = dict(source='detail', through=1999, pending=['selection unknown'], typo=True)
    r['expect']['added_years'] = []
    for m in r['measure']: m['added_column'] = m.get('witness',m['column'])
    with pytest.raises(ValueError, match='invalid added brood rule'):
        recipe.validate(r)


def test_added_broods_are_labelled_not_backfilled(tmp_path):
    r = invented(tmp_path); r.update(row_set='summary', ages=['31','52','61','71'])
    s, = [v for _,v in recipe.records(tmp_path/'summary.csv')]
    replace_rows(tmp_path, r, 'summary', [dict(s, recruits_age61='', recruits_age71='NA')])
    d, a = [dict(v,total_broodyr_spawners='55') for _,v in recipe.records(tmp_path/'detail.csv')]
    rows = [d, dict(a,num_recruits='1.20'), dict(a,age='52',returnyr='2006',num_recruits='NA'),
            dict(a,age='61',returnyr='2007',num_recruits='0'), dict(a,broodyr='2090',returnyr='2093')]
    replace_rows(tmp_path, r, 'detail', rows)
    before = json.dumps(recipe.extract(r,tmp_path)[:2]).encode()
    r['added_broods'] = dict(source='detail', through=1999, pending=['selection unknown'])
    for m in r['measure']: m['added_column'] = m.get('witness',m['column'])
    r['expect']['added_years'] = []
    assert json.dumps(recipe.extract(r,tmp_path)[:2]).encode() == before
    r['added_broods']['through'] = 2001; r['expect']['added_years'] = [2001]
    for bad in ('blank', 'missing'):
        rule = copy.deepcopy(r)
        if bad == 'blank': rule['measure'][0]['added_column'] = 'unknown'
        else: del rule['measure'][0]['added_column']
        with pytest.raises(ValueError, match='added .*column'): recipe.extract(rule,tmp_path,selected=[2000])
    obs, evidence, _, _, years = recipe.extract(r,tmp_path)
    assert years == [2000,2001] and json.dumps([obs[:5],evidence[:5]]).encode() == before
    assert [r['value'] for r in obs[5:]] == ['55','1.20','','0','']
    assert [p['state'] for p in evidence[5:]] == ['value','value','NA','value','absent']
    assert [r['source_record'] for r in obs[5:]] == [3,3,4,5,'']
    assert all(r['source']=='detail.csv' for r in obs[5:]) and evidence[5]['records']==[3,4,5]
    assert all(p['added_brood'] and p['censored'] and 'selection unknown' in p['pending'] for p in evidence[5:])
    for key, value in [('through',None),('pending',None),('pending',[]),('pending',[' '])]:
        rule = copy.deepcopy(r)
        if value is None: del rule['added_broods'][key]
        else: rule['added_broods'][key] = value
        with pytest.raises(ValueError, match='added brood'): recipe.extract(rule,tmp_path)
    r['expect']['added_years'] = []
    with pytest.raises(ValueError, match='unexpected added years'): recipe.extract(r,tmp_path)
    r['expect']['added_years'] = [2001]; rows[2]['total_broodyr_spawners'] = '55.0'
    replace_rows(tmp_path, r, 'detail', rows)
    with pytest.raises(ValueError, match='ambiguous repeated measure'): recipe.extract(r,tmp_path)


def test_authority_grain_and_states(tmp_path):
    r=invented(tmp_path); obs,proof,*_=recipe.extract(r,tmp_path)
    assert [v['state'] for v in proof]==['value','value','NA','absent','absent','absent']
    assert [v['value'] for v in obs[:2]]==['0','12.00']
    assert all(v['censored'] for v in proof)
    assert proof[0]['flags']['return']==[] and proof[1]['flags']['return']==[{'record':2,'event':'beta'}]
    assert proof[3]['flags']['brood']==[{'record':3,'channel':'alpha'}]
    m=r['measure'][-1]; m.pop('witness'); m.pop('compare'); m.update(source='detail',column='num_recruits')
    obs,proof,*_=recipe.extract(r,tmp_path)
    assert obs[1]['value']=='12' and proof[4]['state']=='empty' and proof[5]['state']=='absent'
    r['row_set']='summary'; assert len(recipe.extract(r,tmp_path)[0])==3


def test_recipe_refuses_unruled_changes(tmp_path):
    r=invented(tmp_path)
    for mutate in (lambda v:v['sources']['summary'].update(sha256='0'*64),lambda v:v['identity'].update(name='Other'),
                   lambda v:v['measure'][-1].update(compare='exact token'),lambda v:v['flags']['return'].append('channel')):
        v=copy.deepcopy(r); mutate(v)
        with pytest.raises(ValueError): recipe.extract(v,tmp_path)


def test_detail_brood_without_age_is_not_a_return(tmp_path):
    """A detail-defined brood may have parent evidence before any aged returns."""
    conf = invented(tmp_path)
    path = tmp_path / 'detail.csv'
    with path.open(encoding='utf-8', newline='') as f:
        sample = next(csv.DictReader(f))
    parent = dict(sample, broodyr='2088', age='NA', returnyr='NA', num_recruits='NA', channel='juvenile survey')

    def replace_detail(row):
        with path.open('w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=sample)
            writer.writeheader()
            writer.writerows([sample, row])
        conf['sources']['detail']['sha256'] = recipe.digest(path)

    replace_detail(parent)
    obs, proof, _, detail, years = recipe.extract(conf, tmp_path)
    assert years == [2000, 2088]
    assert all(p['flags']['brood'] == [{'record': 3, 'channel': 'juvenile survey'}] for p in proof[-3:])
    assert all(p['flags']['return'] == [] and p['censored'] for p in proof[-3:])
    assert not any(row['detailed_recruit_record'] for row in obs[-3:])
    assert all(key[1] != 'NA' for key in detail)  # input to the reference roll-up

    for bad in (dict(parent,num_recruits='0'), dict(parent,returnyr='2092'), dict(parent,age='52'),
                dict(parent,age='52',returnyr='2092')):
        replace_detail(bad)
        with pytest.raises(ValueError, match='calendar'):
            recipe.extract(conf, tmp_path)