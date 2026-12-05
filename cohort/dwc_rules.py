"""Source-native rules. Identity, selectors, thresholds and route choices come from TOML."""
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from fractions import Fraction

from .dwc_io import derived, state
from .recipe import require


NUM = re.compile(r'-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?')
DURATION_UNIT = 'minutes'  # Unit of the duration_minutes product column.
INSTANT = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(Z|[+-][0-9]{2}(?::[0-9]{2})?)')


def unique(rows, col):
    index = {}
    for n, row in rows:
        key = row[col]
        require(state(key) == 'value' and key not in index, 'missing or duplicate key: ' + col)
        index[key] = n, row
    return index


def numeric(token):
    return isinstance(token, str) and NUM.fullmatch(token) is not None


def rational(token):
    require(numeric(token), 'invalid numeric token')
    return Fraction(token)


def fixed(num, places):
    scale = 10 ** places
    q, r = divmod(round(abs(num) * scale), scale)
    sign = '-' if num < 0 else ''
    return f'{sign}{q}.{r:0{places}d}' if places else f'{sign}{q}'


def exact(num):
    d = num.denominator
    a = b = 0
    while not d % 2:
        d //= 2
        a += 1
    while not d % 5:
        d //= 5
        b += 1
    require(d == 1, 'non-terminating raw sum')
    return fixed(num, max(a, b))


def hierarchy(events, occurrences, rule):
    require(rule['kind'] == 'id-prefix' and rule['separator'], 'unsupported occurrence parent rule')
    def parent(k):
        return k.rpartition(rule['separator'])[0]
    by_id = unique(occurrences, 'occurrenceID')
    catches = {k: row['eventID'] for k, (_, row) in by_id.items() if parent(k) == row['eventID']}
    classes, parents, children = {}, {}, Counter()
    for k, (_, row) in by_id.items():
        event = row['eventID']
        require(row['id'] == event and event in events, 'occurrence references wrong event')  # K1
        p = parent(k)
        if k in catches:
            classes[k] = 'catch'
        elif p in catches:
            require(catches[p] == event, 'parent in another haul')  # K3
            classes[k], parents[k] = 'linked', p
            children[p] += 1
        else:
            require(parent(p) == event, 'unclassified occurrence')  # K2
            classes[k] = 'orphan'
    return classes, parents, children


def relationship(row, classes, parents):
    key = row['resourceID']
    cls = classes.get(key, 'none')
    # A parent enters `parents` only after its class and same-haul check.
    return cls, cls == 'linked' and parents[key] == row['relatedResourceID']


def time_interval(token, offsets):
    def instant(text):
        m = INSTANT.fullmatch(text)
        require(m, 'invalid time or missing offset')
        off = m[2]
        if len(off) == 3:
            require(offsets.get(off) == off + ':00', 'undeclared short time offset')
            off = offsets[off]
        require(off == 'Z' or int(off[-2:]) < 60, 'invalid offset minutes')
        return datetime.fromisoformat(m[1] + off).astimezone(timezone.utc)
    start, end = map(instant, token.split('/'))
    delta = end - start
    fmt = '%Y-%m-%dT%H:%M:%SZ'
    return start.strftime(fmt), end.strftime(fmt), Fraction(delta.days * 86400 + delta.seconds, 60)


def same_measure(rows):
    return len({tuple((k, v) for k, v in r.items() if k != 'measurementID') for _, r in rows}) == 1


def ptr(file, n, col):
    return f'{file}:{n}:{col}'


def duration(rows, event, record, efile, mfile, rule):
    unit = rule['unit']
    value, units = None, None
    src = ';'.join(ptr(mfile, n, 'measurementValue') for n, _ in rows) or None
    reason = ''
    if not rows:
        reason = 'duration absent'
    elif not same_measure(rows):
        reason = 'duration conflict'
    else:
        row = rows[0][1]
        v, u = row['measurementValue'], row['measurementUnit']
        if not numeric(v):
            reason = 'duration not numeric'
        elif u == unit:
            value = v
            units = ';'.join(ptr(mfile, n, 'measurementUnit') for n, _ in rows)
        elif u == '' and rule['same_event_unit'] and event.get('sampleSizeUnit') == unit and event.get('sampleSizeValue') == v:
            value, units = v, ptr(efile, record, 'sampleSizeUnit')
        else:
            reason = 'duration unit absent' if u == '' else 'duration unit not minutes'
    return dict(duration_minutes=derived(value, reason), duration_src=derived(src, 'duration absent'),
                duration_unit_src=derived(units, reason))


