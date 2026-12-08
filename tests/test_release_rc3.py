"""Invented prior, oracle decisions and three-file recipe bundles. No downloaded cells."""

import json
from collections import Counter

import pytest

from cohort import release as rc, release_rc3 as candidate
from cohort.recipe_evidence import BLOCKS, STATES
from test_release import d1, intake, write_csv, write_json


def bundle(root, code, name, rows, censor, sources):
    folder = root/f'stock-{code}'
    write_csv(folder/'observations.csv', rows)
    (folder/'recipe.toml').write_text(f'[identity]\ncode="{code}"\nname="{name}"\n' + ''.join(
        f'[sources.{kind}]\npath="{src["path"]}"\nsha256="{src["sha256"]}"\n' for kind, src in sources.items()), encoding='utf-8')
    proofs, slots = [], []
    for r in rows:
        y = int(r['brood_year'])
        pending = list(BLOCKS) if r['estimand'] == 'invented restricted' else ['brood absent from summary'] if name == 'Other' else []
        proofs.append(dict(stock=r['stock'], year=y, column=r['source_column'], age=r['age'], state=STATES[r['status']],
                           records=[int(r['source_record'])] if r['source_record'] else [],
                           pending=pending, censored=str(y) in censor, flags={'return': [], 'brood': []},
                           rights='PSC', holds=sorted(candidate.HOLDS), terms=[], assumptions=[]))
        reason = censor.get(str(y))
        slots.append(dict(stock=code, year=y, column=r['source_column'], age=r['age'], stage=r['stage'], estimand=r['estimand'],
                          role='slot', status='censored' if reason else 'pending' if pending else 'matched',
                          accounted=True, excluded_reason=None, censor_reason=reason))
    (folder/'evidence.jsonl').write_text(''.join(json.dumps(p)+'\n' for p in proofs), encoding='utf-8')
    score = dict(cells=[dict(accounted=True, column='excluded_col', excluded_reason='X4', status='excluded')],
                 slots=slots, failures=[], counts=dict(slots=dict(Counter(r['status'] for r in slots))))
    score_path = root/f'score-{code}.json'
    write_json(score_path, score)
    return dict(code=code, recipe='invented.toml', pr=1, status='accepted', reason='invented gate passed', owner_role='compiler',
                reopen='changed edition', questions=['q:row'], t8_note='none', bundle=folder.name, score=score_path.name,
                scored_bundle=rc.tree(folder), score_sha256=rc.sha(score_path))


@pytest.fixture
def pinned(intake, monkeypatch):
    root = intake
    rules = root/rc.RULES
    path = rules/'holds_by_rights.csv'
    write_csv(path, [dict(r, holds=';'.join(sorted(candidate.HOLDS))) if r['rights'] == 'PSC' else r for r in rc.records(path)])
    # A prior whose two PSC age paths have the same canonical path. Another
    # target stock is present in the domain but has no realized exposure yet.
    monkeypatch.setattr(candidate, 'SYSTEM', {'PSC:99 Test': 'Invented', 'PSC:97 Eligible': 'Invented'})
    prior = root/'prior'; prior.mkdir()
    assumptions = rules/'assumptions.csv'
    previous = [dict(r, kind='', terms='', ruled_by='') for r in rc.records(assumptions)]
    write_csv(assumptions, previous + [dict(id='toy-rule', table='observations', predicate="rights='AK'", statement='Toy ruling.',
                                           kind='coordinator-inference', terms='[]', ruled_by='toy authority')])
    rc.single_build(root, rc.D2, prior, rc2=True)
    sources = {kind: dict(path=f'{rc.PSC_FETCH}/{name}', sha256=rc.sha(root/rc.PSC_FETCH/name))
               for kind, name in [('summary', rc.PSC), ('detail', rc.DETAIL)]}
    legacy = list(rc.records(root/rc.D1[0]/'observations.csv'))
    a = bundle(root, '99', 'Test', legacy, {}, sources)
    assert rc.sha(root/a['bundle']/'observations.csv') in rc.policy.LEGACY_D1
    raw = d1(stock='PSC:98 Other', source_record='2', value='12', detailed_recruit_record='')
    other = [raw, dict(raw, stage='smolt', estimand='invented restricted', age='53', source_column='test-smolt'),
             dict(raw, source=rc.DETAIL, source_column='age_count', source_record='', value='', status='source row absent'),
             dict(raw, source=rc.DETAIL, source_column='age_count', source_record='', age='63', value='', status='source row absent')]
    b = bundle(root, '98', 'Other', other, {'2016':'N'}, sources)
    write_json(root/'spec.json', dict(sources=sources, stocks={'98': dict(name='Other', censor={'2016':'N'}),
                                                            '99': dict(name='Test', censor={})}))
    write_json(root/'plan.json', dict(prior='prior', psc_refetch=rc.PSC_FETCH, spec='spec.json', stocks=[a,b]))
    write_json(root/'pins.json', rc.tree(root))
    return root


