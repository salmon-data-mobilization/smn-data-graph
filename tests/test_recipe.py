import copy
import csv

import pytest

from cohort import recipe


def invented(root):
    r=recipe.load(recipe.DEFAULT)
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