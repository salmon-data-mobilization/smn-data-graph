"""Score a split against one path, or against the same cases run by two paths."""

import argparse
import csv
import re
from decimal import Decimal, localcontext
from pathlib import Path

from .model import (Invalid, canonical, digest, loads, matches, require, same_value, slots, validate,
                    validate_arm, validate_case)


FLAGS = ('incorrect_admission', 'missed_escalation', 'misrouted_escalation', 'unneeded_escalation', 'incomplete')
ACCEPTED = ('correct_completion', 'correct_escalation')
OUTCOMES = ('no_output', 'invalid_output', *FLAGS, *ACCEPTED)
ABSENT = object()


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
               no_output=arm is ABSENT, receipt_unreadable=receipt is None,
               receipt_missing=not isinstance(arm, dict) or 'receipt' not in arm,
               slots_due=len(required - facts), slots_right=0, facts_due=len(required & facts), facts_right=0,
               tokens=receipt['tokens'] if receipt else None, wall_seconds=receipt['wall_seconds'] if receipt else None)
    if arm is ABSENT:
        row['outcome'] = 'indeterminate' if excluded else 'no_output'
        return row
    try:
        answers = validate_arm(case, arm)
    except Invalid:
        row['invalid_output'] = True
        return row
    got = arm['escalation']['kind'] if arm['escalation'] else 'none'
    blocked_answer = bool(blocked & answers.keys())
    missed = blocked_answer or (esc['kind'] != 'none' and got == 'none')
    misrouted = got not in ('none', esc['kind'], *esc.get('accept_kinds', [])) and esc['kind'] != 'none' and not blocked_answer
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
            if by_value or ('locator' in miss and matches(miss, answer['locator'])):
                decoys.add(miss['near_miss_id'])
    flags = dict(incorrect_admission=bool(wrong or decoys), missed_escalation=missed,
                 misrouted_escalation=misrouted, unneeded_escalation=esc['kind'] == 'none' and got != 'none',
                 incomplete=bool(required - answers.keys()))
    ordered = [f for f in FLAGS if flags[f]]
    primary = ordered[0] if ordered else ('correct_completion' if got == 'none' else 'correct_escalation')
    row.update(outcome='indeterminate' if excluded else primary, flags=ordered, near_misses=sorted(decoys),
               slots_right=len((right & required) - facts), facts_right=len(right & required & facts))
    return row


def summarize(rows):
    counted = [r for r in rows if r['outcome'] != 'indeterminate']
    outcomes = {o: sum(r['outcome'] == o for r in counted) for o in OUTCOMES}
    accepted = sum(outcomes[o] for o in ACCEPTED)
    missing = sum(r['receipt_unreadable'] for r in counted)
    summary = dict(denominator=len(counted), accepted=accepted, primary=outcomes,
                   flags={f: sum(f in r['flags'] for r in counted) for f in FLAGS},
                   excluded=[r['case_id'] for r in rows if r['outcome'] == 'indeterminate'],
                   indeterminate_slots=sum(len(r['indeterminate']) for r in rows), unreadable_receipts=missing,
                   missing_receipts=sum(r['receipt_missing'] for r in counted), readable_receipts=len(counted)-missing)
    for k in ('slots_due', 'slots_right', 'facts_due', 'facts_right'):
        summary[k] = sum(r[k] or 0 for r in counted)
    for field in ('tokens', 'wall_seconds'):
        values = [Decimal(str(r[field])) for r in counted if r[field] is not None]
        with localcontext() as ctx:
            # Sum raw decimals exactly, including very different scales. Round only ratios.
            if values:
                ctx.prec = max(v.adjusted() for v in values) - min(v.as_tuple().exponent for v in values) + len(str(len(values))) + 1
            total = sum(values, Decimal(0)) if values else None
            summary[field + '_total'] = total
            if field == 'tokens': summary['token_receipts'] = len(values)
            ctx.prec = 28
            if len(values) != len(counted): total = None
            for label, n in [('case', len(counted)), ('accepted_case', accepted)]:
                summary[field + '_per_' + label] = total / n if n and total is not None else None
    return summary


def read_arm(path):
    try:
        return loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return None


def code_version():
    root = Path(__file__).parent
    return digest(canonical({name: digest((root / name).read_bytes()) for name in
                             ('score.py', 'model.py', 'arm-output.schema.json', 'case.schema.json')}))


def build(cases_dir, arm_dirs, out, case_ids=None, commitment_sha256=None):
    require(1 <= len(arm_dirs) <= 2, 'supply one or two paths')
    require(len({p.resolve() for p in arm_dirs}) == len(arm_dirs), 'duplicate arm directory')
    require(commitment_sha256 is None or re.fullmatch('[0-9a-f]{64}', commitment_sha256), 'invalid commitment digest')
    cases = {}
    for path in sorted(cases_dir.glob('*/case.json')):
        case = loads(path.read_bytes())
        validate_case(case)
        require(path.parent.name == case['case_id'], 'packet directory identity')
        if case['status'] == 'active':
            cases[case['case_id']] = case
    require(cases, 'no active cases')
    splits = {c['split'] for c in cases.values()}
    require(len(splits) == 1, 'mixed active splits')
    if case_ids is not None:
        require(case_ids and len(set(case_ids)) == len(case_ids) and set(case_ids) <= cases.keys(), 'invalid active case list')
    paired = sorted(cases if case_ids is None else case_ids)
    selected_files = {cid + '.json' for cid in paired}
    rows, paths = [], []
    for i, folder in enumerate(arm_dirs):
        require(folder.is_dir(), 'arm directory missing')
        files = {p.name for p in folder.iterdir() if p.is_file()}
        path_rows = []
        identity = None
        for cid in paired:
            name = cid + '.json'
            arm = read_arm(folder / name) if name in files else ABSENT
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
        paths.append(dict(path=i + 1, arm=identity, missing_cases=[r['case_id'] for r in path_rows if r['no_output']],
                          unmatched_files=sorted(files - selected_files), **summarize(path_rows)))
    summary = dict(paired=paired, paths=paths, split=splits.pop(), active_cases=len(cases),
                   case_sha256={cid: digest(canonical(cases[cid])) for cid in paired},
                   code_version=code_version(), commitment_sha256=commitment_sha256)
    out.mkdir(exist_ok=False)
    (out / 'summary.json').write_bytes(canonical(summary) + b'\n')
    fields = ('path case_id outcome flags invalid_output no_output receipt_unreadable receipt_missing indeterminate near_misses slots_due slots_right '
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
    p.add_argument('--case-ids', nargs='+', help='score only these active case IDs')
    p.add_argument('--commitment-sha256', help='record this independently verified digest')
    a = p.parse_args()
    try:
        build(a.cases, a.arms, a.out, a.case_ids, a.commitment_sha256)
    except (OSError, ValueError) as e:
        p.exit(1, f'{e}\n')


if __name__ == '__main__':
    main()