def depth_labels(event, rule):
    require(rule['basis'] == 'default' and rule['locator'], 'undocumented depth default')
    hi = event['maximumDepthInMeters']
    labels = [9] if numeric(hi) and rational(hi) > rational(rule['above']) else []
    if any(state(event[c]) == 'NA' for c in ('maximumDepthInMeters', 'minimumDepthInMeters')):
        labels.append(10)
    return labels


def measurement_index(events, occ, classes, rows):
    groups, selectors, levels = defaultdict(list), defaultdict(list), {}
    for n, r in rows:
        event, key = r['id'], r['occurrenceID']
        require(event in events, 'unknown measurement event')
        if not key:
            level = 'haul'
        else:
            require(key in occ and occ[key][1]['eventID'] == event, 'unknown or cross-haul measurement occurrence')
            level = 'specimen' if classes[key] == 'linked' else classes[key]
        levels[n] = level
        groups[event, key, r['measurementType']].append((n, r))
        selectors[event, key, r['measurementTypeID']].append((n, r))
    return levels, groups, selectors


def measurement_labels(row, group, suffix_units):
    u, v, name = (row['measurement' + c] for c in ('Unit', 'Value', 'Type'))
    labels = []
    if not u and state(v) == 'value':
        labels.append(2 if numeric(v) else 20)
    if len(group) > 1:
        labels.append(11 if same_measure(group) else 21)
    if not any(row.get('measurement' + c) for c in ('Type', 'TypeID', 'Value', 'ValueID', 'Unit', 'UnitID', 'Method')):
        labels.append(12)
    if name and not row['measurementTypeID']:
        labels.append(13)
    if u and any(name.endswith(s) and u != expected for s, expected in suffix_units.items()):
        labels.append(14)
    return labels


def standardize(count, species, minutes, rule):
    require(rule['render'] == 'half-even-r6' and rule['period_minutes'] == 60, 'unsupported standardization')
    if not species:
        return None, 'out of scope: not salmon'
    if state(count) != 'value':
        return None, 'count not given'
    if minutes[0] is None:
        return None, minutes[2]
    duration_value = rational(minutes[0])
    require(duration_value > 0, 'cannot standardize with non-positive effort')
    return rational(count) * rule['period_minutes'] / duration_value, ''


def grid_cell(rows):
    ids = ';'.join(r[0] for r in rows) or None
    raw = [r[1] for r in rows]
    missing = next((r[3] for r in rows if r[2] is None), None)
    return dict(disposition='reported' if rows else 'unknown', catch_rows=derived(ids, 'no catch row'), n_rows=len(rows),
                raw_count_sum=derived(exact(sum(raw)) if rows and None not in raw else None,
                                      'count not given' if rows else 'no catch row'),
                std_count_60_sum=derived(fixed(sum(r[2] for r in rows), 6) if rows and not missing else None,
                                         'component null: ' + missing if missing else 'no catch row'))


def age_fields(token, typ, rule):
    require(rule == {'kind': 'pending-european'}, 'unsupported age rule')
    names = ('age_european', 'f', 'm', 'gr_total', 'gr_subscript')
    if typ == 's' and token == 'NA':
        return dict.fromkeys(names, derived(None, 'ADFG Age is NA', 'NA')), []
    require(typ in ('n', None) and numeric(token), 'unsupported age token')
    num = rational(token)
    noise = not re.fullmatch('[0-9]\\.[0-9]', token)
    normalized = fixed(num, 1) if noise else token
    require(re.fullmatch('[0-9]\\.[0-9]', normalized) and abs(num - rational(normalized)) <= Fraction('1e-9'),
            'age outside normalization rule')
    f, m = int(normalized[0]), int(normalized[-1])
    values = (normalized, f, m, f + m + 1, f + 1)
    return {c: derived(v, 'notation not named by a source (P2)', 'pending (P2)')
            for c, v in zip(names, values, strict=True)}, [18] if noise else []