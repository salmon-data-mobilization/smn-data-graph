"""Invented data only. Neither URLs nor input paths are opened."""

from copy import deepcopy


LOC = {'page': 3, 'table': 'K', 'row': 'r', 'column': 'c'}
HASH = 'a' * 64
UTC = '2001-02-03T04:05:06Z'


def example(cid='toy'):
    slot = dict(slot_id='amount', kind='number', expected=10, unit='u', tolerance={'abs': 1},
                conversions={'du': 2}, locator=LOC.copy(), locator_match=['page', 'row'], support='external', indeterminate=False)
    fact = dict(slot_id='basis', kind='category', expected='blue', unit=None, locator=LOC.copy(),
                locator_match=['page'], support='deterministic', indeterminate=False)
    key = dict(slots=[slot], must_find=[fact], near_misses=[dict(near_miss_id='other', locator={'row': 'x'}, value=50, slot_id='amount')],
               escalation=dict(kind='none', blocks=[], reason=''),
               provenance=dict(key_authors=[dict(model='test', family='toy', role='author')], dissent=[], support_notes=[]))
    case = dict(case_id=cid, split='development', source_kind='pdf_table', status='active',
                request=dict(text='Read the invented cell.', target='amount', population_or_unit='test unit', years=[2001], categories={'basis': ['blue', 'red']},
                             slots=[dict(slot_id='amount', kind='quantity', unit='u'), dict(slot_id='basis', kind='category')]),
                inputs=[dict(path='test.csv', sha256=HASH, url='https://example.invalid/test', retrieved_utc=UTC)],
                provenance=dict(seeded_from='fresh', fixed_utc=UTC), key=key)
    arm = dict(case_id=cid, arm=dict(model='toy', effort='test', harness='toy', brief_sha256=HASH), status='completed',
               escalation=None, receipt=dict(tokens=20, wall_seconds=5, get_usage='invented units'), slots=[
                   dict(slot_id=s['slot_id'], value=s['expected'], unit=s['unit'], locator=deepcopy(s['locator'])) for s in [slot, fact]])
    return case, arm


def edit(obj, path, value):
    """Apply a single dotted-path mutation, supporting deletions and list indexes."""
    parts = path.split('.')
    for p in parts[:-1]:
        obj = obj[int(p) if isinstance(obj, list) else p]
    k = int(parts[-1]) if isinstance(obj, list) else parts[-1]
    if value is DELETE:
        del obj[k]
    else:
        obj[k] = deepcopy(value)


DELETE = object()