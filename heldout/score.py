"""Score a split against one path, or against the same cases run by two paths."""

import argparse
import csv
from decimal import Decimal, localcontext
from pathlib import Path

from .model import (Invalid, canonical, loads, require, same_value, slots, validate,
                    validate_arm, validate_case)


FLAGS = ('incorrect_admission', 'missed_escalation', 'misrouted_escalation', 'unneeded_escalation', 'incomplete')
ACCEPTED = ('correct_completion', 'correct_escalation')
OUTCOMES = ('invalid_output', *FLAGS, *ACCEPTED)


def matches(item, answer):
    return all(field in answer and canonical(answer[field]) == canonical(item['locator'][field])
               for field in item.get('locator_match', item['locator']))


def evaluate(case, arm):
    """Case already validated; unreadable arm JSON is represented by None."""
    key = case['key']
    by_id = slots(key)
    esc = key['escalation']
    blocked = set(esc['blocks'])
    unknown = {sid for sid, s in by_id.items() if s['indeterminate']}
    required = by_id.keys() - blocked - unknown
    excluded = unknown == by_id.keys() and esc['kind'] == 'none'
    facts = {s['slot_id'] for s in key['must_find']}
    receipt = arm.get('receipt') if isinstance(arm, dict) else None
    try:
        validate('arm-output', receipt, 'receipt')
    except Invalid:
        receipt = None
    row = dict(case_id=case['case_id'], outcome='indeterminate' if excluded else 'invalid_output',
               flags=[], invalid_output=False, indeterminate=sorted(unknown), near_misses=[],
               slots_due=None, slots_right=None, facts_due=None, facts_right=None,
               tokens=receipt['tokens'] if receipt else None, wall_seconds=receipt['wall_seconds'] if receipt else None)
    try:
        answers = validate_arm(case, arm)
    except Invalid:
        row['invalid_output'] = True
        return row
    got = arm['escalation']['kind'] if arm['escalation'] else 'none'
    blocked_answer = bool(blocked & answers.keys())
    missed = blocked_answer or (esc['kind'] != 'none' and got == 'none')
    misrouted = got not in ('none', esc['kind']) and esc['kind'] != 'none' and not blocked_answer
    wrong, right, decoys = set(), set(), set()
    for sid, answer in answers.items():
        slot = by_id[sid]
        compared = sid not in unknown and slot['expected'] is not None
        value_ok = compared and same_value(slot, answer['value'], answer['unit'], slot['expected'], True)
        if compared:
            (right if value_ok and matches(slot, answer['locator']) else wrong).add(sid)
        for miss in key['near_misses']:
            by_value = (sid not in unknown and miss.get('slot_id') == sid and 'value' in miss and not value_ok
                        and same_value(slot, answer['value'], answer['unit'], miss['value']))
            if by_value or matches(miss, answer['locator']):
                decoys.add(miss['near_miss_id'])
    flags = dict(incorrect_admission=bool(wrong or decoys), missed_escalation=missed,
                 misrouted_escalation=misrouted, unneeded_escalation=esc['kind'] == 'none' and got != 'none',
                 incomplete=bool(required - answers.keys()))
    ordered = [f for f in FLAGS if flags[f]]
    primary = ordered[0] if ordered else ('correct_completion' if got == 'none' else 'correct_escalation')
    row.update(outcome='indeterminate' if excluded else primary, flags=ordered, near_misses=sorted(decoys),
               slots_due=len(required - facts), facts_due=len(required & facts),
               slots_right=len((right & required) - facts), facts_right=len(right & required & facts))
    return row


def summarize(rows):
    counted = [r for r in rows if r['outcome'] != 'indeterminate']
    outcomes = {o: sum(r['outcome'] == o for r in counted) for o in OUTCOMES}
    accepted = sum(outcomes[o] for o in ACCEPTED)
    missing = sum(r['tokens'] is None for r in counted)
    summary = dict(denominator=len(counted), accepted=accepted, primary=outcomes,
                   flags={f: sum(f in r['flags'] for r in counted) for f in FLAGS},
                   excluded=[r['case_id'] for r in rows if r['outcome'] == 'indeterminate'],
                   indeterminate_slots=sum(len(r['indeterminate']) for r in rows), unreadable_receipts=missing)
    for k in ('slots_due', 'slots_right', 'facts_due', 'facts_right'):
        summary[k] = sum(r[k] or 0 for r in counted)
    for field in ('tokens', 'wall_seconds'):
        with localcontext() as ctx:
            ctx.prec = 28
            total = sum((Decimal(str(r[field])) for r in counted), Decimal(0)) if not missing else None
            for label, n in [('case', len(counted)), ('accepted_case', accepted)]:
                summary[field + '_per_' + label] = total / n if n and total is not None else None
    return summary


def read_arm(path):
    try:
        return loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return None


def build(cases_dir, arm_dirs, out):
    require(1 <= len(arm_dirs) <= 2, 'supply one or two paths')
    cases = {}
    for path in sorted(cases_dir.glob('*/case.json')):
        case = loads(path.read_bytes())
        validate_case(case)
        require(path.parent.name == case['case_id'], 'packet directory identity')
        if case['status'] == 'active':
            cases[case['case_id']] = case
    require(cases, 'no active cases')
    runs = []
    for folder in arm_dirs:
        require(folder.is_dir(), 'arm directory missing')
        runs.append({p.stem for p in folder.glob('*.json')} & cases.keys())
    paired = sorted(set.intersection(*runs))
    rows, paths = [], []
    for i, folder in enumerate(arm_dirs):
        path_rows = []
        identity = None
        for cid in paired:
            arm = read_arm(folder / (cid + '.json'))
            meta = arm.get('arm') if isinstance(arm, dict) else None
            try:
                validate('arm-output', meta, 'arm')
            except Invalid:
                pass  # No usable identity; the case is still counted as invalid.
            else:
                require(identity is None or identity == meta, 'mixed path identities')
                identity = meta
            path_rows.append({'path': i + 1, **evaluate(cases[cid], arm)})
        rows.extend(path_rows)
        paths.append(dict(path=i + 1, arm=identity, unpaired=sorted(runs[i] - set(paired)), **summarize(path_rows)))
    out.mkdir(exist_ok=False)
    (out / 'summary.json').write_bytes(canonical(dict(paired=paired, paths=paths)) + b'\n')
    fields = ('path case_id outcome flags invalid_output indeterminate near_misses slots_due slots_right '
              'facts_due facts_right tokens wall_seconds').split()
    with (out / 'per-case.csv').open('x', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fields, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: canonical(v).decode() if isinstance(v, list) else v for k, v in row.items()})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('cases', type=Path, help='split folder with <case_id>/case.json including key')
    p.add_argument('arms', type=Path, nargs='+', help='one or two directories of <case_id>.json')
    p.add_argument('--out', type=Path, required=True, help='new report directory')
    a = p.parse_args()
    try:
        build(a.cases, a.arms, a.out)
    except (OSError, ValueError) as e:
        p.exit(1, f'{e}\n')


if __name__ == '__main__':
    main()