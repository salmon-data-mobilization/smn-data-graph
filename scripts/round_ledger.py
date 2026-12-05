"""Validate an evidence-located, sparse round ledger; never infer missing metrics."""
import argparse
import csv
import json
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

FIELDS = ('round window_start_utc window_end_utc brett_touches coordinator_tokens role_tokens coordinator_share '
          'defects_before_merge defects_after_merge_known incorrect_admissions missed_escalations identical_rebuild_pairs '
          'd1_rows d2_rows populations sources source_kinds manual_steps_scripted recipes_unassisted_num recipes_unassisted_den '
          'shadow_status heldout_status evidence_locator missing_reason notes').split()
MEASURES = FIELDS[1:-3]
GAPS = {'unknown','not applicable','not run'}


def check(ok,message):
    if not ok: raise ValueError(message)


def validate(path):
    with path.open(encoding='utf-8',newline='') as f:
        reader=csv.DictReader(f); check(reader.fieldnames==FIELDS,'unexpected ledger header'); rows=list(reader)
    seen=set()
    for r in rows:
        check(None not in r and None not in r.values(),'ragged row')
        number=int(r['round']); check(number>0 and number not in seen,'duplicate or invalid round'); seen.add(number)
        refs=json.loads(r['evidence_locator'] or '{}'); gaps=json.loads(r['missing_reason'] or '{}')
        check(isinstance(refs,dict) and isinstance(gaps,dict) and set(refs)|set(gaps)<=set(MEASURES),'unrecognized evidence field')
        times={}; values={}
        for k in MEASURES:
            v=r[k]
            if v in GAPS or not v:
                check(not v or gaps.get(k),'missing reason required'); continue
            check(k not in gaps and isinstance(refs.get(k),str) and '#' in refs[k] and refs[k].split('#',1)[1].strip(),'per-field locator required')
            if k in ('window_start_utc','window_end_utc'):
                t=datetime.fromisoformat(v); check(t.tzinfo and t.utcoffset()==timezone.utc.utcoffset(t),'UTC time required'); times[k]=t
            elif k=='coordinator_share':
                values[k]=Fraction(v); check(0<=values[k]<=1,'invalid share')
            elif k.endswith('_status'):
                check(v in {'passed','failed','partial','indeterminate'},'unknown status')
            else:
                check(v.isascii() and v.isdecimal(),'nonnegative integer required'); values[k]=int(v)
        if len(times)==2: check(times['window_start_utc']<=times['window_end_utc'],'reversed window')
        if 'coordinator_share' in values:
            check({'coordinator_tokens','role_tokens'}<=values.keys(),'incomplete receipts')
            n=values['coordinator_tokens']; total=n+values['role_tokens']; check(total and values['coordinator_share']==Fraction(n,total),'inconsistent share')
        if 'recipes_unassisted_num' in values: check(values['recipes_unassisted_num']<=values.get('recipes_unassisted_den',-1),'invalid recipe fraction')
    return sorted(rows,key=lambda r:int(r['round']))


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('ledger',type=Path); args=p.parse_args()
    cols=['round','brett_touches','coordinator_share','identical_rebuild_pairs','defects_after_merge_known']
    print('\t'.join(cols))
    for r in validate(args.ledger): print('\t'.join(r[c] or '—' for c in cols))


if __name__=='__main__': main()