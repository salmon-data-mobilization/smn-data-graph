"""A checked scored predecessor, a pinned decision, a named measure, and a fresh release."""

import json
import sys
from pathlib import Path

import duckdb
import pytest

from cohort import recipe, release as rc, release_index, release_rc3 as scored
from cohort.release_package import write_package
from test_release import write_csv, write_json

GR = {'role': 'age_basis_value', 'iri': 'https://w3id.org/smn/GilbertRichAgeNotation'}
TYPE = {'role': 'property_class', 'iri': 'https://w3id.org/smn/Abundance'}


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    root = tmp_path
    common = dict(dataset_version='toy-edition', production_stock_code='88', production_stock_name='Example', broodyr='2017')
    write_csv(root/'summary.csv', [dict(common, aged42='27', aged52='17', unaged='19')])
    write_csv(root/'detail.csv', [dict(common, age='42', returnyr='2021', run_size_type='toy', age_comp_method='toy')])
    template = (Path(__file__).parent/'fixtures/mapping-recipe.toml').read_text(encoding='utf-8')
    path = root/'recipe.toml'
    path.write_text(template.replace('SUMMARY_PIN', rc.sha(root/'summary.csv')).replace('DETAIL_PIN', rc.sha(root/'detail.csv')), encoding='utf-8')
    prior = root/'prior'
    prior.mkdir()
    declaration = recipe.load(path)
    declaration['measure'][0].pop('terms')  # The predecessor has no mapping.
    rows, proofs, *_ = recipe.extract(declaration, root)
    stock = rows[0]['stock']
    monkeypatch.setattr(scored, 'SYSTEM', {stock: 'Toy region'})
    obs = []
    for raw, proof in zip(rows, proofs, strict=True):
        row = rc.typed_d1({k: str(raw[k]) for k in rc.FIELDS})
        row.update(row_id=rc.row_id(row, 'observations'), recipe_evidence=json.dumps(dict(proof, stock=stock, year=row['brood_year'],
                   column=row['source_column'], age=row['age'] or ''), sort_keys=True, separators=(',', ':')),
                   value_lexical=raw['value'], censor_reason=None, evidence_status='single_read', evidence_basis='toy basis',
                   authority='toy authority', citation='toy book', contested_by='none', rights='PSC',
                   holds=';'.join(sorted(scored.HOLDS)), assumptions='prior-rule' if raw['age'] else 'none', source_flags='none')
        obs.append(row)
    names = [rc.RENAMES.get(k, k) for k in rc.FIELDS] + ['age_european', *rc.COMMON, 'source_flags']
    types = [rc.D1_TYPES.get(k, 'VARCHAR') for k in rc.FIELDS] + ['VARCHAR']*(len(names)-len(rc.FIELDS))
    for table, batch in [('observations', obs), ('native_only', [])]:
        scored.write_observations(prior, table, (names, types, []), batch)
    window = dict(population=stock, brood_year=2017, age='1.2', stage='toy window', winter_ordinal=1, variable='toy index',
                  statistic='toy mean', source='toy series', status='covered', row_id='', evidence_status='single_read',
                  evidence_basis='toy basis', authority='toy authority', citation='toy book', contested_by='none',
                  rights='PSC', holds='local-only', assumptions='none')
    window['row_id'] = rc.row_id(window, 'exposures')
    with duckdb.connect() as db:
        db.sql('SELECT '+', '.join(f'? AS "{k}"' for k in window), params=list(window.values())).write_parquet(str(prior/'exposures.parquet'))
    inventory = [dict(stock=stock, status='accepted', rows_by_source_status={'provisional': 2})]
    tables = release_index.tables_at(prior)
    joined, withheld = scored.audit(tables, inventory, scored.domain())
    old = dict(profile=scored.PROFILE, assumptions={'prior-rule':'Toy prior statement.'}, rights={'PSC':'Toy rights.'},
               questions=[], join=joined, native_only=withheld)
    write_json(prior/'inventory.json', inventory)
    write_json(prior/'join.json', joined)
    write_package(prior/'sdp', tables, old['rights'], old['assumptions'], dataset=old['profile'])
    write_json(prior/'manifest.json', dict(old, counts=release_index.counts(prior, old), outputs=rc.tree(prior)))
    rc.check(prior)
    write_csv(root/'rules.csv', [dict(id='prior-rule', table='observations', predicate="source_column='aged42'", statement='Toy prior statement.', kind='', terms='', ruled_by=''),
                                dict(id='new-rule', table='observations', predicate="source_column='aged42'", statement='Toy inference.',
                                     kind='coordinator-inference', terms=json.dumps([TYPE]), ruled_by='toy ruling')])
    return root


