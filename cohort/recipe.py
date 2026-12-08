"""Local, source-native D1 execution. `extract` also supplies the RC2 projection."""
import argparse
import csv
import hashlib
import json
import re
import tomllib
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from cohort.mapping_terms import bindings


DEFAULT = Path(__file__).with_name('recipes')/'chilko.toml'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def records(path):
    with path.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream,strict=True)
        require(reader.fieldnames and len(set(reader.fieldnames))==len(reader.fieldnames),'duplicate header')
        for i,row in enumerate(reader,2):
            require(None not in row and None not in row.values(),'ragged record')
            yield i,row


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def load(path):
    return tomllib.loads(path.read_text(encoding='utf-8'))


def validate(r):
    require(set(r)<=set('schema edition row_set added_broods ages notation rights holds assumptions near_misses identity sources auxiliary flags censor expect measure checks'.split()),'unknown recipe key')
    require(r['schema']==1 and r['row_set'] in ('summary','detail'),'unknown schema or row set')
    require(r['notation']=='Gilbert-Rich' and r['ages'] and len(set(r['ages']))==len(r['ages']) and
            all(re.fullmatch('[2-9][1-9]',a) and int(a[0])>=int(a[1]) for a in r['ages']),'invalid ages')
    require(r['identity'].keys() <= {'code','name','evidence','mapping_conflict','external'}, 'unknown identity key')
    require(r['censor'].keys() <= {'years','rule'}, 'unknown censor key')
    require(r['expect'].keys() <= {'stages','locators','censored_years','added_years'}, 'unknown expect key')
    for name, spec in r['sources'].items():
        join = {'key','return_key'} if name == 'detail' else {'key'} if name == 'summary' else set()
        require(spec.keys() <= {'path','sha256','optional'} | join, 'unknown source key')
    require(('added_broods' in r) == ('added_years' in r['expect']), 'added broods require an expectation')
    if 'added_broods' in r:
        a = r['added_broods']
        require(a.keys() == {'source','through','pending'} and a['source'] == 'detail' and r['row_set'] == 'summary'
                and type(a['through']) is int and 1000 <= a['through'] <= 9999, 'invalid added brood rule')
        require(isinstance(a['pending'], list) and a['pending'] and all(isinstance(p,str) and p.strip() for p in a['pending']),
                'added broods require pending strings')
        ys = r['expect']['added_years']
        require(isinstance(ys,list) and all(type(y) is int for y in ys) and len(set(ys)) == len(ys), 'invalid added years')
    require(r['identity']['code'].isdecimal() and all(r['identity'][k] for k in ('name','evidence','mapping_conflict')),'identity')
    for ident in r['identity'].get('external',[]):
        require(ident.keys()=={'scheme','id','evidence','relation'} and all(ident.values()) and
                ident['relation'] in ('comparison only','pending'),'unsupported identity assertion')
    require(r['rights'] and 'local-only' in r['holds'] and r['near_misses'] and isinstance(r['assumptions'],list),'unassessed recipe')
    require(r['sources']['summary']['key']==['production_stock_code','broodyr'] and
            r['sources']['detail']['key']==['production_stock_code','broodyr','age'] and
            r['sources']['detail']['return_key']==['production_stock_code','returnyr'],'unsupported join')
    require(r['censor']['rule']=='missing required age or explicit brood year' and
            all(type(y) is int and 1000<=y<=9999 for y in r['censor']['years']),'unknown censor rule')
    require(set(r['expect']['stages'])=={m['stage'] for m in r['measure']},'unexpected coverage')
    require(set(r['flags'])=={'brood','return'} and not set(r['flags']['brood']) & set(r['flags']['return']),'ambiguous flag grain')
    for check in r.get('checks',[]):
        fields={'source','column','scope','evidence','relation','years','slot','fixture'}
        require(fields<=check.keys()<=fields|{'return_age'} and check['source'] in ('summary','detail') and
                check['fixture'] in r['sources'] and '{year}' in check['slot'] and
                check['relation'] in ('independent','dependent','pending') and all(check.values()),'invalid reference locator')
    expanded=set()
    ids=set()
    for m in r['measure']:
        require(m['source'] in ('summary','detail') and m['estimand'] and m['basis'],'unknown authority or facet')
        require(('added_column' in m) == ('added_broods' in r), 'partial added column declaration')
        require(set(m)<=set('id stage estimand source column added_column basis offset age age_basis expand pending witness compare terms'.split()),'unknown measure field')
        terms = bindings(m.get('terms', []))
        require(not terms or 'id' in m, 'mapped measure requires an id')
        if 'id' in m:
            require(isinstance(m['id'], str) and re.fullmatch('[a-z][a-z0-9-]*', m['id']) and m['id'] not in ids, 'invalid or duplicate measure id')
            ids.add(m['id'])
        ages=r['ages'] if 'expand' in m else [m.get('age','')]
        if 'expand' in m:
            require(m['expand']=='ages' and ('{age}' in m['column'] or m['source']=='detail'),'invalid age expansion')
        else:
            require(type(m['offset']) is int,'expected event year offset')
        if 'witness' in m:
            require(m['source']=='summary' and 'expand' in m and m['compare'] in ('exact token','decimal'),'unknown witness rule')
        for a in ages:
            key=m['source'],m['column'].replace('{age}',a),a
            require(key not in expanded,'duplicate measure'); expanded.add(key)


