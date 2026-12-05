"""Local CSV diagnostics. Candidates are *not* cleared for display (see private_run)."""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def table(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        columns = reader.fieldnames
        if not columns or len(set(columns)) != len(columns) or '' in columns:
            raise ValueError('ambiguous header')
        rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError('ragged row')
    return columns, rows


def profile(path, stock='production_stock_code', year='broodyr'):
    columns, rows = table(path)
    groups = defaultdict(list)
    for row in rows:
        groups[row[stock]].append(row)
    facts = []
    for code, group in sorted(groups.items()):
        years = {int(row[year]) for row in group}
        if len(years) < 2:
            continue
        first, last = min(years), max(years)
        if not 1000 <= first <= last <= 9999:
            raise ValueError('not a year')
        for col in columns:
            facts.append(dict(stock=code, column=col, first=first, last=last,
                              gaps=sorted(set(range(first, last+1))-years),
                              present=any(r[col] not in ('NA', '') for r in group)))
    return dict(file=dict(sha256=digest(path), rows=len(rows), columns=columns) if len(rows)>1 else {}, series=facts)


def state(token):
    return 'absent' if token is None else 'empty' if token == '' else 'NA' if token == 'NA' else 'value'


def difference(a, b):
    if a == b:
        return None
    if state(a) != state(b):
        return 'state differs'
    try:
        x, y = Decimal(a), Decimal(b)
        if x.is_finite() and y.is_finite():
            return 'format differs' if x == y else 'number differs'
    except InvalidOperation:
        pass
    # There is no approved difference class for two unequal text values.
    raise ValueError('unresolved difference')


def classify(left, right, keys, columns):
    """keys: stock, year, [age]; columns are explicit, not inferred key material."""
    if len(keys) not in (2, 3):
        raise ValueError('expected stock/year[/age]')
    def index(path):
        header, rows = table(path)
        if not set(keys) <= set(header):
            raise ValueError('missing key column')
        result = {}
        for row in rows:
            key = tuple(row[k] for k in keys)
            if key in result:
                raise ValueError('ambiguous key')
            result[key] = row
        return result
    a, b = index(left), index(right)
    found = []
    for key in sorted(a.keys() | b.keys()):
        base = dict(file=left.name, stock=key[0], year=key[1], age=key[2] if len(keys)==3 else '')
        if key not in a or key not in b:
            found.append(dict(base, column='', kind='row extra' if key not in a else 'row missing'))
        else:
            for col in columns:
                if kind := difference(a[key].get(col), b[key].get(col)):
                    found.append(dict(base, column=col, kind=kind))
    return dict(differences=found, counts=dict(Counter(f['kind'] for f in found)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    p = sub.add_parser('profile'); p.add_argument('source', type=Path)
    p.add_argument('--stock', default='production_stock_code'); p.add_argument('--year', default='broodyr')
    d = sub.add_parser('classify'); d.add_argument('left', type=Path); d.add_argument('right', type=Path)
    d.add_argument('--keys', nargs='+', required=True); d.add_argument('--columns', nargs='+', required=True)
    for tool in (d,p):
        tool.add_argument('--local-output', type=Path, required=True)
    args = parser.parse_args()
    result = profile(args.source,args.stock,args.year) if args.mode=='profile' else classify(args.left,args.right,args.keys,args.columns)
    with args.local_output.open('x', encoding='utf-8') as dest:
        json.dump(result, dest)


if __name__ == '__main__':
    main()