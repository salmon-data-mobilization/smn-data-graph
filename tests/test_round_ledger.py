import csv
import json

import pytest

from scripts.round_ledger import FIELDS,validate


def test_sparse_zero_and_incomplete_receipts(tmp_path):
    def run(**values):
        path=tmp_path/'example.csv'
        with path.open('w',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=FIELDS); w.writeheader(); w.writerow(dict(round=99,**values))
        return validate(path)
    assert run()[0]['round']=='99'
    with pytest.raises(ValueError): run(defects_after_merge_known='0')
    v=dict(role_tokens='8',coordinator_tokens='4',coordinator_share='1/3',defects_after_merge_known='0')
    v['evidence_locator']=json.dumps(dict.fromkeys(v,'invented#closed receipts and check'))
    assert run(**v)
    for changes in (dict(coordinator_share='0.33'),dict(role_tokens='unknown',missing_reason='{"role_tokens":"withheld by screen"}'),dict(role_tokens='-1')):
        with pytest.raises(ValueError): run(**dict(v,**changes))