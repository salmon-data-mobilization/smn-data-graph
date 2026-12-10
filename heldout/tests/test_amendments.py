"""Independent case, answer, and on-disk report witnesses; invented data only."""

import csv
import hashlib
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from heldout import model, score
from heldout.tests.fixtures import example


def slot_case(kind, public_kind):
    """Vary a private answer without deriving its public declaration from that answer."""
    c, a = example()
    slot = c['key']['slots'][0]
    slot['kind'] = kind
    slot['expected'] = {'number': 10, 'bound': {'op': 'le', 'value': 10},
                        'category': 'red', 'unfit': 'unfit'}[kind]
    if kind in ('category', 'unfit'):
        slot['unit'] = None
        del slot['tolerance'], slot['conversions']
    del c['key']['near_misses'][0]['value']
    if public_kind == 'category':
        c['request']['slots'][0] = {'slot_id': 'amount', 'kind': 'category'}
        c['request']['categories']['amount'] = ['red', 'blue']
    return c, a


class Amendments(unittest.TestCase):
    def test_decoy_collision(self):
        c, a = example(); slot = c['key']['slots'][0]; miss = c['key']['near_misses'][0]
        for loc, override in [({'page':3}, None), (slot['locator'], None), ({'page':3,'row':'x'}, ['page'])]:
            miss['locator'] = loc
            if override: miss['locator_match'] = override
            with self.assertRaisesRegex(model.Invalid,'collides'): model.validate_case(c)
        miss.pop('locator_match'); slot['locator_match'] = ['page','table']
        for loc in [{'row':'x','page':3}, {**slot['locator'],'column':'neighbour'}]:
            miss['locator'] = loc; model.validate_case(c)
            self.assertEqual(score.evaluate(c,a)['outcome'], 'correct_completion')
        # A key locator at an indeterminate slot alone is not a collision.
        slot.update(indeterminate=True, locator={**slot['locator'],'row':'alone'})
        miss['locator'] = {'row':'alone'}; model.validate_case(c)

    def test_value_only(self):
        c,a = example(); miss = c['key']['near_misses'][0]; del miss['locator']
        model.validate_case(c)
        for value, hits in [(10,[]), (50,['other']), (70,[])]:
            a['slots'][0]['value'] = value
            self.assertEqual(score.evaluate(c,a)['near_misses'], hits)
        a['slots'][0]['value'] = 10; a['slots'][1]['value'] = 50
        self.assertEqual(score.evaluate(c,a)['near_misses'], [])
        miss.update(slot_id='basis', value='red'); a['slots'][1]['value'] = 'red'
        self.assertEqual(score.evaluate(c,a)['near_misses'], ['other'])
        c['key']['must_find'][0]['indeterminate'] = True
        with self.assertRaises(model.Invalid): model.validate_case(c)
        miss.update(slot_id='amount', value=50, locator_match=['row'])
        with self.assertRaises(model.Invalid): model.validate_case(c)
        del miss['value']; del miss['locator_match']
        with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_regression_url(self):
        c,_ = example(); c['inputs'][0]['url'] = 'file:///invented/manifest.json'
        for split in ['development','confirmation']:
            c['split'] = split
            with self.assertRaises(model.Invalid): model.validate_case(c)
        c['split'] = 'regression'; model.validate_case(c)
        for bad in ['file://host/share','file:relative']:
            c['inputs'][0]['url'] = bad
            with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_public_slots(self):
        for bad in [[], [{'slot_id':'amount','kind':'quantity','unit':'u'}]*2,
                    [{'slot_id':'x','kind':'quantity','unit':'u'}]]:
            c,_ = example(); c['request']['slots'] = bad
            with self.assertRaises(model.Invalid): model.validate_case(c)
        for change in [{'slot_id':'x'}, {'blocks':True}, {'support':'external'}, {'indeterminate':False}]:
            c,_ = example(); c['request']['slots'][0].update(change)
            with self.assertRaises(model.Invalid): model.validate_case(c)
        c,_ = example(); c['request']['slots'].reverse(); model.validate_case(c)
        c['request']['slots'].append({'slot_id':'other','kind':'quantity','unit':'u'})
        with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_public_mapping(self):
        for kind in ('number', 'bound'):
            c, _ = slot_case(kind, 'quantity')
            model.validate_case(c)
            c['request']['slots'][0]['unit'] = 'other unit'
            with self.assertRaises(model.Invalid): model.validate_case(c)
            c, _ = slot_case(kind, 'category')
            with self.assertRaises(model.Invalid): model.validate_case(c)
        c, _ = slot_case('category', 'quantity')
        c['key']['slots'][0].update(expected=None, indeterminate=True)
        with self.assertRaises(model.Invalid): model.validate_case(c)
        for public_kind in ('category', 'quantity'):
            c, _ = slot_case('unfit', public_kind)
            if public_kind == 'quantity': c['request']['slots'][0]['unit'] = 'any declared unit'
            model.validate_case(c)
            c['key']['slots'][0]['unit'] = 'u'
            with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_public_answer_crossings(self):
        forms = {'number': (10, 'u'), 'bound': ({'op': 'le', 'value': 10}, 'u'),
                 'unfit': ('unfit', None), 'category': ('red', None)}
        for public_kind, kinds in [('quantity', ('number', 'bound', 'unfit')), ('category', ('category', 'unfit'))]:
            packets = set()
            for key_kind in kinds:
                c, a = slot_case(key_kind, public_kind)
                model.validate_case(c)
                packets.add(model.canonical({k: v for k, v in c.items() if k != 'key'}))
                for answer_kind in kinds:
                    with self.subTest(public=public_kind, key=key_kind, answer=answer_kind):
                        value, unit = forms[answer_kind]
                        a['slots'][0].update(value=value, unit=unit)
                        row = score.evaluate(c, a)
                        self.assertEqual(row['outcome'], 'correct_completion' if key_kind == answer_kind else 'incorrect_admission')
                        self.assertEqual((row['slots_right'], row['slots_due']), (int(key_kind == answer_kind), 1))
                if key_kind == 'unfit':
                    a['slots'][0].update(value='unfit', unit='u')
                    self.assertEqual(score.evaluate(c, a)['outcome'], 'incorrect_admission')
            self.assertEqual(len(packets), 1)

    def test_category_list_crossings(self):
        for options, valid in [(['red', 'blue'], True), (None, False), ([], False), (['red'], False),
                               (['red', 'blue', 'red'], False), (['red', 'unfit'], False)]:
            packets = set()
            for kind in ('category', 'unfit'):
                with self.subTest(options=options, key=kind):
                    c, _ = slot_case(kind, 'category')
                    lists = c['request']['categories']
                    if options is None: del lists['amount']
                    else: lists['amount'] = options
                    packets.add(model.canonical({k: v for k, v in c.items() if k != 'key'}))
                    if valid: model.validate_case(c)
                    else:
                        with self.assertRaises(model.Invalid): model.validate_case(c)
            self.assertEqual(len(packets), 1)

    def test_category_list_ids(self):
        c, _ = example()
        lists = c['request']['categories']
        del lists['basis']  # missing must-find list, even without a fixed answer
        c['key']['must_find'][0].update(expected=None, indeterminate=True)
        with self.assertRaises(model.Invalid): model.validate_case(c)
        lists['basis'] = ['blue', 'red']
        model.validate_case(c)
        for extra in ('amount', 'unknown'):
            lists[extra] = ['blue', 'red']
            with self.assertRaises(model.Invalid): model.validate_case(c)
            del lists[extra]

    def test_category_options_exact(self):
        c, _ = example()
        c['request']['categories']['basis'] = ['blue', 'BLUE', 'Unfit']
        fact = c['key']['must_find'][0]
        for expected in ('blue', 'BLUE', 'Unfit'):
            fact['expected'] = expected
            model.validate_case(c)
        for expected in ('green', 'Blue', ' blue ', 'unfit'):
            fact['expected'] = expected
            with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_confirmation_support(self):
        c,_ = example(); c['split'] = 'confirmation'
        for section in ['slots','must_find']:
            slot = c['key'][section][0]; slot.update(support='panel',indeterminate=True)
            model.validate_case(c); slot['indeterminate'] = False
            with self.assertRaises(model.Invalid): model.validate_case(c)
            slot['indeterminate'] = True

    def test_labels_and_keys(self):
        for f in ['row','table','column','file','field','sheet']:
            self.assertTrue(model.field_matches(f,'  Ａ\t STRAẞE  ','a strasse'))
            self.assertFalse(model.field_matches(f,'ab','a b'))
        for f in ['row_key','record_key']:
            self.assertTrue(model.field_matches(f,{'v':7,'x':'  Ｋ  '},{'v':'7','x':'k'}))
            self.assertFalse(model.field_matches(f,{'V':7},{'v':'7'}))
            self.assertFalse(model.field_matches(f,{'v':False},{'v':'false'}))
        self.assertFalse(model.field_matches('record_id','a','A'))
        c,a = example(); a['slots'][0]['locator']['row'] = ' Ｒ '; self.assertEqual(score.evaluate(c,a)['outcome'],'correct_completion')
        c['key']['near_misses'][0]['locator'] = {'row':' Ｒ '}
        with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_pdf_pins(self):
        c,a = example(); pin = c['inputs'][0]['sha256']; c['inputs'][0]['path'] = 'one.pdf'
        model.validate_case(c); slot = c['key']['slots'][0]; del slot['locator_match']; slot['locator']['file_sha256'] = pin
        model.validate_case(c); self.assertEqual(score.evaluate(c,a)['outcome'],'incorrect_admission')
        c['inputs'].append({**c['inputs'][0], 'path':'two.PDF','sha256':'b'*64})
        items = [slot, c['key']['must_find'][0], c['key']['near_misses'][0]]
        for item in items: item['locator']['file_sha256'] = pin
        model.validate_case(c)
        for item in items:
            del item['locator']['file_sha256']
            with self.assertRaises(model.Invalid): model.validate_case(c)
            item['locator']['file_sha256'] = 'c'*64
            with self.assertRaises(model.Invalid): model.validate_case(c)
            item['locator']['file_sha256'] = pin
        a['slots'][0]['locator']['file_sha256'] = 'b'*64
        self.assertEqual(score.evaluate(c,a)['outcome'],'incorrect_admission')
        slot['locator_match'] = ['page','row']; model.validate_case(c)
        self.assertEqual(score.evaluate(c,a)['outcome'],'correct_completion')
        del items[-1]['locator']; model.validate_case(c)

    def test_sheet(self):
        c,a = example(); c['source_kind'] = 'publisher_table'
        loc = {'row_key':{'k':'1'},'column':'quantity','file_sha256':'a'*64}
        for item,answer in zip(c['key']['slots'] + c['key']['must_find'], a['slots']):
            del item['locator_match']; item['locator'] = loc.copy(); answer['locator'] = deepcopy(loc)
        c['key']['near_misses'][0]['locator'] = {'column':'other'}; model.validate_case(c)
        c['key']['slots'][0]['locator']['sheet'] = 'Ｓ 1 '
        model.validate_case(c); self.assertEqual(score.evaluate(c,a)['outcome'],'incorrect_admission')
        a['slots'][0]['locator']['sheet'] = 's  1'; self.assertEqual(score.evaluate(c,a)['outcome'],'correct_completion')
        c,_ = example(); c['key']['slots'][0]['locator']['sheet'] = 'extra'
        with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_canonical_key_text(self):
        for field,kind,loc in [('row_key','publisher_table',{'file_sha256':'a'*64,'column':'v'}),
                               ('record_key','api_series',{'series_id':'invented'})]:
            c,a = example(); c['source_kind'] = kind
            for item,answer in zip(c['key']['slots'] + c['key']['must_find'], a['slots']):
                item.update(locator={**loc,field:{'k':'7'}}, locator_match=[field]); answer['locator'] = deepcopy(item['locator'])
            c['key']['near_misses'][0]['locator'] = {field:{'k':'decoy'}}; model.validate_case(c)
            slot = c['key']['slots'][0]; answer = a['slots'][0]['locator']
            for raw in [b'7',b'7.0',b'7e0']:
                answer[field]['k'] = model.loads(raw)
                self.assertEqual(score.evaluate(c,a)['outcome'],'correct_completion')
            for value in ['7.0','007',True,False,None]:
                answer[field]['k'] = value
                self.assertEqual(score.evaluate(c,a)['outcome'],'incorrect_admission')
            for value in [True,False,None]:
                slot['locator'][field]['k'] = value
                with self.assertRaises(model.Invalid): model.validate_case(c)
            slot['locator'][field]['k'] = '7.0'; answer[field]['k'] = '7.0'; model.validate_case(c)
            self.assertEqual(score.evaluate(c,a)['outcome'],'correct_completion')
            answer[field]['k'] = model.loads(b'7.0'); self.assertEqual(score.evaluate(c,a)['outcome'],'incorrect_admission')

    def test_alternative_kind(self):
        c,a = example(); esc = c['key']['escalation']; esc.update(kind='source_defect',accept_kinds=['coordinator_ruling'],blocks=['amount'])
        c['key']['provenance']['dissent'] = ['Both steps fit this invented case.']; model.validate_case(c)
        a.update(status='escalated',escalation={'kind':'coordinator_ruling','text':'stop'})
        self.assertEqual(score.evaluate(c,a)['outcome'],'missed_escalation')
        del a['slots'][0]; self.assertEqual(score.evaluate(c,a)['outcome'],'correct_escalation')
        a['slots'].clear(); self.assertEqual(score.evaluate(c,a)['outcome'],'incomplete')
        esc['kind'] = 'coordinator_ruling'
        with self.assertRaises(model.Invalid): model.validate_case(c)

    def test_receipts(self):
        c,a = example(); ok = a['receipt'].copy()
        for receipt in [None, {**ok,'tokens':'20'}, {**ok,'get_usage':''}]:
            if receipt is None: del a['receipt']
            else: a['receipt'] = receipt
            row = score.evaluate(c,a); s = score.summarize([row]); self.assertTrue(row['receipt_unreadable'])
            self.assertEqual((row['outcome'],s['unreadable_receipts'],s['missing_receipts']),('correct_completion',1,int(receipt is None)))
            for k in ['tokens','wall_seconds']:
                for rate in ['case','accepted_case']: self.assertIsNone(s[f'{k}_per_{rate}'])
        a['receipt'] = {**ok,'tokens':None}; row = score.evaluate(c,a); s = score.summarize([row])
        self.assertEqual((row['outcome'],s['unreadable_receipts'],s['wall_seconds_per_case']), ('correct_completion',0,5))
        self.assertEqual((s['token_receipts'],s['tokens_total'],s['tokens_per_case']), (0,None,None))
        a['receipt'] = ok; rows = [score.evaluate(c,a),row]; s = score.summarize(rows)
        self.assertEqual((s['tokens_total'],s['token_receipts'],s['tokens_per_case'],s['wall_seconds_per_case']), (20,1,None,5))
        rows.append(score.evaluate(c,score.ABSENT)); s = score.summarize(rows)
        self.assertEqual((s['readable_receipts'],s['wall_seconds_total'],s['token_receipts'],s['tokens_total']), (2,10,1,20))
        self.assertIsNone(s['wall_seconds_per_case']); self.assertIsNone(s['tokens_per_accepted_case'])


