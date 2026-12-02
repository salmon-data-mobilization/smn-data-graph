"""Compare distinct full age paths to D1 in both directions (CSV or Parquet)."""

import argparse
import csv
import json
from pathlib import Path

import duckdb

from cohort.calendar import Age

FULL_AGES = {'European F.O', 'Gilbert-Rich'}


def records(path):
    if path.suffix == '.csv':
        with path.open(newline='', encoding='utf-8-sig') as fp:
            reader = csv.DictReader(fp)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError(f'invalid CSV header: {path.name}')
            for row in reader:
                if None in row or None in row.values():
                    raise ValueError(f'invalid CSV record {reader.line_num}: {path.name}')
                yield row
    elif path.suffix == '.parquet':
        with duckdb.connect() as db:
            result = db.execute('FROM read_parquet(?)', [str(path)])
            names = [col[0] for col in result.description]
            for row in result.fetchall():
                yield dict(zip(names, row, strict=True))
    else:
        raise ValueError('expected CSV or Parquet')


def key(row):
    pop = row['population'] if 'population' in row else row['stock']
    if not pop or not str(row['brood_year']).isdecimal():
        raise ValueError('missing population or invalid brood year')
    return pop, int(row['brood_year']), Age.parse(row['age']).european


def compare(table, d1, allowed=()):
    left = {key(row) for row in table}
    right = {key(row) for row in d1 if row['age_basis'] in FULL_AGES}
    if not left or not right:
        raise ValueError('empty age-path universe')
    differences = {'only_table': left - right, 'only_d1': right - left}
    permitted = {side: set() for side in differences}
    for row in allowed:
        permitted[row['side']].add(key(row))
    return {'table_paths': len(left), 'd1_paths': len(right), 'matched': len(left & right),
            **{side: [list(k) for k in sorted(keys)] for side, keys in differences.items()},
            'ok': all(keys <= permitted[side] for side, keys in differences.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('table', type=Path)
    parser.add_argument('d1', nargs='+', type=Path)
    parser.add_argument('--allow', type=Path)
    args = parser.parse_args()
    report = compare(records(args.table), (r for p in args.d1 for r in records(p)),
                     records(args.allow) if args.allow else ())
    print(json.dumps(report, indent=2))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())