def test_repeated_release_preserves_prior_and_pairs_every_new_row(pinned, tmp_path):
    first, repeat = tmp_path/'first', tmp_path/'repeat'
    for out in (first, repeat):
        candidate.build(pinned, 'plan.json', out)
    rc.check(first, repeat)
    obs, native = (list(rc.records(first/f'{t}.parquet')) for t in ('observations', candidate.NATIVE))
    old = list(rc.records(pinned/'prior/observations.parquet'))
    for r in old:
        same, = [row for row in obs if r['row_id'] == row['row_id']]
        assert all(same[k] == v for k,v in r.items())
    assert rc.sha(first/'exposures.parquet') == rc.sha(pinned/'prior/exposures.parquet')
    blocked, = native
    assert blocked['age_european'] is None and set(json.loads(blocked['recipe_evidence'])['pending']) == BLOCKS.keys()
    assert blocked['row_id'] not in {r['row_id'] for r in obs}
    assert all(r['estimand'] != 'invented restricted' for r in obs)
    assert all(r['source_column'] != 'excluded_col' for r in obs + native)
    new = [r for r in obs + native if r['population'] == 'PSC:98 Other']
    assert Counter(r['source_status'] for r in new) == Counter(r['status'] for r in rc.records(pinned/'stock-98/observations.csv'))
    assert len(new) == len({r['row_id'] for r in new})
    assert all(r['censor_reason'] == 'N' for r in new)
    assert any('brood absent from summary' in json.loads(r['recipe_evidence'])['pending'] and r['evidence_status'] == 'reproduced' for r in new)
    m = rc.read_json(first/'manifest.json')
    expected = {'toy-rule':dict(table='observations', predicate="rights='AK'", kind='coordinator-inference', terms=[], ruled_by='toy authority')}
    assert rc.read_json(pinned/'prior/manifest.json').get('assumption_evidence') == expected
    assert m.get('assumption_evidence') == expected
    assert m['join']['outside'] == [dict(stock='PSC:98 Other', paths=2, reason='no exposure target; station ruling required')]
    assert m['native_only']['by_stock_and_reason'] == [dict(stock='PSC:98 Other', reason=r, rows=1) for r in sorted(BLOCKS)]


@pytest.mark.parametrize('mutation,why', [('prior', 'native D1 fields'), ('remove', 'prior observation'),
                                        ('unpaired', 'unpaired'), ('missing', 'pin'), ('censor', 'censor reason'),
                                        ('extra', 'outside scored slots'), ('stale', 'scored bundle')])
def test_refuse_changed_admission(pinned, tmp_path, mutation, why):
    root = pinned
    plan = rc.read_json(root/'plan.json')
    entry = plan['stocks'][0]
    bundle_dir = root/entry['bundle']
    p = bundle_dir/'observations.csv'
    rows = list(rc.records(p))
    if mutation == 'remove':
        with pytest.raises(ValueError, match=why):
            candidate.prior_coverage([{'row_id': 'prior'}], [])
        return
    if mutation in ('prior', 'stale'):
        rows[0]['value'] = '73'
        write_csv(p, rows)
    elif mutation == 'missing':
        (bundle_dir/'recipe.toml').unlink()
        (bundle_dir/'evidence.jsonl').unlink()
    elif mutation == 'unpaired':
        p = bundle_dir/'evidence.jsonl'
        p.write_text('\n'.join(p.read_text(encoding='utf-8').splitlines()[1:])+'\n', encoding='utf-8')
    elif mutation == 'censor':
        spec = rc.read_json(root/'spec.json'); spec['stocks']['99']['censor']['2016'] = 'R'
        write_json(root/'spec.json', spec)
    else:
        s = root/entry['score']; score = rc.read_json(s); slot = score['slots'].pop(); score['counts']['slots'][slot['status']] -= 1
        write_json(s, score); entry['score_sha256'] = rc.sha(s)
    if mutation not in ('missing', 'stale'):
        entry['scored_bundle'] = rc.tree(bundle_dir)
    write_json(root/'plan.json', plan)
    write_json(root/'pins.json', {k:v for k,v in rc.tree(root).items() if k != 'pins.json'})
    out = tmp_path/'new'
    with pytest.raises(ValueError, match=why if mutation != 'missing' else 'unlisted release input'):
        candidate.build(root, 'plan.json', out)
    assert not out.exists()


def test_join_does_not_shrink_to_realized_d2_paths():
    a = dict(population='Target', brood_year=2018, age_basis='Gilbert-Rich', age='42')
    b = dict(a, age='53')
    declared = dict(candidate.domain(), stocks=['Target'])
    for d1, d2 in [([a,b], [a]), ([a], [a,b])]:
        with pytest.raises(ValueError, match='bidirectional join mismatch'):
            candidate.join(d1, d2, declared)