class Reports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.root = Path(tmp.name)
        self.cases = self.root/'cases'; self.arm = self.root/'arm'; self.arm.mkdir()
        for cid in ['a','b','c']:
            case,arm = example(cid); p = self.cases/cid; p.mkdir(parents=True)
            (p/'case.json').write_bytes(model.canonical(case)); (self.arm/(cid+'.json')).write_bytes(model.canonical(arm))

    def test_file_boundary(self):
        _,a = example('b'); sample = model.canonical(a)
        for i,(old,new) in enumerate([(b'"row":"r"',br'"row":"\ud800"'),
                                     (b'"row":"r"',b'"row":'+b'{"k":'*600+b'0'+b'}'*600),
                                     (b'"wall_seconds":5',b'"wall_seconds":1e400000000'),
                                     (b'"value":10',b'"value":1e400000000'),
                                     (b'"row":"r"',b'"row":{"one":{"two":"r"}}')]):
            raw = sample.replace(old,new,1); self.assertNotEqual(raw,sample); (self.arm/'b.json').write_bytes(raw)
            out = self.root/str(i); score.build(self.cases,[self.arm],out)
            with (out/'per-case.csv').open(encoding='utf-8') as f: rows = list(csv.DictReader(f))
            self.assertEqual([r['outcome'] for r in rows], ['correct_completion','invalid_output','correct_completion'])
            self.assertEqual(rows[1]['receipt_unreadable'], 'True' if i < 4 else 'False')

    def test_parse_limits(self):
        for raw in [b'1e301', b'1e-301', b'1'+b'0'*301, b'['*65+b'0'+b']'*65]:
            with self.assertRaises(model.Invalid): model.loads(raw)
        for raw in [b'1e300',b'1e-300',b'['*64+b'0'+b']'*64]: model.loads(raw)
        with self.assertRaises(UnicodeError): model.loads(br'{"\ud800":1}')

    def test_missing_and_invalid(self):
        c,_ = example('c'); c['key']['slots'][0]['indeterminate'] = c['key']['must_find'][0]['indeterminate'] = True
        (self.cases/'c/case.json').write_bytes(model.canonical(c)); (self.arm/'c.json').unlink()
        (self.arm/'b.json').unlink(); (self.arm/'a.json').write_bytes(b'{'); (self.arm/'note').touch()
        out = self.root/'report'; score.build(self.cases,[self.arm],out); s = json.loads((out/'summary.json').read_bytes())['paths'][0]
        self.assertEqual((s['denominator'],s['accepted'],s['missing_cases'],s['excluded'],s['unmatched_files']), (2,0,['b','c'],['c'],['note']))
        self.assertEqual((s['primary']['no_output'],s['primary']['invalid_output'],s['missing_receipts']), (1,1,2))
        with (out/'per-case.csv').open(encoding='utf-8') as f: rows = list(csv.DictReader(f))
        self.assertEqual([(r['slots_due'],r['facts_due'],r['slots_right'],r['facts_right']) for r in rows], [('1','1','0','0'),('1','1','0','0'),('0','0','0','0')])
        self.assertEqual((rows[-1]['outcome'],rows[-1]['no_output']), ('indeterminate','True'))
        self.assertEqual((s['wall_seconds_total'],s['readable_receipts']), (None,0))

    def test_selection_and_provenance_cli(self):
        pin = 'b'*64; out = self.root/'report'
        with patch.object(sys,'argv',['score',str(self.cases),str(self.arm),'--out',str(out),'--case-ids','b','a','--commitment-sha256',pin]): score.main()
        s = json.loads((out/'summary.json').read_bytes()); self.assertEqual((s['paired'],s['active_cases'],s['split']), (['a','b'],3,'development'))
        self.assertEqual(s['paths'][0]['unmatched_files'],['c.json']); self.assertEqual(s['commitment_sha256'],pin)
        self.assertEqual(s['case_sha256'],{cid:hashlib.sha256(model.canonical(example(cid)[0])).hexdigest() for cid in ['a','b']})
        self.assertRegex(s['code_version'],r'^[a-f0-9]{64}$'); self.assertEqual(s['code_version'],score.code_version())
        for ids in [['a','a'],['typo']]:
            with self.assertRaises(model.Invalid): score.build(self.cases,[self.arm],self.root/'bad',ids)
        with self.assertRaises(model.Invalid): score.build(self.cases,[self.arm,self.arm/'..'/'arm'], self.root/'twice')