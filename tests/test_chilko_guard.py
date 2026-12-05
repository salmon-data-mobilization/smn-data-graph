import hashlib
import json
import subprocess
import sys

import duckdb
import pytest
from pyoxigraph import RdfFormat, Store

from cohort import recipe_evidence, survival
from cohort.chilko import write_csv
from cohort.chilko_guard import answer, discovery_graph
from cohort.d1_join import records
from cohort.release import FIELDS, RENAMES, sha
from cohort.release_package import USE
from cohort.release_rules import PSC, row_id


@pytest.fixture(autouse=True)
def invented_legacy_pins(monkeypatch):
    monkeypatch.setattr(recipe_evidence, 'LEGACY_PARQUET', set())


def fixture_release(folder, *, hold=None, omit=False, wrong_basis=False, zero=False):
    """Invented counts, but the same grain and policy fields as RC2."""
    parquet = folder / 'observations.parquet'
    cols = ('population brood_year source source_version source_record source_column unit value rights holds row_id '
            'evidence_status evidence_basis authority citation contested_by assumptions source_flags '
            'stage estimand age age_basis event_year_basis event_year source_status uncertainty method_detail '
            'detailed_recruit_record').split()
    types = {'brood_year': 'INTEGER', 'source_record': 'INTEGER', 'value': 'DECIMAL(38,12)',
             'event_year': 'INTEGER', 'detailed_recruit_record': 'INTEGER'}
    with duckdb.connect() as db:
        db.execute('CREATE TABLE observations (' + ', '.join(f'{col} {types.get(col, "VARCHAR")}' for col in cols) + ')')
        for year, values in [(2000, (None, 2, 3, 4, 5, 6)), (2001, (0 if zero else 100, 2, 3, 4, None, None))]:
            for i, value in enumerate(values):
                if omit and year == 2001:
                    continue
                col = ['total_broodyr_age1_smolt', 'recruits_age32', 'recruits_age42', 'recruits_age52',
                       'recruits_age62', 'recruits_age72'][i]
                identity = row_id(dict(source=PSC, source_version='2026.05.07', source_record=year,
                                       source_column=col), 'observations')
                db.execute('INSERT INTO observations VALUES (' + ','.join('?' for _ in cols) + ')', [
                    'PSC:7 Chilko', year, PSC, '2026.05.07', year, col, 'fish', value, 'PSC',
                    hold if hold is not None and year == 2001 and i == 5 else 'local-only;redistribution-unconfirmed',
                    identity, 'no_value' if value is None else 'reproduced',
                    'synthetic evidence', 'Pacific Salmon Commission', 'synthetic cell citation', 'none', 'none', 'none',
                    'recruit' if i else 'smolt', 'returning recruits' if i else 'outmigrants', col[-2:] if i else '1',
                    ('European F.O' if wrong_basis else 'Gilbert-Rich') if i else 'years rearing in freshwater',
                    'return' if i else 'outmigration',
                    year + (i + 2 if i else 2), 'source NA' if value is None else 'provisional',
                    'not supplied', None, None,
                ])
        db.execute('COPY observations TO ? (FORMAT PARQUET)', [str(parquet)])
    manifest = {'outputs': {parquet.name: hashlib.sha256(parquet.read_bytes()).hexdigest()}, 'code_commit': 'a' * 40,
                'use': USE, 'rights': {'PSC': 'Local provisional cohort work only.'}}
    content = json.dumps(manifest).encode()
    recipe_evidence.LEGACY_PARQUET.add(manifest['outputs'][parquet.name])
    (folder / 'manifest.json').write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def request(pin, **changes):
    return dict({'release': pin, 'population': 'PSC:7 Chilko', 'year_basis': 'brood_year',
                 'brood_years': [2000, 2001], 'estimand': 'marine_age1', 'comparison': 'akenhead_table_1'}, **changes)


