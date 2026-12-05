"""Recipe-independent source inventory. Numeric tokens are never normalized."""
import argparse
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .recipe import digest, inputs, records, require


TABLES = ('summary_cells', 'detail_recruit_cells', 'detail_brood_cells', 'detail_brood_flags', 'detail_return_flags')


def state(token, *, text=False):
    if token is None:
        return 'absent'
    if token in ('NA', ''):
        return 'NA' if token else 'empty'
    require(text or re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', token), 'invalid numeric token')
    return 'value'


def comparison(s, d, *, brood):
    if s == d:
        return 'exact token'
    if state(s) != 'value' or state(d) != 'value':
        return 'state differs'
    if Decimal(s) == Decimal(d):
        return 'format differs'
    if brood and '.' in s and '.' not in d and Decimal(s).to_integral_value(rounding=ROUND_HALF_UP) == Decimal(d):
        return 'rounded'
    return 'number differs'


def dump(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2)+'\n', encoding='utf-8')


def lines(path):
    with path.open(encoding='utf-8') as f:
        for line in f:
            yield json.loads(line)


def write_lines(path, rows):
    with path.open('x', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True, separators=(',', ':'))+'\n')


def grouped_cells(groups, columns, source, *, text=False):
    for (code, year), rows in groups.items():
        for col in columns:
            token = rows[0][1][col]
            require(all(r[col] == token for _, r in rows), 'conflicting tokens within grain')
            yield dict(stock=code, year=year, column=col, source=source, records=[n for n,_ in rows],
                       token=token, state=state(token,text=text))


def inventory(spec, paths):
    """Record numbers follow CSV records (header = 1), never physical text lines."""
    raw = {name:list(records(paths[name])) for name in ('summary','detail')}
    names = {}
    for name, rows in raw.items():
        names[name] = {(r['production_stock_code'],r['production_stock_name']) for _,r in rows}
        require(rows and rows[0][1]['dataset_version'] == spec['edition'] and
                all(r['dataset_version'] == '' for _,r in rows[1:]), 'edition or edition placement differs')
    require(names['summary'] == names['detail'] == {(c,v['name']) for c,v in spec['stocks'].items()}, 'stock identities differ')
    ages, cols = spec['ages'], spec['brood_columns']
    recruits = {'recruits_age'+a:a for a in ages}
    require(len(recruits) == len(ages) and all(re.fullmatch(r'[2-9][1-9]',a) for a in ages), 'invalid age scope')
    require({c for c in raw['summary'][0][1] if c.startswith('recruits_age')} == set(recruits), 'age columns differ')
    flags = spec['flags']
    require(not set(flags['brood']) & set(flags['return']), 'ambiguous flag grain')
    summary, broods, returns = defaultdict(list), defaultdict(list), defaultdict(list)
    aged, keys, printed_keys, age_sets = {}, set(), set(), defaultdict(set)
    for n,r in raw['summary']:
        key = r['production_stock_code'], int(r['broodyr'])
        require(key not in summary, 'duplicate summary key'); summary[key].append((n,r))
    no_age = []
    for n,r in raw['detail']:
        code, y, a = r['production_stock_code'], int(r['broodyr']), r['age']
        key = code,y,a
        require(key not in keys, 'duplicate detail key'); keys.add(key)
        broods[code,y].append((n,r)); printed_keys.add(r['stock_broodyr_age'])
        if a == 'NA':
            require(all(r[c]=='NA' for c in ('returnyr','num_recruits','stock_broodyr_age')), 'invalid brood-only record')
            no_age.append((code,y)); continue
        require(a in ages and int(r['returnyr']) == y+int(a[0]), 'invalid age or calendar')
        require(r['stock_broodyr_age'] == '_'.join([r['production_stock_name'],r['broodyr'],a]), 'incorrect printed key')
        age_sets[code,y].add(a); aged[key] = n,r; returns[code,int(r['returnyr'])].append((n,r))
    require(not any(age_sets[k] for k in no_age), 'mixed brood-only and aged records')
    require(summary.keys() <= broods.keys(), 'summary brood without detail')
    sname, dname = paths['summary'].name, paths['detail'].name
    tables = dict(summary_cells=list(grouped_cells(summary,[*cols,*recruits],sname)),
                  detail_brood_cells=list(grouped_cells(broods,cols,dname)),
                  detail_brood_flags=list(grouped_cells(broods,flags['brood'],dname,text=True)),
                  detail_return_flags=list(grouped_cells(returns,flags['return'],dname,text=True)),
                  detail_recruit_cells=[])
    for (code,y,a),(n,r) in aged.items():
        token = r['num_recruits']
        tables['detail_recruit_cells'].append(dict(stock=code,year=y,age=a,column='num_recruits',return_year=int(r['returnyr']),
                                                   records=[n],source=dname,token=token,state=state(token)))
    compared = Counter(); rounded = Counter(); recruit_values = 0
    for cell in tables['summary_cells']:
        c,y,col = cell['stock'],cell['year'],cell['column']
        brood = col in cols
        witness = broods[c,y][0] if brood else aged.get((c,y,recruits[col]))
        other = witness[1][col if brood else 'num_recruits'] if witness else None
        cls = comparison(cell['token'],other,brood=brood)
        if not brood and not witness and cell['state'] == 'NA': cls = 'NA without record'
        require(cls in ('exact token','rounded','NA without record'), 'source comparison: '+cls)
        cell.update(witness_record=witness[0] if witness else None,witness_token=other,comparison=cls)
        compared[cls] += 1
        if cls=='rounded': rounded[c+':'+col] += 1
        recruit_values += not brood and cell['state']=='value'

    through = spec['through']
    shape = Counter(); exceptional = defaultdict(dict)
    for (c,y) in broods:
        present = age_sets[c,y]
        period = 'through' if y <= through else str(y)
        shape[f'{period}:{len(present)}'] += 1
        if y <= through and present != set(ages):
            exceptional[c][str(y)] = sorted(set(ages)-present)
    facts = dict(tables={k:len(v) for k,v in tables.items()}, summary_keys=len(summary),detail_keys=len(keys),
                 printed_keys=len(printed_keys), aged_records=len(aged), brood_only=sorted(no_age), brood_groups=len(broods),
                 return_groups=len(returns),age_shape=shape,missing_ages=exceptional,stocks=len(names['detail']),
                 recruit_values=recruit_values,detail_in_summary=sum((c,y) in summary for c,y,_ in aged),comparisons=compared,
                 rounded_by_stock_column=rounded)
    return raw,tables,facts


