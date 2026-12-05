import json
import shutil
from types import SimpleNamespace

import duckdb
import pytest

from cohort import d1_join, recipe, recipe_evidence as policy, release, slice, survival
from cohort.chilko import write_csv
from test_recipe import invented, replace_rows


P2, P3 = 'smolt age and outmigration year', 'hatchery release inclusion'


def export(tmp, monkeypatch, pending=()):
    conf = invented(tmp)
    m = conf['measure'][-1]
    del m['compare'], m['witness']
    m.update(source='detail', column='num_recruits', pending=list(pending))
    detail = [r for _, r in recipe.records(tmp/'detail.csv')]
    replace_rows(tmp, conf, 'detail', [*detail, dict(detail[0], age='52', returnyr='2005', num_recruits='NA')])
    # The executor supplies both CSV and JSONL. Write just the source-pin
    # section of its copied declaration for this invented in-memory recipe.
    path = tmp/'input.toml'
    path.write_text('\n'.join(f'[sources.{k}]\npath="{s["path"]}"\nsha256="{s["sha256"]}"'
                              for k,s in conf['sources'].items()), encoding='utf-8')
    monkeypatch.setattr(recipe, 'load', lambda _: conf)
    folder = tmp/'export'
    monkeypatch.setattr('sys.argv', ['recipe', str(path), str(tmp), str(folder)])
    recipe.main()
    return folder


@pytest.mark.parametrize('pinned,missing', [
    (False, ('evidence.jsonl', 'recipe.toml')), (True, ()),
    (True, ('evidence.jsonl',)), (True, ('recipe.toml',)),
])
def test_manifest_cannot_replace_recipe_evidence(tmp_path, monkeypatch, pinned, missing):
    folder = export(tmp_path, monkeypatch, [P2])
    bundle = policy.Export(folder)
    obs_pin = bundle.pins['observations.csv']
    (folder/'manifest.json').write_text(json.dumps(dict(inputs=bundle.sources, outputs={'observations.csv': obs_pin})))
    monkeypatch.setattr(policy, 'LEGACY_D1', {obs_pin} if pinned else set())
    for name in missing:
        (folder/name).unlink()
    out = tmp_path/'slice'
    if missing:
        with pytest.raises(FileNotFoundError, match=missing[0]):
            slice.build(folder, out, 'invented')
        assert not out.exists()
    else:
        slice.build(folder, out, 'invented')
        assert json.loads((out/'manifest.json').read_bytes())['recipe_inputs'] == bundle.pins
        with duckdb.connect() as db:
            proofs = db.execute('SELECT recipe_evidence FROM read_parquet(?)', [str(out/'cohort.parquet')]).fetchall()
        assert any(P2 in json.loads(proof)['pending'] for proof, in proofs)