def inputs(recipe, intake):
    result={}
    for name,item in recipe['sources'].items():
        p=intake/item['path']
        require(not Path(item['path']).is_absolute() and '..' not in Path(item['path']).parts and
                p.resolve().is_relative_to(intake.resolve()) and re.fullmatch('[a-f0-9]{64}',item['sha256']),'invalid source')
        if item.get('optional') and not p.exists():
            continue
        require(digest(p)==item['sha256'],'source pin changed')
        result[name]=p
    return result


def extract(recipe, intake, selected=None):
    """Return D1 and its per-cell policy/locator evidence; never impute a missing row."""
    validate(recipe); paths=inputs(recipe,intake); ident=recipe['identity']; summary={}; detail={}
    by_brood=defaultdict(list); by_return=defaultdict(list); brood_only=set()
    if 'added_broods' in recipe:
        with paths[recipe['added_broods']['source']].open(encoding='utf-8-sig',newline='') as f:
            header = next(csv.reader(f), [])
        require(all(m['added_column'] in header for m in recipe['measure']), 'added source column missing')
    for name,dest in [('summary',summary),('detail',detail)]:
        for i,r in records(paths[name]):
            if i==2:
                require(r['dataset_version']==recipe['edition'],'wrong edition')
            if r['production_stock_code']!=ident['code']:
                continue
            require(r['production_stock_name']==ident['name'],'stock code/name mismatch')
            y=int(r['broodyr']); key=y if name=='summary' else (y,r['age'])
            if name=='summary':
                for col, token in r.items():
                    match = re.fullmatch(r'recruits_age(\d+)', col)
                    if match and token not in ('', 'NA'):
                        require(match[1] in recipe['ages'], 'undeclared summary recruit age')
            if name=='detail':
                by_brood[y].append((i,r))
                if r['age'] in ('', 'NA'):
                    # A brood-level record is evidence for its brood, never for a return.
                    require(r['returnyr'] in ('', 'NA') and r['num_recruits'] in ('', 'NA'), 'inconsistent calendar')
                    require(y not in brood_only, 'duplicate brood-only record')
                    brood_only.add(y)
                    continue
                require(re.fullmatch('[2-9][1-9]',r['age']) and r['returnyr'].isdecimal()
                        and int(r['returnyr'])==y+int(r['age'][0]),'inconsistent calendar')
                require(r['age'] in recipe['ages'], 'undeclared detailed recruit age')
                by_return[int(r['returnyr'])].append((i,r))
            require(key not in dest,'nonunique source key'); dest[key]=(i,r)
    available=set(summary if recipe['row_set']=='summary' else by_brood)
    added = set()
    if 'added_broods' in recipe:
        rule = recipe['added_broods']
        added = {y for y in by_brood if y <= rule['through']} - available
        require(added == set(recipe['expect']['added_years']), 'unexpected added years')
        available |= added
    years=sorted(available if selected is None else selected)
    require(years and len(set(years))==len(years) and set(years)<=available,'brood years absent from row set')
    obs=[]; evidence=[]
    for y in years:
        start=len(obs); partial=y in recipe['censor']['years']
        for m in recipe['measure']:
            for age in (recipe['ages'] if 'expand' in m else [m.get('age','')]):
                src=m['source']; col=m['column'].replace('{age}',age); expanded='expand' in m
                if y in added:
                    src = rule['source']
                    col = m['added_column']
                event=y+(int(age[0]) if expanded else m['offset']); witness=detail.get((y,age)) if expanded else None
                if src=='summary':
                    rows=[summary[y]] if y in summary else []
                elif expanded:
                    rows=[witness] if witness else []
                else:
                    rows=by_brood[y] # repeated spawner/juvenile measurement; retain all witnesses
                token=rows[0][1][col] if rows else None
                require(all(r[col]==token for _,r in rows),'ambiguous repeated measure')
                state='absent' if token is None else 'NA' if token=='NA' else 'empty' if token=='' else 'value'
                if state=='value':
                    require(Decimal(token).is_finite() and Decimal(token)>=0,'invalid abundance')
                elif expanded:
                    partial=True
                method=''
                if witness:
                    d=witness[1]; method=d['run_size_type']+'; '+d['age_comp_method']
                    if 'witness' in m and rows and y not in added:
                        other=d[m['witness']]; ok=token==other
                        if not ok and m['compare']=='decimal' and state=='value' and other not in ('NA',''):
                            ok=Decimal(token)==Decimal(other)
                        require(ok,'detailed witness differs')
                elif 'witness' in m and y not in added:
                    require(state!='value','no detailed witness')
                obs.append(dict(stock=f"PSC:{ident['code']} {ident['name']}",brood_year=y,stage=m['stage'],estimand=m['estimand'],age=age,
                                age_basis=recipe['notation'] if expanded else m.get('age_basis',''),event_year_basis=m['basis'],event_year=event,
                                value=token if state=='value' else '',unit='fish',status={'value':'provisional','NA':'source NA','empty':'source empty','absent':'source row absent'}[state],
                                uncertainty='not supplied',method_detail=method,source=paths[src].name,version=recipe['edition'],
                                source_record=rows[0][0] if rows else '',source_column=col,detailed_recruit_record=witness[0] if witness else ''))
                flags={}
                for grain,related in [('brood',by_brood[y]),('return',by_return[event] if expanded else [])]:
                    flags[grain]=[{ 'record':n, **{f:r[f] for f in recipe['flags'][grain]}} for n,r in related]
                pending = m.get('pending',[])
                if y in added:
                    pending = list(dict.fromkeys(pending + rule['pending']))
                evidence.append(dict(state=state,records=[n for n,_ in rows],flags=flags,pending=pending,terms=m.get('terms',[]),
                                     rights=recipe['rights'],holds=recipe['holds'],assumptions=recipe['assumptions']))
                if y in added:
                    evidence[-1]['added_brood'] = True
        for row in evidence[start:]: row['censored']=partial
    for locator in recipe['expect']['locators']:
        name,col=locator.split(':'); path=paths[name]
        with path.open(encoding='utf-8-sig',newline='') as f: require(col in next(csv.reader(f)),'expected locator missing')
    expect=recipe['expect']
    if selected is None and 'censored_years' in expect:
        actual={row['brood_year'] for row,proof in zip(obs,evidence,strict=True) if proof['censored']}
        require(actual==set(expect['censored_years']),'unexpected censor coverage')
    return obs,evidence,summary,detail,years


