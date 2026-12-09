"""Exercise malformed fixtures and change scorer behavior in memory. No files are edited."""

import argparse
import inspect
from unittest.mock import patch

from . import model, score, seal
from .tests.fixtures import example
from .tests.test_contract import semantic, structural
from .tests.test_score import Scores, check_score, witnesses
from .tests.test_seal import Seal


def behavior():
    """(Test, function, independent single-rule replacement)."""
    cases = [
        ('all right', score.evaluate, "'correct_completion' if got == 'none'", "'incomplete' if got == 'none'"),
        ('required locator mismatch', score.matches, 'return all(', 'return any('),
        ('all locator fields by default',score.matches,"item.get('locator_match', item['locator'])","item.get('locator_match', [])"),
        ('subset locator on blocked slot',model.validate_case,' and sid not in blocks and not slot', ' and not slot'),
        ('subset locator on indeterminate slot',model.validate_case," and not slot['indeterminate'])",')'),
        ('unmatched locator field ignored', score.matches, "item.get('locator_match', item['locator'])", "item['locator']"),
        ('literal units', model.same_value, "get(unit)", "get(unit, 1)"),
        ('declared conversion before tolerance', model.same_value,'rational(actual) * rational(factor), target', 'rational(actual), target'),
        ('absolute inclusive',model.close,"error <= rational(tolerance['abs'])", "error < rational(tolerance['abs'])"),
        ('relative inclusive negative',model.close,'abs(rational(y))','rational(y)'),
        ('relative outside',model.close,'abs(rational(y))','abs(rational(x))'),
        ('zero relative base',model.close,'abs(rational(y))','max(1, abs(rational(y)))'),
        ('category mismatch',model.same_value,'return actual == target','return isinstance(actual, str)'),
        ('bound direction matters',model.same_value,"actual['op'] != target['op']",'False'),
        ('point opt-in required',model.same_value,"slot.get('accept_point', False)","slot.get('accept_point', True)"),
        ('point lt 10',model.same_value,"getattr(operator, target['op'])", "operator.le"),
        ('point gt 10',model.same_value,"getattr(operator, target['op'])", "operator.ge"),
        ('point ge 10',model.same_value,"getattr(operator, target['op'])", "operator.gt"),
        ('point le 10',model.same_value,"getattr(operator, target['op'])", "operator.lt"),
        ('unfit not missing cell',model.same_value,'return actual == target',"return target == 'unfit' or actual == target"),
        ('completed when escalation expected',score.evaluate,"or (esc['kind'] != 'none' and got == 'none')",''),
        ('correctly routed and complete',score.evaluate,'by_id.keys() - blocked - unknown','by_id.keys() - unknown'),
        ('correctly routed with blocked match',score.evaluate,'missed = blocked_answer or','missed = False or'),
        ('completed with blocked match',score.evaluate,'bool(wrong or decoys)','bool(wrong or decoys or blocked_answer)'),
        ('wrong blocked value simultaneous flags',score.evaluate,'if compared:', 'if compared and sid not in blocked:'),
        ('wrong routed with blocked answer',score.evaluate,'and not blocked_answer',''),
        ('wrong routed without blocked answer',score.evaluate,"got not in ('none', esc['kind'])",'False'),
        ('right escalation unblocked missing',score.evaluate,'bool(required - answers.keys())',"got == 'none' and bool(required - answers.keys())"),
        ('right escalation wrong unblocked',score.evaluate,'bool(wrong or decoys)',"got == 'none' and bool(wrong or decoys)"),
        ('null expected blocked answer',score.evaluate," and slot['expected'] is not None",''),
        ('unneeded escalation',score.evaluate,"unneeded_escalation=esc['kind'] == 'none' and got != 'none'",'unneeded_escalation=False'),
        ('unneeded escalation wrong and missing',score.evaluate,'if flags[f]]','if flags[f]][:1]'),
        ('misrouted before incomplete',score.evaluate,'primary = ordered[0]','primary = ordered[-1]'),
        ('decoy locator on any slot',score.evaluate,"by_value or matches(miss, answer['locator'])", "by_value or (miss.get('slot_id') == sid and matches(miss, answer['locator']))"),
        ('decoy requires all supplied fields',score.matches,'return all(', 'return any('),
        ('decoy match override',score.matches,"item.get('locator_match', item['locator'])", "(item['locator'] if 'near_miss_id' in item else item['locator_match'])"),
        ('rounded decoy converted',score.evaluate,"and same_value(slot, answer['value'], answer['unit'], miss['value'])", "and answer['value'] == miss['value']"),
        ('wrong but outside decoy tolerance',score.evaluate,"and same_value(slot, answer['value'], answer['unit'], miss['value'])", 'and True'),
        ('overlapping tolerances right wins',score.evaluate,' and not value_ok',''),
        ('category decoy scoped',score.evaluate,'if by_value or matches', 'if (by_value and slot[\'kind\'] != \'category\') or matches'),
        ('other slot ignores decoy value',score.evaluate," and miss.get('slot_id') == sid",''),
        ('category decoy equals right',score.evaluate,' and not value_ok',''),
        ('indeterminate omits denominator',score.evaluate,'by_id.keys() - blocked - unknown','by_id.keys() - blocked'),
        ('indeterminate ignores decoy value',score.evaluate,'by_value = (sid not in unknown and','by_value = ('),
        ('indeterminate counts decoy locator',score.evaluate,'if by_value or matches','if sid not in unknown and (by_value or False) or sid not in unknown and matches'),
        ('all indeterminate excludes',score.evaluate,"outcome='indeterminate' if excluded else primary",'outcome=primary'),
        ('all indeterminate keeps invalid flag',score.evaluate,"row['invalid_output'] = True", "row['invalid_output'] = not excluded"),
        ('all indeterminate score escalation only',score.evaluate," and esc['kind'] == 'none'",''),
        ('unknown slot',model.validate_arm,"require(answers.keys() <= slots(case['key']).keys(), 'unknown answered slot')", "answers = {k:v for k,v in answers.items() if k in slots(case['key'])}"),
        ('duplicate slot',model.indexed,"require(len(by_id) == len(items), 'duplicate ' + field)",'pass'),
        ('case mismatch',model.validate_arm,"require(arm['case_id'] == case['case_id'], 'case identity')",'pass'),
        ('api_series typed composite or named field',score.matches,"canonical(answer[field]) == canonical(item['locator'][field])", "answer[field] == item['locator'][field]"),
    ]
    report = [
        (score.build,'set.intersection(*runs)','runs[0] & runs[-1] - {"loss"}'),
        (score.build,"if case['status'] == 'active':",'if True:'),
        (score.evaluate,'row[\'invalid_output\'] = True','row[\'invalid_output\'] = False'),
        (score.summarize,"if r['outcome'] != 'indeterminate'",'if True'),
        (score.summarize,"sum(outcomes[o] for o in ACCEPTED)","sum(outcomes.values())"),
        (score.summarize,"sum(r['tokens'] is None for r in counted)","sum(r['tokens'] is None for r in rows)"),
        (score.summarize,'if not missing else None','if not missing else 0'),
        (score.summarize,"('accepted_case', accepted)","('accepted_case', len(counted))"),
        (score.summarize,"('case', len(counted))","('case', len(rows))"),
        (score.summarize,"sum(f in r['flags'] for r in counted)","0"),
        (score.summarize,"for r in rows), unreadable_receipts", "for r in counted), unreadable_receipts"),
        (score.build,"require(identity is None or identity == meta, 'mixed path identities')",'pass'),
        (score.build,"runs[i] - set(paired)",'set()'),
        (score.build,"if isinstance(v, list) else v", "if isinstance(v, list) else (False if k == 'invalid_output' else v)"),
    ]
    return cases + [('paired report',fn,old,new) for fn,old,new in report] + [
        ('both accepted kinds',score.summarize,'sum(outcomes[o] for o in ACCEPTED)', 'outcomes["correct_completion"]'),
        ('zero denominator',score.summarize,'if n and total is not None else None', 'if n and total is not None else 0'),
    ]