@pytest.mark.parametrize('pending', [[P2], [P3], ['brood absent from summary']])
def test_native_join_release_and_survival(tmp_path, monkeypatch, pending):
    folder = export(tmp_path, monkeypatch, pending)
    x = policy.Export(folder)
    out = tmp_path/'slice'
    slice.build(folder, out, 'invented')
    assert json.loads((out/'manifest.json').read_bytes())['recipe_inputs'] == x.pins
    with duckdb.connect() as db:
        states = db.execute('select obs_iri,source_status,recipe_evidence from read_parquet(?)',
                            [str(out/'cohort.parquet')]).fetchall()
        repeat = tmp_path/'repeat'
        slice.build(folder, repeat, 'invented')
        assert (repeat/'cohort.parquet').read_bytes() == (out/'cohort.parquet').read_bytes()
    assert {r[1] for r in states} == set(policy.STATES) and len({r[0] for r in states}) == len(x.pairs)
    assert any(json.loads(r[2])['pending'] == pending for r in states)
    age_rows = [(r,p) for r,p in x.pairs if r['age_basis'] in d1_join.FULL_AGES]
    report = d1_join.compare([r for r,_ in age_rows], x.pairs)
    assert report['ok'] == (P2 not in pending)
    denied = policy.Abstentions()
    rows = list(release.d1_rows(tmp_path, SimpleNamespace(d1=[folder.name]), denied))
    blocked = pending[0] in (P2, P3)
    assert len(rows) == len(x.pairs) - (len(age_rows) if blocked else 0)
    assert denied.report() == ([dict(stock=age_rows[0][0]['stock'], reason=pending[0], rows=len(age_rows))] if blocked else [])
    # A release cannot claim membership merely by copying a slot key. Exercise
    # the actual typed component reader using the same invented export.
    row, proof = age_rows[0]
    with duckdb.connect() as db:
        cols, args = [], []
        for k,v in row.items():
            cols.append(f'CAST(? AS {release.D1_TYPES.get(k,"VARCHAR")}) AS {release.RENAMES.get(k,k)}')
            args.append(v or None)
        obs = tmp_path/'observations.parquet'
        db.execute('COPY (SELECT '+','.join(cols)+", 'none' AS source_flags) TO ? (FORMAT PARQUET)", [*args,str(obs)])
    (tmp_path/'manifest.json').write_text(json.dumps(dict(outputs={obs.name:recipe.digest(obs)})))
    monkeypatch.setattr(survival, 'PSC', row['source']); monkeypatch.setattr(survival, 'POPULATION', row['stock'])
    with pytest.raises(ValueError, match='evidence required'):
        survival.release_cells(tmp_path)
    if blocked:
        with pytest.raises(ValueError, match=pending[0]): survival.release_cells(tmp_path, folder)
    else:
        assert survival.release_cells(tmp_path, folder)
    (folder/'evidence.jsonl').unlink()
    with pytest.raises(FileNotFoundError): survival.release_cells(tmp_path, folder)
    with pytest.raises(FileNotFoundError): slice.build(folder, tmp_path/'missing', 'invented')
    with pytest.raises(FileNotFoundError): list(release.d1_rows(tmp_path, SimpleNamespace(d1=[folder.name])))


@pytest.mark.parametrize('change', ['missing', 'extra', 'duplicate', 'wrong source', 'missing pending'])
def test_refuses_unpaired_inputs(tmp_path, monkeypatch, change):
    folder = export(tmp_path, monkeypatch)
    evidence = folder/'evidence.jsonl'
    lines = evidence.read_text().splitlines()
    if change == 'missing': lines.pop()
    if change == 'extra': lines.append(json.dumps(dict(json.loads(lines[0]), stock='unobserved')))
    if change == 'duplicate': lines.append(lines[0])
    if change == 'missing pending':
        rec = json.loads(lines[0]); del rec['pending']; lines[0] = json.dumps(rec)
    if change == 'wrong source':
        obs = folder/'observations.csv'
        obs.write_text(obs.read_text().replace('summary.csv','undeclared.csv'))
    evidence.write_text('\n'.join(lines)+'\n')
    with pytest.raises((ValueError, KeyError)): policy.Export(folder)


def test_unpinned_observations_alone_are_not_legacy(tmp_path, monkeypatch):
    folder = export(tmp_path, monkeypatch)
    csv = folder/'observations.csv'
    for member in ('evidence.jsonl', 'recipe.toml'):
        (folder/member).unlink()
    table = tmp_path/'paths.csv'
    write_csv(table, [r for r in d1_join.records(csv) if r['age_basis'] in d1_join.FULL_AGES])
    monkeypatch.setattr('sys.argv', ['join', str(table), str(csv)])
    with pytest.raises(FileNotFoundError, match='evidence.jsonl'):
        d1_join.main()
    cfg = SimpleNamespace(d1=[folder.name])
    with pytest.raises(FileNotFoundError, match='evidence.jsonl'):
        list(release.d1_rows(tmp_path, cfg))
    monkeypatch.setattr(policy, 'LEGACY_D1', {recipe.digest(csv)})
    assert d1_join.main() == 0 and list(release.d1_rows(tmp_path, cfg))

    parquet = folder/'observations.parquet'
    with duckdb.connect() as db:
        db.execute('COPY (SELECT stock AS population, brood_year, age, age_basis FROM read_csv(?, all_varchar=true)) '
                   'TO ? (FORMAT PARQUET)', [str(csv), str(parquet)])
    (folder/'manifest.json').write_text(json.dumps(dict(outputs={parquet.name: recipe.digest(parquet)})))
    monkeypatch.setattr('sys.argv', ['join', str(table), str(parquet)])
    with pytest.raises(ValueError, match='D1 join requires'):
        d1_join.main()
    monkeypatch.setattr(policy, 'LEGACY_PARQUET', {recipe.digest(parquet)})
    assert d1_join.main() == 0