def component_bundle(folder, pending=None, mismatch=None, omit=None):
    """Pair the invented release's native fields, changing only the requested condition."""
    bundle = folder/'export'
    bundle.mkdir()
    rows, proofs = [], []
    for row in records(folder/'observations.parquet'):
        raw = {k: row[RENAMES.get(k, k)] for k in FIELDS if k != omit}
        selected = raw['stage'] == 'smolt' and raw['brood_year'] == 2001
        if selected and mismatch:
            raw[mismatch] += 1
        rows.append(raw)
        proofs.append(dict(stock=raw['stock'], year=raw['brood_year'], age=raw['age'], column=raw['source_column'],
                           records=[raw['source_record']], state='NA' if raw['value'] is None else 'value',
                           pending=[pending] if selected and pending else []))
    write_csv(bundle/'observations.csv', rows)
    (bundle/'recipe.toml').write_text(f'[sources.invented]\npath="{PSC}"\nsha256="{"a" * 64}"\n')
    (bundle/'evidence.jsonl').write_text(''.join(json.dumps(p) + '\n' for p in proofs))
    pins = {p.name: sha(p) for p in bundle.iterdir()}
    return bundle, hashlib.sha256(json.dumps(pins, sort_keys=True).encode()).hexdigest()


@pytest.mark.parametrize('pending,blocked', [(None, False), ('brood absent from summary', False),
                                             ('smolt age and outmigration year', True), ('hatchery release inclusion', True)])
def test_recipe_service_checks_each_brood(tmp_path, pending, blocked):
    pin = fixture_release(tmp_path)
    legacy = answer(tmp_path, pin, request(pin))['cohorts']
    recipe_evidence.LEGACY_PARQUET.clear()
    bundle, host = component_bundle(tmp_path, pending=pending)
    cohorts = answer(tmp_path, pin, request(pin), recipe_export=bundle, recipe_pin=host)['cohorts']
    expected = dict(brood_year=2001, status='blocked', value=None,
                    abstained=[dict(stock='PSC:7 Chilko', reason=pending, rows=1)])
    assert cohorts == ([legacy[0], expected] if blocked else legacy)


@pytest.mark.parametrize('fault,message', [('no export', 'host-pinned'), ('no host pin', 'host-pinned'),
                                          ('wrong host pin', 'component evidence pin mismatch'),
                                          ('value', 'component differs'), ('missing evidence', 'evidence.jsonl')])
def test_recipe_service_refuses_unverified_components(tmp_path, fault, message):
    pin = fixture_release(tmp_path)
    recipe_evidence.LEGACY_PARQUET.clear()
    bundle, host = component_bundle(tmp_path, mismatch='value' if fault == 'value' else None)
    if fault == 'missing evidence':
        (bundle/'evidence.jsonl').unlink()
    if fault == 'no export':
        bundle = None
    if fault == 'wrong host pin':
        host = 'b' * 64
    if fault == 'no host pin':
        host = None
    with pytest.raises(FileNotFoundError if fault == 'missing evidence' else ValueError, match=message):
        answer(tmp_path, pin, request(pin), recipe_export=bundle, recipe_pin=host)


@pytest.mark.parametrize('fault,message', [('value', 'component differs'), ('event_year', 'component differs'),
                                          ('evidence pin', 'differs from release inputs'), ('header', 'incomplete D1')])
def test_release_cells_verify_component_bundle(tmp_path, fault, message):
    fixture_release(tmp_path)
    recipe_evidence.LEGACY_PARQUET.clear()
    bundle, _ = component_bundle(tmp_path, mismatch=fault if fault in ('value', 'event_year') else None,
                                 omit='uncertainty' if fault == 'header' else None)
    manifest = tmp_path/'manifest.json'
    contents = json.loads(manifest.read_bytes())
    pins = {f'export/{p.name}': sha(p) for p in bundle.iterdir()}
    if fault == 'evidence pin':
        pins['export/evidence.jsonl'] = 'b' * 64
    manifest.write_text(json.dumps(dict(contents, inputs=pins)))
    with pytest.raises(ValueError, match=message):
        survival.release_cells(tmp_path, bundle)


def test_keeps_partial_bound_but_refuses_a_different_estimand(tmp_path):
    pin = fixture_release(tmp_path)
    result = answer(tmp_path, pin, request(pin))
    assert result['comparison']['status'] == 'incompatible_estimand'
    assert result['release']['manifest_sha256'] == pin
    missing, partial = result['cohorts']
    assert (missing['status'], missing['value'], missing['null_reason']) == ('no_estimate', None, 'missing denominator')
    assert (partial['status'], partial['value'], partial['bound']) == ('partial', '0.090000000000', 'lower')
    assert partial['components_missing'] == ['recruits_age62', 'recruits_age72']
    assert len({row['row_id'] for row in partial['evidence']}) == 6
    assert partial['holds'] == ['local-only', 'redistribution-unconfirmed']


