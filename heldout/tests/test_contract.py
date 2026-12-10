"""Apply one invalid input change at a time to a valid witness of each document shape."""

import unittest
from copy import deepcopy
from pathlib import Path

from heldout.model import Invalid, schema, validate, validate_arm, validate_case
from heldout.tests.fixtures import DELETE, edit, example


def rejects(check, obj):
    try:
        check(obj)
    except Invalid:
        return
    raise AssertionError('invalid fixture survived')


def structural():
    """Traverse all schema branches exercised by the valid shape, including local refs."""
    case, arm = example()
    retired = deepcopy(case); retired['status'] = {'retired':'2001-01-01','cause':'test'}
    bound = deepcopy(case); s = bound['key']['slots'][0]
    bound['key']['provenance'].update(dissent=['toy note'], support_notes=['toy note'])
    bound['key']['escalation'].update(kind='source_defect', accept_kinds=['coordinator_ruling'], blocks=['basis'])
    s.update(kind='bound', expected={'op':'le','value':10}, accept_point=True, tolerance={'rel':0.1})
    m = bound['key']['near_misses'][0]; m.update(value={'op':'le','value':50},locator_match=['row'])
    stop = deepcopy(arm); stop.update(status='escalated',escalation={'kind':'source_defect','text':'test'})
    stop['slots'][0]['value'] = {'op':'le','value':10}
    seen = set()
    for name, obj in [('case',case),('case',retired),('case',bound),('arm-output',arm),('arm-output',stop)]:
        doc = schema(name)
        validate(name,obj)

        def walk(s, val, path):
            if '$ref' in s:
                yield from walk(doc['$defs'][s['$ref'].split('/')[-1]], val, path)
            for sub in s.get('allOf',[]): yield from walk(sub,val,path)
            for sub in s.get('oneOf',[]):
                # Only visit schemas applicable to this kind of specimen.
                if 'const' in sub and val != sub['const']: continue
                if sub.get('type') == 'object' and not isinstance(val,dict): continue
                if '$ref' in sub and sub['$ref'].endswith('/bound') and not isinstance(val,dict): continue
                yield from walk(sub,val,path)
            if path and 'type' in s and s['type'] != 'null':
                yield path, 'wrong type', [] if not isinstance(val,list) else False
            if 'const' in s or 'enum' in s: yield path, 'closed choice', '__bad__'
            if 'const' in s.get('not', {}): yield path, 'reserved value', s['not']['const']
            if 'minLength' in s: yield path,'empty string',''
            if 'pattern' in s: yield path,'invalid pattern','?'
            if 'maxLength' in s: yield path,'too long','0'*65
            if 'format' in s: yield path,'invalid date','2001-35-88T00:00:00Z'
            if 'minimum' in s: yield path,'below minimum',-1
            if 'exclusiveMinimum' in s: yield path,'not positive',0
            if 'minProperties' in s: yield path,'empty object',{}
            if 'maxProperties' in s: yield path,'two tolerances',{'abs':1,'rel':1}
            if isinstance(val,dict):
                prefix = path+'.' if path else ''
                for k in s.get('required',[]): yield prefix+k,'required',DELETE
                if s.get('additionalProperties') is False: yield prefix+'extra','extra field',1
                for k, v in val.items():
                    sub = s.get('properties',{}).get(k,s.get('additionalProperties',{}))
                    if isinstance(sub,dict): yield from walk(sub,v,prefix+k)
            if isinstance(val,list):
                if 'minItems' in s: yield path,'empty array',[]
                if s.get('minItems', 0) > 1: yield path, 'below minimum items', val[:s['minItems'] - 1]
                if s.get('uniqueItems') and val: yield path,'duplicate array item',val+val
                if val and 'items' in s: yield from walk(s['items'],val[0],path+'.0')

        for path, kind, value in walk(doc,obj,''):
            tag = (name,path,kind)
            if tag in seen: continue
            seen.add(tag)
            mutated = deepcopy(obj)
            edit(mutated,path,value)
            yield '/'.join(tag), lambda m=mutated, n=name: rejects(lambda x:validate(n,x),m)

    # Exercise both public shapes, including the conditional unit rules and the old private kinds.
    for label, index, field, value in [
        ('quantity requires unit', 0, 'unit', DELETE), ('category forbids unit', 1, 'unit', 'u'),
        ('private number', 0, 'kind', 'number'), ('private bound', 0, 'kind', 'bound'),
        ('private unfit', 1, 'kind', 'unfit'),
    ]:
        mutated = deepcopy(case)
        edit(mutated, f'request.slots.{index}.{field}', value)
        yield 'case/request.slots/'+label, lambda m=mutated: rejects(lambda x:validate('case',x),m)


