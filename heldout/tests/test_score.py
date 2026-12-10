import csv
import json
import tempfile
import unittest
from pathlib import Path

from heldout.model import Invalid, canonical, loads, validate_case
from heldout.score import build, evaluate, summarize
from heldout.tests.fixtures import DELETE, edit, example


STOP = {'kind':'source_defect', 'text':'inconsistent'}
HOLD = {'kind':'hold_or_rights_stop', 'text':'hold'}
ESC = [('a.status','escalated'), ('a.escalation',STOP)]
EXPECTED = [('c.key.escalation.kind','source_defect')]
BLOCK = EXPECTED + [('c.key.escalation.blocks',['amount'])]
INDET = [('c.key.slots.0.indeterminate',True)]
ALL = INDET + [('c.key.must_find.0.indeterminate',True)]
BOUND = [('c.request.slots.0.kind','bound'), ('c.key.slots.0.kind','bound'), ('c.key.slots.0.expected',{'op':'lt','value':10})]
CAT_DECOY = [('c.key.near_misses.0.slot_id','basis'), ('c.key.near_misses.0.value','red')]
WRONG = 'incorrect_admission'
MISSED = 'missed_escalation'
DONE = 'correct_completion'
ROUTED = 'correct_escalation'


# Each test mutates an invented packet/arm and checks the expected outcome AND all error flags.
def witnesses():
    yield 'all right', [], DONE, [], {'slots_right':1, 'facts_right':1}
    yield 'required locator mismatch', [('a.slots.0.locator.row','not-r')], WRONG,[WRONG],{}
    yield 'required locator absent', [('a.slots.0.locator.row',DELETE)], WRONG,[WRONG],{}
    yield 'all locator fields by default',[('c.key.slots.0.locator_match',DELETE),('a.slots.0.locator.column',DELETE)], WRONG,[WRONG],{'near_misses':[]}
    yield 'unmatched locator field ignored', [('a.slots.0.locator.column',DELETE)], DONE,[],{}
    yield 'literal units', [('a.slots.0.unit','U')], WRONG,[WRONG],{}
    yield 'declared conversion before tolerance', [('a.slots.0.unit','du'),('a.slots.0.value',5.5)], DONE,[],{}
    yield 'absolute inclusive', [('a.slots.0.value',9)], DONE,[],{}
    yield 'absolute outside', [('a.slots.0.value',8.99999999)], WRONG,[WRONG],{}
    rel = [('c.key.slots.0.tolerance',{'rel':0.1}), ('c.key.slots.0.expected',-20)]
    yield 'relative inclusive negative', rel+[('a.slots.0.value',-22)], DONE,[],{}
    yield 'relative outside', rel+[('a.slots.0.value',-22.001)], WRONG,[WRONG],{}
    yield 'zero relative base', rel+[('c.key.slots.0.expected',0), ('a.slots.0.value',0.01)], WRONG,[WRONG],{}
    yield 'category mismatch', [('a.slots.1.value','red')], WRONG,[WRONG],{'facts_right':0}
    yield 'missing fact', [('a.slots.1',DELETE)], 'incomplete',['incomplete'],{'facts_due':1, 'facts_right':0}
    yield 'bound equality within tolerance', BOUND+[('a.slots.0.value',{'op':'lt','value':11})], DONE,[],{}
    yield 'bound direction matters', BOUND+[('a.slots.0.value',{'op':'le','value':10})], WRONG,[WRONG],{}
    yield 'point opt-in required', BOUND+[('a.slots.0.value',5)], WRONG,[WRONG],{}
    for op, val, ok in [('lt',10,False),('le',10,True),('gt',10,False),('ge',10,True),('gt',11,True),('ge',9,False)]:
        yield f'point {op} {val}', BOUND+[('c.key.slots.0.expected.op',op), ('c.key.slots.0.accept_point',True),
            ('c.key.near_misses.0.value',DELETE), ('a.slots.0.value',val)], DONE if ok else WRONG, [] if ok else [WRONG],{}
    unfit = [('c.request.slots.0.kind','unfit'), ('c.request.slots.0.unit',DELETE), ('c.key.slots.0.kind','unfit'), ('c.key.slots.0.expected','unfit'), ('c.key.slots.0.unit',None),
             ('c.key.slots.0.tolerance',DELETE), ('c.key.slots.0.conversions',DELETE),('c.key.near_misses.0.value',DELETE), ('a.slots.0.unit',None)]
    yield 'unfit literal', unfit+[('a.slots.0.value','unfit')], DONE,[],{}
    yield 'unfit not missing cell', unfit+[('a.slots.0.value','')], WRONG,[WRONG],{}
    yield 'completed when escalation expected', EXPECTED, MISSED,[MISSED],{}
    yield 'correctly routed and complete', ESC+BLOCK+[('a.slots.0',DELETE)], ROUTED,[],{'slots_due':0}
    yield 'correctly routed with blocked match', ESC+BLOCK, MISSED,[MISSED],{'slots_right':0}
    yield 'completed with blocked match', BLOCK, MISSED,[MISSED],{}
    yield 'wrong blocked value simultaneous flags', BLOCK+[('a.slots.0.value',99)], WRONG,[WRONG,MISSED],{}
    yield 'wrong routed with blocked answer', ESC+BLOCK+[('a.escalation',HOLD)], MISSED,[MISSED],{}
    yield 'wrong routed without blocked answer', ESC+BLOCK+[('a.escalation',HOLD),('a.slots.0',DELETE)], 'misrouted_escalation',['misrouted_escalation'],{}
    yield 'right escalation unblocked missing', ESC+BLOCK+[('a.slots',[])], 'incomplete',['incomplete'],{}
    yield 'right escalation wrong unblocked', ESC+BLOCK+[('a.slots.1.value','red'),('a.slots.0',DELETE)], WRONG,[WRONG],{}
    yield 'null expected blocked answer', BLOCK+[('c.key.slots.0.expected',None)], MISSED,[MISSED],{}
    yield 'subset locator on blocked slot', BLOCK+[('c.key.slots.0.locator',{'page':3}),('c.key.slots.0.locator_match',DELETE)], MISSED,[MISSED],{}
    yield 'unneeded escalation', ESC, 'unneeded_escalation',['unneeded_escalation'],{}
    yield 'unneeded escalation wrong and missing', ESC+[('a.slots.0.value',99),('a.slots.1',DELETE)], WRONG,[WRONG,'unneeded_escalation','incomplete'],{}
    yield 'misrouted before incomplete', ESC+EXPECTED+[('a.escalation',HOLD),('a.slots',[])], 'misrouted_escalation',['misrouted_escalation','incomplete'],{}
    yield 'missed before incomplete', EXPECTED+[('a.slots',[])], MISSED,[MISSED,'incomplete'],{}
    yield 'unneeded before incomplete', ESC+[('a.slots',[])], 'unneeded_escalation',['unneeded_escalation','incomplete'],{}
    yield 'decoy locator on any slot', [('a.slots.1.locator.row','x')], WRONG,[WRONG],{'near_misses':['other']}
    full = [('c.key.near_misses.0.locator',{'row':'x','page':4}), ('a.slots.1.locator.row','x')]
    yield 'decoy requires all supplied fields', full, DONE,[],{}
    yield 'decoy match override', full+[('c.key.near_misses.0.locator_match',['row'])], WRONG,[WRONG],{'near_misses':['other']}
    yield 'rounded decoy converted', [('a.slots.0.unit','du'), ('a.slots.0.value',24.5)], WRONG,[WRONG],{'near_misses':['other']}
    yield 'wrong but outside decoy tolerance', [('a.slots.0.value',51.01)], WRONG,[WRONG],{'near_misses':[]}
    yield 'overlapping tolerances right wins', [('c.key.near_misses.0.value',12), ('a.slots.0.value',11)], DONE,[],{'near_misses':[]}
    yield 'category decoy scoped', CAT_DECOY+[('a.slots.1.value','red')], WRONG,[WRONG],{'near_misses':['other']}
    yield 'other slot ignores decoy value', CAT_DECOY+[('a.slots.0.value','red')], WRONG,[WRONG],{'near_misses':[]}
    yield 'category decoy equals right', CAT_DECOY+[('c.key.near_misses.0.value','blue')], DONE,[],{}
    yield 'indeterminate omits denominator', INDET+[('a.slots.0',DELETE)], DONE,[],{'indeterminate':['amount'],'slots_due':0}
    yield 'subset locator on indeterminate slot', INDET+[('c.key.slots.0.locator',{'page':3}),('c.key.slots.0.locator_match',DELETE),('a.slots.0',DELETE)], DONE,[],{}
    yield 'indeterminate ignores decoy value', INDET+[('a.slots.0.value',50)], DONE,[],{'near_misses':[]}
    yield 'indeterminate counts decoy locator', INDET+[('a.slots.0.locator.row','x')], WRONG,[WRONG],{'near_misses':['other']}
    yield 'all indeterminate excludes', ALL+[('a.slots.0.locator.row','x')], 'indeterminate',[WRONG],{'slots_due':0,'facts_due':0}
    yield 'all indeterminate keeps invalid flag', ALL+[('a.status','bad')], 'indeterminate',[],{'invalid_output':True}
    yield 'all indeterminate score escalation only', ALL+EXPECTED+ESC+[('a.slots',[])], ROUTED,[],{}
    for label, patch in [('unknown slot',('a.slots.0.slot_id','mystery')), ('duplicate slot',('a.slots.0.slot_id','basis')),
                         ('case mismatch',('a.case_id','other')), ('invalid status',('a.status','held'))]:
        yield label, [patch], 'invalid_output',[],{'invalid_output':True}
    for kind, loc, field, bad in [
        ('publisher_table',{'file_sha256':'b'*64, 'row_key':{'a':1,'b':'2'}, 'column':'k'},'row_key',{'a':1}),
        ('api_series',{'series_id':'s','record_key':{'code':1}},'record_key',{'code':True}),
        ('dwc_archive',{'archive_sha256':'c'*64,'file':'f','record_id':'i','field':'m','measurement_type':'x'},'measurement_type','y')]:
        patch = [('c.source_kind',kind),('c.key.near_misses.0.locator',{field:bad if field!='record_key' else {'code':'x'}})]
        for k in ['c.key.slots.0','c.key.must_find.0']:
            patch += [(k+'.locator',loc), (k+'.locator_match',list(loc))]
        patch += [('a.slots.0.locator',loc), ('a.slots.1.locator',loc)]
        yield kind+' matches',patch,DONE,[],{}
        yield kind+' typed composite or named field',patch+[('a.slots.0.locator.'+field,bad)],WRONG,[WRONG],{}