def test_hold_on_null_component_prevents_derived_disclosure(tmp_path):
    pin = fixture_release(tmp_path, hold='care')
    result = answer(tmp_path, pin, request(pin, brood_years=[2001]))
    assert result['cohorts'] == [{'brood_year': 2001, 'status': 'blocked', 'value': None,
                                  'reason': 'local use not allowed'}]


def test_zero_is_observed_but_cannot_be_a_denominator(tmp_path):
    pin = fixture_release(tmp_path, zero=True)
    row, = answer(tmp_path, pin, request(pin, brood_years=[2001]))['cohorts']
    assert (row['status'], row['value'], row['bound'], row['null_reason']) == ('no_estimate', None, None, 'zero denominator')
    assert row['evidence'][-1]['evidence_status'] == 'reproduced'


def test_missing_brood_inside_release_is_not_out_of_scope(tmp_path):
    pin = fixture_release(tmp_path, omit=True)
    with pytest.raises(ValueError, match='missing or duplicate'):
        answer(tmp_path, pin, request(pin))


def test_preserves_out_of_scope_requests_without_substitution(tmp_path):
    pin = fixture_release(tmp_path)
    row, = answer(tmp_path, pin, request(pin, brood_years=[2040], comparison='none'))['cohorts']
    assert row == {'brood_year': 2040, 'status': 'out_of_release', 'value': None}


def test_rejects_age_basis_even_if_source_column_looks_right(tmp_path):
    pin = fixture_release(tmp_path, wrong_basis=True)
    with pytest.raises(ValueError, match='age basis'):
        answer(tmp_path, pin, request(pin))


def test_changed_manifest_and_parquet_do_not_replace_the_host_pin(tmp_path):
    pin = fixture_release(tmp_path)
    alternate = tmp_path / 'substitute'
    alternate.mkdir()
    wrong_pin = fixture_release(alternate, zero=True)
    with pytest.raises(ValueError, match='manifest pin mismatch'):
        answer(alternate, pin, request(pin))
    with pytest.raises(ValueError, match='not admitted'):
        answer(alternate, pin, request(wrong_pin))


@pytest.mark.parametrize('changes', [{'year_basis': 'return_year'}, {'population': 'Chilko'}, {'brood_years': [True]},
                                    {'brood_years': [2000, 2000]}, {'use': 'publish'},
                                    {'estimand': 'comparison_all_recruits_age1'}, {'comparison': 'latest'}])
def test_refuses_requests_outside_the_typed_contract_before_opening_release(tmp_path, changes):
    with pytest.raises(ValueError):
        answer(tmp_path, 'b' * 64, request('b' * 64, **changes))


def test_cli_rejects_duplicate_fields_without_echoing_request(tmp_path):
    result = subprocess.run([sys.executable, '-m', 'cohort.chilko_guard', str(tmp_path),
                             '--trusted-manifest-sha256', 'a' * 64], check=False, capture_output=True,
                            input=b'{"release":"first-secret-marker","release":"second-secret-marker"}')
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout) == {'status': 'rejected', 'reason': 'invalid request or release evidence'}


def test_discovery_distinguishes_age_matched_from_all_ages_without_observations():
    store = Store()
    data = discovery_graph()
    assert data and data == discovery_graph()
    store.load(input=data, format=RdfFormat.N_QUADS)
    rows = store.query('''
        PREFIX dct: <http://purl.org/dc/terms/>
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
        SELECT ?id ?role ?field WHERE { GRAPH ?scope {
            ?estimand skos:notation ?id ; dct:hasPart ?slot .
            ?slot dct:type ?role ; dct:identifier ?field .
            VALUES ?id { "marine_age1" "comparison_all_recruits_age1" }
        } }
    ''')
    slots = [(row['id'].value, row['role'].value.rsplit(':', 1)[-1], row['field'].value) for row in rows]
    assert len(slots) == 20  # 5+1 vs. 13+1, independent of the implementation's registry.
    assert {field for _, role, field in slots if role == 'denominator'} == {'total_broodyr_age1_smolt'}
    assert ('comparison_all_recruits_age1', 'numerator', 'recruits_age64') in slots
    assert ('marine_age1', 'numerator', 'recruits_age64') not in slots
    assert not bool(store.query('ASK { GRAPH ?g { ?s <http://www.w3.org/ns/prov#wasDerivedFrom> ?o } }'))