"""Exercise malformed fixtures and change scorer behavior in memory. No files are edited."""

import argparse
import inspect
from copy import deepcopy
from unittest import TestResult
from unittest.mock import patch

from . import model, score, seal
from .tests.fixtures import example
from .tests.test_amendments import Amendments, Reports
from .tests.test_contract import Contract, semantic, structural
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
        ('wrong routed without blocked answer',score.evaluate,"got not in ('none', esc['kind'], *esc.get('accept_kinds', []))",'False'),
        ('right escalation unblocked missing',score.evaluate,'bool(required - answers.keys())',"got == 'none' and bool(required - answers.keys())"),
        ('right escalation wrong unblocked',score.evaluate,'bool(wrong or decoys)',"got == 'none' and bool(wrong or decoys)"),
        ('null expected blocked answer',score.evaluate," and slot['expected'] is not None",''),
        ('unneeded escalation',score.evaluate,"unneeded_escalation=esc['kind'] == 'none' and got != 'none'",'unneeded_escalation=False'),
        ('unneeded escalation wrong and missing',score.evaluate,'if flags[f]]','if flags[f]][:1]'),
        ('misrouted before incomplete',score.evaluate,'primary = ordered[0]','primary = ordered[-1]'),
        ('decoy locator on any slot',score.evaluate,"('locator' in miss and matches", "(miss.get('slot_id') == sid and 'locator' in miss and matches"),
        ('decoy requires all supplied fields',score.matches,'return all(', 'return any('),
        ('decoy match override',score.matches,"item.get('locator_match', item['locator'])", "(item['locator'] if 'near_miss_id' in item else item['locator_match'])"),
        ('rounded decoy converted',score.evaluate,"and same_value(slot, answer['value'], answer['unit'], miss['value'])", "and answer['value'] == miss['value']"),
        ('wrong but outside decoy tolerance',score.evaluate,"and same_value(slot, answer['value'], answer['unit'], miss['value'])", 'and True'),
        ('overlapping tolerances right wins',score.evaluate,' and not value_ok',''),
        ('category decoy scoped',score.evaluate,'if by_value or', "if (by_value and slot['kind'] != 'category') or"),
        ('other slot ignores decoy value',score.evaluate," and miss.get('slot_id') == sid",''),
        ('category decoy equals right',score.evaluate,' and not value_ok',''),
        ('indeterminate omits denominator',score.evaluate,'by_id.keys() - blocked - unknown','by_id.keys() - blocked'),
        ('indeterminate ignores decoy value',score.evaluate,'by_value = (sid not in unknown and','by_value = ('),
        ('indeterminate counts decoy locator',score.evaluate,"('locator' in miss and matches", "(sid not in unknown and 'locator' in miss and matches"),
        ('all indeterminate excludes',score.evaluate,"outcome='indeterminate' if excluded else primary",'outcome=primary'),
        ('all indeterminate keeps invalid flag',score.evaluate,"row['invalid_output'] = True", "row['invalid_output'] = not excluded"),
        ('all indeterminate score escalation only',score.evaluate," and esc['kind'] == 'none'",''),
        ('unknown slot',model.validate_arm,"require(answers.keys() <= slots(case['key']).keys(), 'unknown answered slot')", "answers = {k:v for k,v in answers.items() if k in slots(case['key'])}"),
        ('duplicate slot',model.indexed,"require(len(by_id) == len(items), 'duplicate ' + field)",'pass'),
        ('case mismatch',model.validate_arm,"require(arm['case_id'] == case['case_id'], 'case identity')",'pass'),
        ('api_series typed composite or named field',model.field_matches,"return (isinstance(actual, dict)","return actual == expected or (isinstance(actual, dict)"),
        ('correctly routed with blocked match',score.evaluate,'(right & required) - facts','right - facts'),
    ]
    report = [
        (score.build,'sorted(cases if case_ids is None else case_ids)','sorted(cid for cid in cases if all((p/(cid+".json")).exists() for p in arm_dirs))'),
        (score.build,"if case['status'] == 'active':",'if True:'),
        (score.evaluate,'row[\'invalid_output\'] = True','row[\'invalid_output\'] = False'),
        (score.summarize,"if r['outcome'] != 'indeterminate'",'if True'),
        (score.summarize,"sum(outcomes[o] for o in ACCEPTED)","sum(outcomes.values())"),
        (score.summarize,"sum(r['receipt_unreadable'] for r in counted)","sum(r['receipt_unreadable'] for r in rows)"),
        (score.summarize,'if len(values) != len(counted): total = None','pass'),
        (score.summarize,"('accepted_case', accepted)","('accepted_case', len(counted))"),
        (score.summarize,"('case', len(counted))","('case', len(rows))"),
        (score.summarize,"sum(f in r['flags'] for r in counted)","0"),
        (score.summarize,"for r in rows), unreadable_receipts", "for r in counted), unreadable_receipts"),
        (score.build,"require(identity is None or identity == meta, 'mixed path identities')",'pass'),
        (score.build,"if r['no_output']",'if False'),
        (score.build,"if isinstance(v, list) else v", "if isinstance(v, list) else (False if k == 'invalid_output' else v)"),
    ]
    return cases + [('paired report',fn,old,new) for fn,old,new in report] + [
        ('both accepted kinds',score.summarize,'sum(outcomes[o] for o in ACCEPTED)', 'outcomes["correct_completion"]'),
        ('zero denominator',score.summarize,'if n and total is not None else None', 'if n and total is not None else 0'),
    ]