def test_recordless_slot_identity_includes_age_and_brood(tmp_path, monkeypatch):
    folder = export(tmp_path, monkeypatch)
    row, proof = next((r, p) for r, p in policy.Export(folder).pairs if r['status'] == 'source row absent')
    rows = [row, dict(row, age='1.3'), dict(row, brood_year=str(int(row['brood_year']) + 1))]
    write_csv(folder/'observations.csv', rows)
    (folder/'evidence.jsonl').write_text(''.join(json.dumps(dict(proof, age=r['age'], year=int(r['brood_year']))) + '\n'
                                               for r in rows))
    out = tmp_path/'slice'
    slice.build(folder, out, 'invented')
    with duckdb.connect() as db:
        assert db.execute('SELECT count(DISTINCT obs_iri) FROM read_parquet(?) WHERE source_record IS NULL',
                          [str(out/'cohort.parquet')]).fetchone() == (3,)


def test_event_year_alone_requires_resolved_p2():
    assert policy.reasons({'pending': [P2]}, 'event year') == [P2]


def test_sidecars_take_precedence_over_pinned_observations(tmp_path, monkeypatch, capsys):
    folder = export(tmp_path, monkeypatch, [P2])
    csv = folder/'observations.csv'
    monkeypatch.setattr(policy, 'LEGACY_D1', {recipe.digest(csv)})
    table = tmp_path/'paths.csv'
    write_csv(table, [r for r in d1_join.records(csv) if r['age_basis'] in d1_join.FULL_AGES])
    monkeypatch.setattr('sys.argv', ['join', str(table), str(csv)])
    assert d1_join.main() == 1
    assert P2 in capsys.readouterr().out
    denied = policy.Abstentions()
    list(release.d1_rows(tmp_path, SimpleNamespace(d1=[folder.name]), denied))
    assert [r['reason'] for r in denied.report()] == [P2]


@pytest.mark.parametrize('mutation', ['pending','holds','flags','censored','rights','compare'])
def test_policy_regression(tmp_path, mutation):
    base = tmp_path/'pinned'; base.mkdir()
    proof = dict(pending=[], holds=['local-only'], flags={'brood': [], 'return': []}, censored=False, rights='invented')
    (base/'evidence.jsonl').write_text(json.dumps(proof)+'\n')
    (base/'recipe.toml').write_text('[[measure]]\ncompare="exact token"\n')
    candidate = tmp_path/'candidate'; shutil.copytree(base, candidate)
    pins = {p.name:recipe.digest(p) for p in base.iterdir()}
    policy.compare_policy(candidate, base, pins)
    if mutation == 'compare':
        (candidate/'recipe.toml').write_text('[[measure]]\ncompare="decimal"\n')
    else:
        proof[mutation] = {'pending':[P2], 'holds':[], 'flags':{'brood':[{'record':2,'channel':'invented'}], 'return':[]},
                           'censored':True, 'rights':'different'}[mutation]
        (candidate/'evidence.jsonl').write_text(json.dumps(proof)+'\n')
    with pytest.raises(ValueError, match='policy regression'): policy.compare_policy(candidate, base, pins)