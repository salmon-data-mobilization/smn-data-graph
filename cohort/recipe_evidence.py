"""Read a native recipe export with its row evidence; never infer an empty pending list."""

import csv
import hashlib
import io
import json
import tomllib
from collections import Counter
from decimal import Decimal
from pathlib import Path

from cohort.recipe import require


MEMBERS = ('observations.csv', 'evidence.jsonl', 'recipe.toml')
STATES = {'provisional': 'value', 'source NA': 'NA', 'source empty': 'empty', 'source row absent': 'absent'}
BLOCKS = {'smolt age and outmigration year': {'age', 'event year'},
          'hatchery release inclusion': {'smolt scope'}}

# Immutable historical D1 projections, not a filename or schema exemption.
LEGACY_D1 = {'4cf4747713c03669abda7a6f2923c77f6f9ca0845a7dd88f2cdd1cfb12e5377f',
             '8362710994a914a36cdfe593edb106a493e19e9ae6df8b6adc5d93cd768f636c',
             '22e47cc7f05ad877f8fc578adcc121f10488b69de290ad6c0cc102703daedb0c'}
LEGACY_PARQUET = {'ad61ab09da31049dd121901a04da92238dfb05e8982c1e3d177397327fcdd7ca'}


def legacy_release(pin, manifest):
    return pin in LEGACY_PARQUET and not any(k.endswith('/evidence.jsonl') for k in manifest.get('inputs', {}))


class Abstentions(Counter):
    def blocked(self, stock, proof, *properties):
        why = reasons(proof, *properties)
        self.update((stock, p) for p in why)
        return bool(why)

    def report(self):
        return [dict(stock=s, reason=p, rows=n) for (s, p), n in sorted(self.items())]


def reasons(proof, *properties):
    pending = proof['pending']
    require(isinstance(pending, list) and all(isinstance(s, str) and s.strip() for s in pending), 'invalid pending')
    return [p for p, blocks in BLOCKS.items() if blocks.intersection(properties) and p in pending]


def object_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'duplicate evidence field')
    return obj


def slot(row):
    return row['stock'], int(row['brood_year']), row['source_column'], row['age']


class Export:
    def __init__(self, folder):
        data = {name: (folder / name).read_bytes() for name in MEMBERS}
        self.pins = {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()}
        recipe = tomllib.loads(data['recipe.toml'].decode())
        self.sources = {Path(s['path']).name: s['sha256'] for s in recipe['sources'].values()}
        require(len(self.sources) == len(recipe['sources']), 'ambiguous source basename')
        evidence = {}
        for line in data['evidence.jsonl'].splitlines():
            p = json.loads(line, object_pairs_hook=object_fields)
            key = p['stock'], p['year'], p['column'], p['age']
            require(key not in evidence, 'duplicate recipe evidence slot')
            reasons(p)  # validate even when retaining the native row
            evidence[key] = p
        rows = csv.DictReader(io.StringIO(data['observations.csv'].decode('utf-8-sig'), newline=''))
        self.fields = rows.fieldnames
        self.pairs = []
        for row in rows:
            require(None not in row and None not in row.values() and row['source'] in self.sources, 'invalid recipe source or row')
            p = evidence.pop(slot(row), None)
            require(p is not None, 'unpaired recipe observation')
            require(row['status'] in STATES and STATES[row['status']] == p['state'] and
                    bool(row['value']) == (p['state'] == 'value'), 'invalid D1 cell')
            records = p['records']
            require(isinstance(records, list) and all(type(n) is int and n >= 2 for n in records) and
                    (not records) == (p['state'] == 'absent') and
                    row['source_record'] == (str(records[0]) if records else ''), 'wrong evidence records')
            self.pairs.append((row, p))
        require(self.pairs and not evidence, 'empty or unpaired recipe evidence')

    def components(self, fields):
        require(sorted(fields) == sorted(self.fields), 'incomplete D1 export')
        return {slot(r): (r, p) for r, p in self.pairs}

    def check_release_inputs(self, manifest):
        pins = manifest.get('inputs', {})
        roots = [Path(k).parent for k in pins if Path(k).name == 'evidence.jsonl']
        if roots:
            require(any(all(pins.get((root / k).as_posix()) == v for k, v in self.pins.items()) for root in roots),
                    'recipe bundle differs from release inputs')


def component(row, index):
    """Match every D1 field, accounting for the release's typed representation."""
    key = row['population'], row['brood_year'], row['source_column'], row['age'] or ''
    require(key in index, 'release component has no recipe evidence')
    raw, proof = index[key]
    for name, token in raw.items():
        value = token or None
        if token and name in ('brood_year', 'event_year', 'source_record', 'detailed_recruit_record'):
            value = int(token)
        elif token and name == 'value':
            value = Decimal(token)
        column = {'stock': 'population', 'version': 'source_version', 'status': 'source_status'}.get(name, name)
        require(value == row[column], 'release component differs from recipe')
    return proof


def compare_policy(folder, pinned, pins):
    """Check the entire evidence stream AND its recipe (the witness comparison mode lives there)."""
    for member in ('evidence.jsonl', 'recipe.toml'):
        expected = (pinned / member).read_bytes()
        require(hashlib.sha256(expected).hexdigest() == pins[member], 'policy baseline pin mismatch')
        require((folder / member).read_bytes() == expected, f'policy regression: {member}')