"""Validate local documents and compare answers without binary floating-point rounding."""

import hashlib
import json
import operator
import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


class Invalid(ValueError):
    """A contract violation. Do not include private values in diagnostics."""


def require(condition, rule):
    if not condition:
        raise Invalid(rule)


MAX_ADJUSTED_EXPONENT = 300
MAX_JSON_DEPTH = 64  # container levels, including the root


def loads(data):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), 'duplicate JSON property')
        return obj

    def reject(_):
        raise Invalid('non-finite JSON number')

    def number(text):
        try:
            value = Decimal(text)
        except InvalidOperation as exc:
            raise Invalid('number magnitude') from exc
        require(not value or abs(value.adjusted()) <= MAX_ADJUSTED_EXPONENT, 'number magnitude')
        return value if value else Decimal(0)

    obj = json.loads(data.decode('utf-8'), object_pairs_hook=unique, parse_constant=reject,
                     parse_float=number, parse_int=lambda s: int(number(s)))

    def check(x, depth):
        if isinstance(x, str):
            x.encode('utf-8')  # JSON escapes can decode to unpaired surrogates
        elif isinstance(x, (dict, list)):
            require(depth <= MAX_JSON_DEPTH, 'JSON nesting depth')
            if isinstance(x, dict):
                for k in x: check(k, depth + 1)
            for v in (x.values() if isinstance(x, dict) else x): check(v, depth + 1)

    check(obj, 1)
    return obj


def canonical(obj):
    """UTF-8, sorted keys, no insignificant whitespace or trailing newline, exact decimals."""
    def encode(x):
        if isinstance(x, dict):
            return '{' + ','.join(encode(k) + ':' + encode(x[k]) for k in sorted(x)) + '}'
        if isinstance(x, list):
            return '[' + ','.join(map(encode, x)) + ']'
        if isinstance(x, (Decimal, float)):
            d = Decimal(str(x))
            require(d.is_finite(), 'non-finite number')
            s = format(d, 'f') if d else '0'
            return s.rstrip('0').rstrip('.') if '.' in s else s
        return json.dumps(x, ensure_ascii=False, allow_nan=False)

    return encode(obj).encode('utf-8')


def digest(data):
    return hashlib.sha256(data).hexdigest()


@cache
def schema(name):
    return json.loads(Path(__file__).with_name(name + '.schema.json').read_bytes())


@cache
def validator(name, field=None):
    s = schema(name)
    if field == 'answers':
        # Validate the original answer contract except for the independently checked receipt.
        s = {**s, 'required': [k for k in s['required'] if k != 'receipt'],
             'properties': {**s['properties'], 'receipt': {}}}
    elif field:
        s = {'$defs': s['$defs'], **s['properties'][field]}
    formats = FormatChecker()

    @formats.checks('date-time', raises=ValueError)
    def utc(value):
        if not isinstance(value, str):
            return True
        return bool(re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z', value) and datetime.fromisoformat(value))

    return Draft202012Validator(s, format_checker=formats)


def validate(name, obj, field=None):
    error = next(validator(name, field).iter_errors(obj), None)
    if error:
        raise Invalid(f'{name} {field or "document"}: {error.validator} at {error.json_path}')


def indexed(items, field):
    by_id = {item[field]: item for item in items}
    require(len(by_id) == len(items), 'duplicate ' + field)
    return by_id


FIELDS = {
    'pdf_table': {'page', 'table', 'row', 'column', 'file_sha256'},
    'publisher_table': {'file_sha256', 'row_key', 'column', 'sheet'},
    'api_series': {'series_id', 'endpoint', 'record_key'},
    'dwc_archive': {'archive_sha256', 'file', 'record_id', 'field', 'measurement_type'},
}


def locator(kind, item, pdf_pins, full=False):
    loc = item['locator']
    require(loc.keys() <= FIELDS[kind], 'locator fields for source kind')
    require(set(item.get('locator_match', loc)) <= loc.keys(), 'locator_match fields absent')
    if full:
        needed = FIELDS[kind] - {'measurement_type', 'sheet'}
        if kind == 'pdf_table': needed = needed - {'file_sha256'}
        if kind == 'api_series':
            needed = {'record_key'}
            require({'endpoint', 'series_id'} & loc.keys(), 'API endpoint or series ID required')
        require(needed <= loc.keys(), 'incomplete cell-level locator')
    if kind == 'pdf_table' and pdf_pins is not None:
        require(isinstance(loc.get('file_sha256'), str) and loc['file_sha256'] in pdf_pins,
                'multi-PDF locator needs pinned input hash')
    for field, value in loc.items():
        if field in ('record_key', 'row_key'):
            require(isinstance(value, dict) and value and all(
                isinstance(v, (str, int, Decimal)) and not isinstance(v, bool) for v in value.values()),
                'composite row or record key')
        elif field == 'page':
            require(type(value) is int and value > 0, 'physical page')
        elif field.endswith('_sha256'):
            require(isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value), 'locator hash')
        else:
            require(isinstance(value, str) and value, 'nonempty locator label')


def numeric(x):
    return isinstance(x, (Decimal, int, float)) and not isinstance(x, bool)


def label(text):
    return ' '.join(unicodedata.normalize('NFKC', text).split()).casefold()


def key_text(v):
    if isinstance(v, str): return label(v)
    return canonical(v).decode('ascii') if numeric(v) else None