def semantic():
    for name, changes in [
        ('root object',None),
        ('safe ID', [('case_id','id\n')]),
        ('timestamp impossible', [('inputs.0.retrieved_utc','2000-09-31T12:00:00Z')]),
        ('slot or fact needed',[('key.slots',[]),('key.must_find',[])]),
        ('slot IDs unique across sections',[('key.must_find.0.slot_id','amount')]),
        ('blocks known',[('key.escalation.blocks',['mystery'])]),
        ('no block without escalation',[('key.escalation.blocks',['amount'])]),
        ('duplicate blocks',[('key.escalation.kind','source_defect'),('key.escalation.blocks',['amount','amount'])]),
        ('distinct decoy IDs',[('key.near_misses',example()[0]['key']['near_misses']*2)]),
        ('confirmation panel slot',[('split','confirmation'),('key.slots.0.support','panel')]),
        ('confirmation panel fact',[('split','confirmation'),('key.must_find.0.support','panel')]),
        ('at least one near-miss',[('key.near_misses',[])]),
        ('must-find categorical',[('key.must_find.0.kind','number')]),
        ('numeric unit',[('key.slots.0.unit',None)]),
        ('category unit',[('key.must_find.0.unit','u')]),
        ('quantity tolerance needed',[('key.slots.0.tolerance',DELETE)]),
        ('no categorical tolerance',[('key.must_find.0.tolerance',{'abs':0})]),
        ('no categorical conversions',[('key.must_find.0.conversions',{'X':1})]),
        ('accept point only on bound',[('key.slots.0.accept_point',True)]),
        ('unknown expected not marked',[('key.slots.0.expected',None)]),
        ('numeric expectation',[('key.slots.0.expected','10')]),
        ('bound expectation',[('key.slots.0.kind','bound')]),
        ('unfit literal',[('key.slots.0.kind','unfit'),('key.slots.0.unit',None),('key.slots.0.conversions',DELETE),('key.slots.0.tolerance',DELETE),('key.near_misses.0.value',DELETE)]),
        ('closed category list exists',[('request.categories',{})]),
        ('right category listed',[('key.must_find.0.expected','green')]),
        ('source-specific locator names',[('key.slots.0.locator.other','value')]),
        ('locator match exists',[('key.slots.0.locator_match',['absent'])]),
        ('cell locator complete',[('key.slots.0.locator.column',DELETE)]),
        ('locator page positive integer',[('key.slots.0.locator.page',0)]),
        ('locator nonempty label',[('key.slots.0.locator.row','')]),
        ('decoy value needs slot_id',[('key.near_misses.0.slot_id',DELETE)]),
        ('decoy slot_id exists',[('key.near_misses.0.slot_id','other')]),
        ('numeric decoy distinct at tolerance boundary',[('key.near_misses.0.value',11)]),
        ('numeric decoy typed',[('key.near_misses.0.value','50')]),
        ('category decoy typed',[('key.near_misses.0.slot_id','basis')]),
    ]:
        c,_ = example()
        if changes is None: c = []
        for path, value in changes or []: edit(c,path,value)
        yield name, lambda c=c:rejects(validate_case,c)
    for field, bad in [('row_key',{}),('row_key',{'x':False}),('file_sha256','bad')]:
        c,_ = example(); c['source_kind']='publisher_table'
        for s in c['key']['slots']+c['key']['must_find']:
            s.update(locator={'row_key':{'x':'ok'},'file_sha256':'a'*64,'column':'c'},locator_match=['row_key'])
        c['key']['near_misses'][0]['locator']={'column':'decoy'}
        validate_case(c); c['key']['slots'][0]['locator'][field]=bad
        yield f'composite or hash {field} {bad}',lambda c=c:rejects(validate_case,c)
    for kind,loc in [
        ('api_series',{'series_id':'fake','record_key':{'x':'1'}}),
        ('publisher_table',{'file_sha256':'b'*64,'row_key':{'x':'1'},'column':'c'}),
        ('dwc_archive',{'archive_sha256':'b'*64,'file':'f','record_id':'1','field':'x'}),
    ]:
        c,_ = example(); c['source_kind'] = kind
        for s in c['key']['slots']+c['key']['must_find']:
            s.update(locator=deepcopy(loc)); del s['locator_match']
        c['key']['near_misses'][0]['locator'] = {next(iter(loc)): 'c'*64 if kind != 'api_series' else 'another'}
        validate_case(c)
        for field in loc:
            m = deepcopy(c); del m['key']['slots'][0]['locator'][field]
            yield kind+' requires '+field,lambda m=m:rejects(validate_case,m)
    for name, changes in [('arm root',None),('completed with escalation',[('escalation',{'kind':'source_defect','text':'test'})]),
            ('escalated without escalation',[('status','escalated')])]:
        c,a = example()
        if changes is None: a = []
        for path,val in changes or []: edit(a,path,val)
        yield name,lambda a=a,c=c:rejects(lambda x:validate_arm(c,x),a)


class Contract(unittest.TestCase):
    def test_schema_fixture_inventory(self):
        pinned = Path(__file__).with_name('schema-fixtures.txt').read_text(encoding='utf-8').splitlines()
        self.assertEqual(sorted(label for label, _ in structural()), pinned)

    def test_malformed_fixtures(self):
        for label, check in [*structural(),*semantic()]:
            with self.subTest(label=label): check()