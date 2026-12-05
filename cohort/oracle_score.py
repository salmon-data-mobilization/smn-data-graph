"""Compare one stock's output with an independently built source inventory."""
import json
from collections import Counter, defaultdict
from pathlib import Path

from .oracle import TABLES, comparison, lines
from .recipe import digest, records, require


STATUS = {'value':'provisional', 'empty':'source empty', 'NA':'source NA', 'absent':'source row absent'}


def stock_targets(spec, code, tables):
    """Derive coverage before checking the independently declared target year sets."""
    conf = spec['stocks'][code]; ages = spec['ages']; cols = spec['brood_columns']
    summary = {(v['year'],v['column']):v for v in tables['summary_cells']}
    brood = {(v['year'],v['column']):v for v in tables['detail_brood_cells']}
    aged = {(v['year'],v['age']):v for v in tables['detail_recruit_cells']}
    sy = {y for y,_ in summary}; added = {y for y,_ in brood if y <= spec['through']} - sy
    require(sy == set(conf['summary_years']) and added == set(conf['added_years']), 'brood coverage differs: '+code)
    censor = conf['censor']; missing = set()
    for y in sy | added:
        for a in ages:
            cell = summary[y,'recruits_age'+a] if y in sy else aged.get((y,a))
            if cell is None or cell['state'] != 'value': missing.add(y)
    require(missing == {int(y) for y in censor}, 'censor coverage differs: '+code)
    require(all((reason == 'N') == (int(y) in added) for y,reason in censor.items()), 'invalid added censor reason')
    active = set(conf['columns'])
    require(active <= set(cols) and all(col in active for (_,col),v in (*summary.items(),*brood.items())
            if col in cols and v['state']=='value'), 'populated brood column excluded')
    return sy, added


def read_output(d1):
    obs, proofs = defaultdict(list), defaultdict(list)
    for _,r in records(d1/'observations.csv'):
        obs[r['stock'],int(r['brood_year']),r['source_column'],r['age']].append(r)
    for p in lines(d1/'evidence.jsonl'):
        proofs[p['stock'],p['year'],p['column'],p['age']].append(p)
    return obs,proofs