def references(recipe,intake,summary,detail,years):
    """Reproduce pinned comparison slots; never transfer an aggregate's agreement to a cell."""
    rows=[]; fixtures={}; used=set()
    for rule in recipe.get('checks',[]):
        item=recipe['sources'][rule['fixture']]; path=intake/item['path']
        if item.get('optional') and not path.exists(): continue
        if path not in fixtures:
            require(digest(path)==item['sha256'],'changed reference fixture')
            slots=json.loads(path.read_bytes())['fixtures']; fixtures[path]={v['slot']:v for v in slots}
            require(len(fixtures[path])==len(slots),'duplicate reference fixture slot')
        name,col=rule['source'],rule['column']; source=Path(recipe['sources'][name]['path']).name
        for y in rule['years']:
            slot=rule['slot'].replace('{year}',str(y)); require(slot not in used,'duplicate check'); used.add(slot)
            if name=='summary':
                if y not in years: continue
                n,r=summary[y]; value=Decimal(r[col]); loc=f'{source}:{n}:{col}'
            else:
                ages={a for a in recipe['ages'] if a.startswith(rule.get('return_age',''))}
                selected=[(i,r) for (_,a),(i,r) in detail.items() if int(r['returnyr'])==y and a in ages]
                require(ages and len(selected)==len(ages) and {r['age'] for _,r in selected}==ages,'incomplete return-year support')
                value=sum(Decimal(r[col]) for _,r in selected); loc=f'{source}:records '+','.join(str(i) for i,_ in selected)+':'+col
            f=fixtures[path][slot]; expected=Decimal(str(f['value'])); tol=Decimal(str(f['tolerance']))
            require(value==Decimal(str(f['packet_value'])) and tol>=0,'comparison operand mismatch')
            within=abs(value-expected)<=tol*abs(expected)
            require(within is f['packet_within_tolerance'],'comparison outcome changed')
            rows.append(dict(slot=slot,scope=rule['scope'],source_cells=loc,psc=value,printed=f['value'],difference=value-expected,
                             reference=f['source_doc_id'],pdf_page=f['pdf_page'],locator=f['target_id'],relative_tolerance=f['tolerance'],
                             comparison='within tolerance' if within else 'outside tolerance; unresolved'))
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('recipe','intake','output'): p.add_argument(arg,type=Path)
    args=p.parse_args(); recipe=load(args.recipe); obs,evidence,summary,detail,years=extract(recipe,args.intake)
    checked=references(recipe,args.intake,summary,detail,years)
    args.output.mkdir(mode=0o700)
    with (args.output/'observations.csv').open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=obs[0],lineterminator='\n'); w.writeheader(); w.writerows(obs)
    with (args.output/'evidence.jsonl').open('x',encoding='utf-8') as f:
        for row,proof in zip(obs,evidence,strict=True):
            f.write(json.dumps(dict(stock=row['stock'],year=row['brood_year'],column=row['source_column'],age=row['age'],**proof),sort_keys=True)+'\n')
    (args.output/'recipe.toml').write_bytes(args.recipe.read_bytes())
    (args.output/'references.json').write_text(json.dumps(checked,sort_keys=True,default=str)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()