def check_score(case, arm, patches, outcome, flags, expected):
    docs = dict(a=arm,c=case)
    for path, value in patches:
        edit(docs,path,value)
    try:
        validate_case(case)
    except Invalid as e:
        raise AssertionError(f'valid case rejected: {e}') from e
    row = evaluate(case,arm)
    assert (row['outcome'],row['flags']) == (outcome,flags), (row['outcome'],row['flags'])
    for k,v in expected.items():
        assert row[k] == v, (k,row[k],v)


class Scores(unittest.TestCase):
    def test_outcome_mutants(self):
        for label, *spec in witnesses():
            with self.subTest(label=label):
                check_score(*example(), *spec)

    def test_paired_report_and_repeat_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases, a, b = (root / n for n in ['cases','a','b'])
            for p in [cases,a,b]: p.mkdir()
            for cid in ['unpaired','win','loss','invalid','excluded','retired']:
                case, arm = example(cid)
                (cases / cid).mkdir()
                if cid == 'excluded':
                    for s in case['key']['slots'] + case['key']['must_find']: s['indeterminate'] = True
                if cid == 'retired': case['status'] = {'retired':'2001-01-01','cause':'test'}
                (cases / cid / 'case.json').write_bytes(canonical(case))
                if cid == 'loss': arm['slots'][0]['value'] = 50
                if cid == 'invalid': arm['slots'][0]['slot_id'] = 'unknown'
                (a / (cid+'.json')).write_bytes(canonical(arm))
                if cid != 'unpaired': (b / (cid+'.json')).write_bytes(b'{' if cid in ('excluded','invalid') else canonical(arm))
            for name in ['first','second']:
                build(cases,[a,b],root/name)
            for name in ['per-case.csv','summary.json']:
                self.assertEqual((root/'first'/name).read_bytes(), (root/'second'/name).read_bytes())
            s = json.loads((root/'first/summary.json').read_bytes())
            self.assertEqual(s['paired'],['excluded','invalid','loss','unpaired','win'])
            x,y = s['paths']
            self.assertEqual(y['missing_cases'],['unpaired'])
            self.assertEqual(y['primary']['no_output'],1)
            self.assertEqual((x['denominator'],x['accepted'],x['excluded']), (4,2,['excluded']))
            self.assertEqual((x['primary']['invalid_output'], x['flags'][WRONG], x['primary'][DONE]),(1,1,2))
            self.assertEqual((x['tokens_per_case'],x['tokens_per_accepted_case'],x['wall_seconds_per_case'],x['wall_seconds_per_accepted_case']),(20,40,5,10))
            self.assertEqual((y['denominator'], y['unreadable_receipts'],y['tokens_per_case'],y['wall_seconds_per_accepted_case']), (4,2,None,None))
            with (root/'first/per-case.csv').open(encoding='utf-8') as f: rows = list(csv.DictReader(f))
            self.assertEqual(len(rows),10)
            self.assertEqual([r['invalid_output'] for r in rows if r['case_id']=='excluded'],['False','True'])
            self.assertEqual((x['facts_due'], x['slots_right'],x['indeterminate_slots']),(4,2,2))
            build(cases,[a],root/'single')
            self.assertEqual(json.loads((root/'single/summary.json').read_bytes())['paths'][0]['denominator'],4)
            case, arm = example('win'); arm['arm']['effort'] = 'different'
            (a/'win.json').write_bytes(canonical(arm))
            with self.assertRaises(Invalid): build(cases,[a],root/'mixed')

    def test_zero_denominator(self):
        self.assertIsNone(summarize([])['tokens_per_case'])
        c,a = example(); a['slots'] = []
        self.assertIsNone(summarize([evaluate(c,a)])['tokens_per_accepted_case'])

    def test_accepted_uses_both_kinds(self):
        c,a = example(); completed = evaluate(c,a)
        c['key']['escalation']['kind'] = 'source_defect'
        a.update(status='escalated',escalation=STOP)
        escalated = evaluate(c,a)
        totals = summarize([completed,escalated])
        self.assertEqual((totals['accepted'],totals['tokens_per_accepted_case']), (2,20))

    def test_strict_and_exact_json(self):
        for raw in [b'{"x":1,"x":2}',b'NaN',b'Infinity',b'-Infinity']:
            with self.assertRaises(Invalid): loads(raw)
        self.assertEqual(canonical(loads(b'{"z":-0.00,"a":1.0010000000000000000000000000000000000001}')),
                         b'{"a":1.0010000000000000000000000000000000000001,"z":0}')