def account(spec, code, tables, obs, proofs):
    conf = spec['stocks'][code]; label = 'PSC:'+code+' '+conf['name']
    sy, added = stock_targets(spec,code,tables)
    columns = conf['columns']; ages = spec['ages']; censor = conf['censor']
    failures, scores, seen = [], [], set()
    grain_flags = defaultdict(dict); reached = set(); bad_flags = set()
    for grain in ('brood','return'):
        for v in tables['detail_'+grain+'_flags']:
            grain_flags[grain,v['year']][v['column']] = v

    def fail(table,y,col,a,kind,field):
        failures.append(dict(table=table,stock=code,year=y,column=col,age=a,**{'class':kind},field=field))

    def grade(table,v,*,excluded=None,pending=(),reason=None,failed=False):
        status = ('excluded: '+excluded if excluded else 'censored: '+reason if reason else
                  'pending: '+pending[0] if pending else 'matched')
        scores.append(dict(table=table,stock=code,year=v['year'],column=v['column'],age=v.get('age',''),
                           status=status,excluded_reason=excluded,censor_reason=reason,pending=list(pending),accounted=not failed))

    def check_flags(p,v,a,expanded):
        if set(p.get('flags',{})) != {'brood','return'}: return False
        ok = True
        for grain,y in [('brood',v['year']),('return',v['year']+int(a[0]) if expanded else None)]:
            group = grain_flags.get((grain,y),{})
            expected = {}
            for col,f in group.items():
                for n in f['records']: expected.setdefault(n,{'record':n})[col] = f['token']
            actual = p['flags'][grain]
            if actual != list(expected.values()):
                ok = False
                for col,f in group.items():
                    if (not isinstance(actual,list) or not all(isinstance(r,dict) for r in actual) or
                        [(r.get('record'),r.get(col)) for r in actual] != [(n,f['token']) for n in f['records']]):
                        bad_flags.add((grain,y,col))
        return ok

    def measure(table,v,*,expanded=False):
        y,col = v['year'],v['column']; is_added = y in added
        a = v['age'] if expanded else columns.get(col,{}).get('age','')
        pids = list(columns.get(col,{}).get('pending',[]))
        if is_added: pids.insert(0,'P6')
        reason = censor.get(str(y)); exclusion = None if expanded or col in columns else 'X4'
        if exclusion:
            grade(table,v,excluded=exclusion,reason=reason); return
        key = label,y,col,a; seen.add(key); before = len(failures)
        reached.add(('brood',y))
        if expanded: reached.add(('return',y+int(a[0])))
        def wrong(kind,field): fail(table,y,col,a,kind,field)
        for store,name in [(obs,'observations'),(proofs,'evidence')]:
            size = len(store.get(key,[]))
            if size != 1: wrong('row missing' if not size else 'row extra',name)
        if len(obs.get(key,[])) == 1:
            row = obs[key][0]; recs = v['records']
            wit = (recs[0] if recs else None) if is_added else v.get('witness_record')
            for field,value in dict(source=v['source'],source_record=str(recs[0]) if recs else '',
                                    detailed_recruit_record=str(wit) if expanded and wit else '').items():
                if row.get(field) != value: wrong('state differs',field)
            if row['status'] != STATUS[v['state']] or (v['state']!='value' and row['value']!=''):
                wrong('state differs','status/value')
            elif v['state']=='value' and v['token']!=row['value']:
                try: kind = comparison(v['token'],row['value'],brood=False)
                except ValueError: kind = 'state differs'
                wrong(kind,'value')
        if len(proofs.get(key,[])) == 1:
            proof = proofs[key][0]
            if not check_flags(proof,v,a,expanded): wrong('state differs','flags')
            for field,value in dict(state=v['state'],records=v['records'],censored=bool(reason)).items():
                if proof.get(field) != value: wrong('state differs',field)
            if proof.get('added_brood',False) is not is_added: wrong('state differs','added_brood')
            if sorted(proof.get('pending',[])) != sorted(spec['pending'][i] for i in pids): wrong('state differs','pending')
        grade(table,v,pending=pids,reason=reason,failed=len(failures)!=before)

    for v in tables['summary_cells']:
        col = v['column']; expanded = col.startswith('recruits_age')
        measure('summary_cells',dict(v,age=col.removeprefix('recruits_age')) if expanded else v,expanded=expanded)
    present = set()
    for table in ('detail_brood_cells','detail_recruit_cells'):
        expanded = table=='detail_recruit_cells'
        for v in tables[table]:
            y = v['year']
            if y not in added:
                grade(table,v,excluded='X3' if y in sy else 'X1',reason=censor.get(str(y))); continue
            if expanded: present.add((y,v['age']))
            measure(table,v,expanded=expanded)
    for y,a in sorted({(y,a) for y in added for a in ages} - present):
        v = dict(year=y,age=a,column='num_recruits',source=Path(spec['sources']['detail']['path']).name,
                 records=[],token=None,state='absent')
        measure('absent_recruit',v,expanded=True)
    for (grain,y),group in grain_flags.items():
        for col,v in group.items():
            table = 'detail_'+grain+'_flags'; bad = (grain,y,col) in bad_flags
            if bad: fail(table,y,col,'','state differs','joined records/tokens')
            grade(table,v,excluded=None if (grain,y) in reached else 'X5',failed=bad)
    for key in sorted((obs.keys()|proofs.keys()) - seen):
        stock,y,col,a = key
        for store,name in [(obs,'observations'),(proofs,'evidence')]:
            if key in store: fail(name,y,col,a,'row extra',stock)
    reasons = Counter(reason for row in scores if row['accounted'] for reason in
                      [row['excluded_reason'],row['censor_reason'],*row['pending']] if reason)
    return dict(counts=dict(Counter(row['status'] for row in scores if row['accounted'])),reason_counts=dict(reasons),
                failures=failures,cells=scores)


def score(spec_path, oracle, stock, d1):
    manifest = json.loads((oracle/'inventory.json').read_bytes())
    require(digest(spec_path)==manifest['spec_sha256'],'changed spec')
    spec = json.loads(spec_path.read_bytes()); tables = {}
    for name in TABLES:
        path = oracle/(name+'.jsonl'); require(digest(path)==manifest['files'][path.name],'changed oracle table')
        tables[name] = [v for v in lines(path) if v['stock']==stock]
    return account(spec,stock,tables,*read_output(d1))