def kill(fn,old,new,check):
    src = inspect.getsource(fn)
    if src.count(old) != 1:
        raise AssertionError(f'stale mutant in {fn.__name__}: {old}')
    # Use the original globals so recursive calls and imported helpers retain the real context.
    local = {}
    exec(compile(src.replace(old,new), '<heldout mutant>', 'exec'), fn.__globals__, local)
    from contextlib import ExitStack
    import sys
    with ExitStack() as stack:
        for m in (model,score,sys.modules[fn.__module__]):
            if getattr(m,fn.__name__,None) is fn:
                stack.enter_context(patch.object(m,fn.__name__,local[fn.__name__]))
        # The report test imports build directly. Patch that test's binding as well.
        from .tests import test_score
        if getattr(test_score,fn.__name__,None) is fn:
            stack.enter_context(patch.object(test_score,fn.__name__,local[fn.__name__]))
        try:
            check()
        except AssertionError:
            return
    raise AssertionError('code mutant survived: '+old)


def seal_mutants():
    return [
        ('test_wrong_pin_or_key_or_set',seal.run,"require(digest(committed) == sha256, 'commitment digest differs from pin')",'pass'),
        ('test_failed_roundtrip_retains_every_plaintext',seal.run,"require(manifest(packets(packet_dir), restored) == committed, 'round-trip differs from commitment')",'pass'),
        ('test_roundtrip',seal.run,"(sealed / (cid + '.key.json')).unlink()",'pass'),
        ('test_roundtrip',seal.manifest,'sorted(cases.items())','reversed(sorted(cases.items()))'),
        ('test_wrong_pin_or_key_or_set',seal.run,"require(len(secret) == 32, 'passphrase file must contain exactly 32 raw bytes')",'pass'),
    ]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--verbose',action='store_true',help='print each witness')
    verbose = p.parse_args().verbose
    checks = {label: (lambda spec=spec: check_score(*example(),*spec)) for label,*spec in witnesses()}
    report_check = Scores('test_paired_report_and_repeat_bytes').test_paired_report_and_repeat_bytes
    checks['paired report'] = report_check
    checks['both accepted kinds'] = Scores('test_accepted_uses_both_kinds').test_accepted_uses_both_kinds
    checks['zero denominator'] = Scores('test_zero_denominator').test_zero_denominator
    for label,check in checks.items(): check()  # never credit an already failing test
    for group, items in [('schema fixtures',structural()),('semantic fixtures',semantic())]:
        count = 0
        for label,check in items:
            check(); count += 1
            if verbose: print('KILLED',label)
        print(f'{group}: {count} killed')
    for label, fn, old, new in behavior():
        kill(fn,old,new,checks[label])
        if verbose: print('KILLED',fn.__name__,label,old)
    print(f'scoring/report code: {len(behavior())} killed')
    for test,fn,old,new in seal_mutants():
        def check(test=test):
            suite = Seal(test)
            try:
                suite.setUp(); getattr(suite,test)()
            finally:
                suite.doCleanups()
        check()
        kill(fn,old,new,check)
        if verbose: print('KILLED',fn.__name__,test,old)
    print(f'seal code: {len(seal_mutants())} killed')
    print('No survivors.')


if __name__ == '__main__':
    main()