def amendment_mutants():
    return [
        ('test_decoy_collision',model.validate_case,'not any(matches(miss','True or not any(matches(miss'),
        ('test_decoy_collision',model.validate_case," if not s['indeterminate']",''),
        ('test_value_only',score.evaluate,"'locator' in miss and matches(miss, answer['locator'])", "'locator' not in miss or matches(miss, answer['locator'])"),
        ('test_value_only',model.validate_case,"not by_id[miss['slot_id']]['indeterminate']",'True'),
        ('test_regression_url',model.validate_case,"case['split'] == 'regression' or",'True or'),
        ('test_file_boundary',model.loads,"x.encode('utf-8')",'pass'),
        ('test_file_boundary',model.loads,'parse_float=number','parse_float=lambda s: number(s) if Decimal(s).adjusted() <= MAX_ADJUSTED_EXPONENT else Decimal(0)'),
        ('test_parse_limits',model.loads,'<= MAX_ADJUSTED_EXPONENT','<= MAX_ADJUSTED_EXPONENT + 1'),
        ('test_parse_limits',model.loads,'<= MAX_JSON_DEPTH','<= MAX_JSON_DEPTH + 1'),
        ('test_missing_and_invalid',score.evaluate,"'indeterminate' if excluded else 'no_output'","'no_output'"),
        ('test_missing_and_invalid',score.evaluate,'slots_due=len(required - facts)','slots_due=0 if arm is ABSENT else len(required - facts)'),
        ('test_missing_and_invalid',score.evaluate,"row['invalid_output'] = True","row.update(invalid_output=True, slots_due=0, facts_due=0)"),
        ('test_missing_and_invalid',score.build,'files - selected_files','set()'),
        ('test_receipts',model.validate_arm,"validate('arm-output', arm, 'answers')","validate('arm-output', arm)"),
        ('test_receipts',score.evaluate,'receipt = None','receipt = dict(tokens=0, wall_seconds=0)'),
        ('test_receipts',score.summarize,"summary[field + '_total'] = total","summary[field + '_total'] = total or 0"),
        ('test_receipts',score.summarize,"summary['token_receipts'] = len(values)","summary['token_receipts'] = len(counted)"),
        ('test_receipts',score.summarize,'readable_receipts=len(counted)-missing','readable_receipts=len(counted)'),
        ('test_receipts',score.summarize,"if r[field] is not None","if not missing and r[field] is not None"),
        ('test_receipts',score.summarize,'len(values) != len(counted)','missing'),
        ('test_public_slots',model.validate_case,'public.keys() == by_id.keys()','public.keys() >= by_id.keys()'),
        ('test_public_mapping',model.validate_case,"public[sid]['kind'] == 'quantity' and public[sid]['unit'] == slot['unit']",'True'),
        ('test_public_mapping',model.validate_case," and public[sid]['unit'] == slot['unit']",''),
        ('test_public_mapping',model.validate_case,"public[sid]['kind'] == 'category'",'True'),
        ('test_public_mapping',model.validate_case,"elif kind == 'category':", "elif kind in ('category', 'unfit'):"),
        ('test_public_mapping',model.validate_case,'else slot[\'unit\'] is None',"else (kind == 'unfit' or slot['unit'] is None)"),
        ('test_category_list_crossings',model.validate_case,'categories.keys() == category_ids','categories.keys() <= category_ids'),
        ('test_category_list_ids',model.validate_case,'categories.keys() == category_ids','categories.keys() >= category_ids'),
        ('test_category_options_exact',model.validate_case,'exp in categories.get(sid, [])','True'),
        ('test_category_options_exact',model.validate_case,'exp in categories.get(sid, [])',
         'isinstance(exp, str) and label(exp) in map(label, categories.get(sid, []))'),
        ('test_public_answer_crossings',model.same_value,'if factor is None:',"if factor is None and target != 'unfit':"),
        ('test_public_answer_crossings',model.same_value,'return numeric(actual) and close(',
         "if isinstance(actual, dict): actual = actual['value']\n    return numeric(actual) and close("),
        ('test_public_answer_crossings',model.validate_arm,'return answers',
         "require(all(a['value'] == 'unfit' or (isinstance(a['value'], dict) == (slots(case['key'])[sid]['kind'] == 'bound')) for sid, a in answers.items()), 'answer form')\n    return answers"),
        ('test_labels_and_keys',model.label,"unicodedata.normalize('NFKC', text)",'text'),
        ('test_labels_and_keys',model.label,"' '.join(unicodedata.normalize('NFKC', text).split())","unicodedata.normalize('NFKC', text).strip()"),
        ('test_labels_and_keys',model.label,'.casefold()', '.lower()'),
        ('test_labels_and_keys',model.field_matches,'key_text(v) == key_text(expected[k])','v == expected[k]'),
        ('test_labels_and_keys',model.field_matches,'return (isinstance(actual, dict)',
         "if isinstance(actual, dict): actual = {k.casefold(): v for k,v in actual.items()}\n        expected = {k.casefold(): v for k,v in expected.items()}\n        return (isinstance(actual, dict)"),
        ('test_canonical_key_text',model.key_text,"canonical(v).decode('ascii')",'str(v)'),
        ('test_canonical_key_text',model.key_text,'if numeric(v) else None',"if numeric(v) else '7'"),
        ('test_canonical_key_text',model.locator,'and not isinstance(v, bool)',''),
        ('test_pdf_pins',model.locator,"loc['file_sha256'] in pdf_pins","'file_sha256' in loc"),
        ('test_pdf_pins',model.validate_case,".casefold().endswith('.pdf')",".endswith('.pdf')"),
        ('test_pdf_pins',model.locator,"pdf_pins is not None:","pdf_pins is not None and 'near_miss_id' not in item:"),
        ('test_pdf_pins',model.matches,"item.get('locator_match', item['locator'])","set(item.get('locator_match', item['locator'])) | ({'file_sha256'} & item['locator'].keys())"),
        ('test_sheet',model.field_matches,", 'sheet')",')'),
        ('test_alternative_kind',score.evaluate,", *esc.get('accept_kinds', [])",''),
        ('test_selection_and_provenance_cli',score.main,'a.case_ids, a.commitment_sha256','None, a.commitment_sha256'),
        ('test_selection_and_provenance_cli',score.build,'commitment_sha256=commitment_sha256)','commitment_sha256=None)'),
        ('test_selection_and_provenance_cli',score.build,'digest(canonical(cases[cid]))',"digest(canonical(cases[cid]['key']))"),
        ('test_selection_and_provenance_cli',score.build,'code_version=code_version()',"code_version='unknown'"),
        ('test_selection_and_provenance_cli',score.build,'split=splits.pop()',"split='regression'"),
        ('test_selection_and_provenance_cli',score.build,"len({p.resolve() for p in arm_dirs}) == len(arm_dirs)",'True'),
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
        ('test_swapped_ciphertext',seal.run,"require(manifest(cases, restored) == committed, 'restored keys differ from commitment')",'pass'),
        ('test_private_packet',seal.packets," and 'key' not in obj",''),
        ('test_packet_or_key_drift',seal.run,"require(manifest(cases, plain) == committed, 'packet or plaintext differs from commitment')",'pass'),
        ('test_known_ciphertext',seal.crypt,'-aes-256-cbc','-aes-128-cbc'),
        ('test_known_ciphertext',seal.crypt,"'-pbkdf2', '-iter', '100000', ",''),
        ('test_known_ciphertext',seal.crypt,"'100000'","'100001'"),
        ('test_known_ciphertext',seal.crypt,"'sha256'","'sha512'"),
        ('test_runbook_recovery',seal.crypt,"secret.hex().encode('ascii')","secret.hex().upper().encode('ascii')"),
        ('test_wrong_pin_or_key_or_set',seal.run,"require(digest(committed) == sha256, 'commitment digest differs from pin')",'pass'),
        ('test_failed_roundtrip_retains_every_plaintext',seal.run,"require(manifest(packets(packet_dir), restored) == committed, 'round-trip differs from commitment')",'pass'),
        ('test_roundtrip',seal.run,"(sealed / (cid + '.key.json')).unlink()",'pass'),
        ('test_roundtrip',seal.manifest,'sorted(cases.items())','reversed(sorted(cases.items()))'),
        ('test_wrong_pin_or_key_or_set',seal.run,"require(len(secret) == 32, 'passphrase file must contain exactly 32 raw bytes')",'pass'),
    ]