def build(spec_path, intake, output):
    spec = json.loads(spec_path.read_bytes()); paths = inputs(spec,intake)
    raw,tables,facts = inventory(spec,paths)
    # Expectations come from the target, never from an executor's selected rows.
    from .oracle_score import stock_targets
    for code in spec['stocks']:
        stock_targets(spec,code,{t:[v for v in rows if v['stock']==code] for t,rows in tables.items()})
    for k,expected in spec['facts'].items():
        require(k in facts and json.loads(json.dumps(facts[k])) == expected, 'target fact differs: '+k)
    output.mkdir(mode=0o700)
    for name,rows in tables.items(): write_lines(output/(name+'.jsonl'),rows)
    # Include even metadata and cells that have no logical flag grain (brood-only rows).
    for name,rows in raw.items():
        write_lines(output/(name+'_records.jsonl'),(dict(record=n,source=paths[name].name,fields=r) for n,r in rows))
    dump(output/'inventory.json',dict(facts=facts,spec_sha256=digest(spec_path),
         files={p.name:digest(p) for p in sorted(output.iterdir())}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    b = sub.add_parser('build'); s = sub.add_parser('score')
    for p,args in ((b,('spec','intake','output')), (s,('spec','oracle','stock','d1','report'))):
        for arg in args: p.add_argument(arg,type=str if arg=='stock' else Path)
    a = parser.parse_args()
    if a.action == 'build': build(a.spec,a.intake,a.output); return
    from .oracle_score import score
    result = score(a.spec,a.oracle,a.stock,a.d1)
    with a.report.open('x',encoding='utf-8') as f: json.dump(result,f,sort_keys=True)
    print(json.dumps({k:result[k] for k in ('counts','reason_counts','failures')},sort_keys=True))
    raise SystemExit(bool(result['failures']))


if __name__ == '__main__': main()