def derive(root, monkeypatch, **options):
    prior, out, rules, path = (root/n for n in ('prior','derived','rules.csv','recipe.toml'))
    args = {'measure':'aged', 'profile':'toy-derived', 'trusted-manifest-sha256':rc.sha(prior/'manifest.json'),
            'assumptions-sha256':rc.sha(rules), 'recipe-sha256':rc.sha(path), **options}
    monkeypatch.setattr(sys, 'argv', ['release', 'derive-mappings', *map(str, (prior, root, out, rules, path)),
                                     *(word for k,v in args.items() for word in ('--'+k, v))])
    rc.main()
    return out


def test_checked_derivation(inputs, monkeypatch):
    before = rc.tree(inputs/'prior')
    out = derive(inputs, monkeypatch)
    monkeypatch.setattr(sys, 'argv', ['release', 'check', str(out)])
    rc.main()
    assert rc.tree(inputs/'prior') == before
    old, new = [rc.by_key(rc.records(p/'observations.parquet'), 'source_column') for p in (inputs/'prior', out)]
    assert new['unaged'] == old['unaged']
    proof = json.loads(old['aged42']['recipe_evidence'])
    assert json.loads(new['aged42']['recipe_evidence']) == dict(proof, terms=[GR])
    assert new['aged42'] == dict(old['aged42'], assumptions='new-rule;prior-rule', recipe_evidence=new['aged42']['recipe_evidence'])
    m = rc.read_json(out/'manifest.json')
    assert m['assumption_evidence']['new-rule']['terms'] == [TYPE]
    assert (m['prior_manifest_sha256'], m['measure_id'], m['inputs']) == (
        before['manifest.json'], 'aged', {'assumptions.csv':rc.sha(inputs/'rules.csv'), 'recipe.toml':rc.sha(inputs/'recipe.toml')})


@pytest.mark.parametrize(('fault','error'), [
    ('pin','mapping input pin mismatch'), ('tree','predecessor output pin mismatch'), ('scope','predecessor assumption scope'),
    ('other-table','new assumption outside observations'), ('proof','predecessor recipe evidence differs'),
    ('native','release component differs'), ('missing','mapped recipe slot missing'), ('overlap','conflicting row term evidence'),
    ('measure','unknown or unmapped measure'), ('layout','expected scored release'), ('profile','expected distinct profile'),
    ('assumption','bad assumption'), ('output','fresh output'), ('duplicate','invalid ages'),
    ('empty','brood years absent'), ('prior-terms','predecessor recipe evidence differs'),
])
def test_refuse_derivation(inputs, monkeypatch, fault, error):
    root = inputs
    old = root/'prior/manifest.json'
    recipe_path = root/'recipe.toml'
    rules = root/'rules.csv'
    options = {}
    if fault == 'pin':
        options['recipe-sha256'] = '0'*64
    elif fault == 'tree':
        (root/'prior/extra').touch()
    elif fault == 'layout':
        write_json(old, dict(rc.read_json(old), profile='unscored'))
    elif fault == 'profile':
        options['profile'] = scored.PROFILE
    elif fault == 'measure':
        options['measure'] = 'unaged'
    elif fault == 'output':
        (root/'derived').mkdir()
    elif fault == 'prior-terms':
        # A subsequent derivation may repeat the term but cannot replace it.
        first = derive(root, monkeypatch)
        (root/'prior').rename(root/'original')
        first.rename(root/'prior')
        options['profile'] = 'toy-successor'
        recipe_path.write_text(recipe_path.read_text(encoding='utf-8').replace('GilbertRichAgeNotation', 'EuropeanAgeNotation'), encoding='utf-8')
    elif fault in ('proof','native','missing','duplicate','empty'):
        text = recipe_path.read_text(encoding='utf-8')
        replacements = {'proof':("id = 'aged'", "id = 'aged'\npending = ['toy caveat']"),
                        'native':('toy aged count', 'revised toy count'), 'missing':("ages = ['42']", "ages = ['42','52']"),
                        'duplicate':("ages = ['42']", "ages = ['42','42']"), 'empty':("code = '88'", "code = '89'")}
        recipe_path.write_text(text.replace(*replacements[fault]), encoding='utf-8')
    else:
        rows = list(rc.records(rules))
        if fault == 'scope':
            rows[0]['predicate'] = 'false'
        elif fault == 'overlap':
            rows[1]['terms'] = json.dumps([GR])
        elif fault == 'assumption':
            rows[1]['id'] = 'none'
        else:
            rows[1].update(table='exposures', predicate='true', kind='', terms='')
        write_csv(rules, rows)
    with pytest.raises(ValueError, match=error):
        derive(root, monkeypatch, **options)
    assert not (root/'derived/manifest.json').exists()