def run_test(cls, name):
    result = TestResult()
    cls(name).run(result)
    if not result.wasSuccessful(): raise AssertionError(str(result.failures + result.errors))


def schema_mutants():
    # These remove a rule in the schema, not a field in a specimen.
    near = 'properties.key.properties.near_misses'
    public = 'properties.request.properties.slots.items'
    options = 'properties.request.properties.categories.additionalProperties'
    return [
        ('case',near,'minItems',Contract,'test_schema_fixture_inventory'),
        ('case',near,'minItems',Contract,'test_malformed_fixtures'),
        ('case','$defs.nonPanel','if',Amendments,'test_confirmation_support'),
        ('case',public+'.properties.kind','enum',Contract,'test_malformed_fixtures'),
        ('case',public,'then',Contract,'test_malformed_fixtures'),
        ('case',public,'else',Contract,'test_malformed_fixtures'),
        ('case',public,'additionalProperties',Amendments,'test_public_slots'),
        ('case',options,'minItems',Amendments,'test_category_list_crossings'),
        ('case',options,'uniqueItems',Amendments,'test_category_list_crossings'),
        ('case',options+'.items','not',Amendments,'test_category_list_crossings'),
        ('arm-output','properties.slots.items.properties.locator','additionalProperties',Reports,'test_file_boundary'),
    ]


def check_schema_change(name, path, key, cls, test):
    original = model.schema; doc = deepcopy(original(name)); obj = doc
    for step in path.split('.'): obj = obj[step]
    del obj[key]
    if key == 'if': obj.update(obj.pop('then'))  # restore unconditional panel refusal
    def replacement(n): return doc if n == name else original(n)
    from .tests import test_contract
    run_test(cls,test)
    model.validator.cache_clear()
    try:
        with patch.object(model,'schema',replacement), patch.object(test_contract,'schema',replacement):
            try: run_test(cls,test)
            except AssertionError: return
    finally:
        model.validator.cache_clear()
    raise AssertionError('schema rule mutant survived: '+path+'.'+key)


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
    for name,path,key,cls,test in schema_mutants():
        check_schema_change(name,path,key,cls,test)
        if verbose: print('KILLED',test,path,key)
    print(f'schema code: {len(schema_mutants())} killed')
    for test,fn,old,new in amendment_mutants():
        cls = Reports if hasattr(Reports,test) else Amendments
        def check(cls=cls,test=test): run_test(cls,test)
        check(); kill(fn,old,new,check)
        if verbose: print('KILLED',fn.__name__,test,old)
    print(f'amendment code: {len(amendment_mutants())} killed')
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