def field_matches(field, actual, expected):
    if field in ('table', 'row', 'column', 'file', 'field', 'sheet'):
        return isinstance(actual, str) and label(actual) == label(expected)
    if field in ('row_key', 'record_key'):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(key_text(v) == key_text(expected[k]) for k, v in actual.items()))
    return canonical(actual) == canonical(expected)


def matches(item, answer):
    return all(field in answer and field_matches(field, answer[field], item['locator'][field])
               for field in item.get('locator_match', item['locator']))


def rational(x):
    return Fraction(str(x)) if isinstance(x, float) else Fraction(x)


def close(x, y, tolerance):
    error = abs(rational(x) - rational(y))
    if 'abs' in tolerance:
        return error <= rational(tolerance['abs'])
    return error <= abs(rational(y)) * rational(tolerance['rel'])


def same_value(slot, actual, unit, target, allow_point=False):
    if target is None:
        return False
    factor = 1 if unit == slot['unit'] else slot.get('conversions', {}).get(unit)
    if factor is None:
        return False
    if isinstance(target, str):
        return actual == target
    if isinstance(target, dict):
        if isinstance(actual, dict):
            if actual['op'] != target['op']:
                return False
            actual = actual['value']
        elif allow_point and slot.get('accept_point', False) and numeric(actual):
            op = getattr(operator, target['op'])
            return op(rational(actual) * rational(factor), rational(target['value']))
        else:
            return False
        target = target['value']
    return numeric(actual) and close(rational(actual) * rational(factor), target, slot['tolerance'])


def slots(key):
    return indexed(key['slots'] + key['must_find'], 'slot_id')


def validate_case(case):
    validate('case', case)
    require(case['split'] == 'regression' or not any(i['url'].startswith('file:') for i in case['inputs']),
            'file URL outside regression')
    pdf_pins = ({i['sha256'] for i in case['inputs']}
                if sum(i['path'].casefold().endswith('.pdf') for i in case['inputs']) > 1 else None)
    key = case['key']
    by_id = slots(key)
    require(by_id, 'case has no slots or facts')
    public = indexed(case['request']['slots'], 'slot_id')
    require(public.keys() == by_id.keys(), 'public and key slot IDs differ')
    categories = case['request']['categories']
    category_ids = {sid for sid, spec in public.items() if spec['kind'] == 'category'}
    require(categories.keys() == category_ids, 'option lists must cover exactly the public category slots')
    esc = key['escalation']
    alternatives = esc.get('accept_kinds', [])
    require(not alternatives or (esc['kind'] != 'none' and esc['kind'] not in alternatives), 'not a further escalation kind')
    blocks = set(key['escalation']['blocks'])
    require(blocks <= by_id.keys(), 'unknown blocked slot')
    require(not blocks or key['escalation']['kind'] != 'none', 'none cannot block slots')
    for sid, slot in by_id.items():
        kind, exp = slot['kind'], slot['expected']
        is_quantity = kind in ('number', 'bound')
        if is_quantity:
            require(public[sid]['kind'] == 'quantity' and public[sid]['unit'] == slot['unit'],
                    'number or bound needs public quantity in key unit')
        elif kind == 'category':
            require(public[sid]['kind'] == 'category', 'category needs public category')
        # An unfit key needs no further restriction on the public declaration.
        locator(case['source_kind'], slot, pdf_pins, full=kind != 'unfit' and sid not in blocks and not slot['indeterminate'])
        require(slot['unit'] is not None if is_quantity else slot['unit'] is None, 'unit for kind')
        require(('tolerance' in slot) == is_quantity, 'tolerance for kind')
        require('accept_point' not in slot or kind == 'bound', 'accept_point for bound only')
        require('conversions' not in slot or is_quantity, 'conversions for quantities only')
        if exp is None:
            require(slot['indeterminate'] or sid in blocks, 'missing expected value')
        else:
            require({'number': numeric(exp), 'bound': isinstance(exp, dict),
                     'unfit': exp == 'unfit', 'category': exp in categories.get(sid, [])}[kind],
                    'expected value for kind or category list')
    indexed(key['near_misses'], 'near_miss_id')
    for miss in key['near_misses']:
        require('slot_id' not in miss or miss['slot_id'] in by_id, 'unknown decoy slot')
        if 'locator' in miss:
            locator(case['source_kind'], miss, pdf_pins)
            require(not any(matches(miss, s['locator']) for s in by_id.values() if not s['indeterminate']),
                    'decoy locator collides with determinate slot')
        else:
            require(not by_id[miss['slot_id']]['indeterminate'], 'value-only decoy on indeterminate slot')
        if 'value' not in miss:
            continue
        slot = by_id[miss['slot_id']]
        if slot['kind'] in ('number', 'bound'):
            require(numeric(miss['value']) or (slot['kind'] == 'bound' and isinstance(miss['value'], dict)), 'numeric decoy value')
            if not slot['indeterminate']:
                require(not same_value(slot, miss['value'], slot['unit'], slot['expected'], True), 'indistinguishable numeric decoy')
        else:
            require(isinstance(miss['value'], str), 'categorical decoy value')


def validate_arm(case, arm):
    validate('arm-output', arm, 'answers')
    require(arm['case_id'] == case['case_id'], 'case identity')
    answers = indexed(arm['slots'], 'slot_id')
    require(answers.keys() <= slots(case['key']).keys(), 'unknown answered slot')
    return answers