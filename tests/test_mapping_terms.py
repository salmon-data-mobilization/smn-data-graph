"""Invented assignments; the exact term bytes come from a released vocabulary."""

import pytest
import json

import duckdb
from pyoxigraph import RdfFormat, Store
from rdflib import Graph, SH, URIRef

from cohort import recipe
from cohort import mapping_terms, release_mappings
from test_recipe import invented
from test_rdf_view import REGISTER, iri, project, query, question, release, sha256_file

SMN = 'https://w3id.org/smn/'
GR = dict(role='age_basis_value', iri=SMN+'GilbertRichAgeNotation')
EU = dict(role='age_basis_value', iri=SMN+'EuropeanAgeNotation')
STAGE = dict(role='constraint_value', iri='http://vocab.nerc.ac.uk/collection/S11/current/S1173/')
PROP = dict(role='property_class', iri=SMN+'Abundance')


def test_measure_terms(tmp_path):
    r = invented(tmp_path)
    m = r['measure'][-1]
    m.update(id='expanded', terms=[GR])
    obs, proofs, *_ = recipe.extract(r, tmp_path)
    assert [p['terms'] for p in proofs] == [[GR] if o['stage'] == 'recruit' else [] for o in obs]
    for invalid, error in [([GR['iri']], 'term-structure'), ([dict(GR, role='basis')], 'term-role'),
                           ([dict(GR, iri=GR['iri'].replace('https:', 'http:'))], 'term-not-subject'),
                           ([EU, GR], 'term-role'), ([dict(STAGE, iri=STAGE['iri'].replace('http:', 'https:'))], 'term-not-subject'),
                           ([dict(STAGE, iri=STAGE['iri']+'1/')], 'term-not-subject')]:
        m['terms'] = invalid
        with pytest.raises(ValueError, match=error):
            recipe.validate(r)
    m['terms'] = []
    recipe.validate(r)
    m['terms'] = [GR]
    del m['id']
    with pytest.raises(ValueError, match='requires an id'):
        recipe.validate(r)


def test_snapshot_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(mapping_terms, 'ROOT', tmp_path)
    for path in mapping_terms.PINS:
        dest = tmp_path/path
        dest.parent.mkdir()
        dest.write_bytes(b'')
    mapping_terms.subjects.cache_clear()
    try:
        with pytest.raises(ValueError, match='term-snapshot-pin'):
            mapping_terms.subjects()
    finally:
        mapping_terms.subjects.cache_clear()


def test_named_slots(tmp_path):
    conf = invented(tmp_path)
    other, expanded = conf['measure']
    other.update(id='other', terms=[PROP]); expanded.update(id='expanded', terms=[GR])
    from unittest.mock import patch
    with patch.object(recipe, 'load', return_value=conf):
        slots = release_mappings.measure_slots(None, tmp_path, 'expanded')
    assert slots and all(p['terms'] == [GR] and r['stage'] == 'recruit' for r, p in slots.values())


def test_no_mapping_bytes(tmp_path):
    release(tmp_path/'r')
    project(tmp_path/'r', tmp_path/'v')
    assert sha256_file(tmp_path/'v') == 'b38fd2cc4d5d3b10da84fa59a8acda801e1140624a8ab66d39da30c9d77f4287'


def shape_targets(store, slug, shape):
    g = Graph().parse(REGISTER/'shapes'/f'{slug}.ttl')
    target = g.value(URIRef(f'urn:smn:shape:{slug}:{shape}'), SH.target)
    return {r['this'].value for r in query(store, str(g.value(target, SH.select)))}


def mapped_release(root, version, mapped):
    folder = root/version
    release(folder)
    src = folder/'observations.parquet'
    cases = [('inferred', [], 'A-toy'), ('declared', [EU], 'B-toy'), ('alternative', [GR], 'B-toy'),
             ('inferred-other-role', [EU], 'C-toy'), ('one', [PROP, STAGE], 'none'), ('two', [], 'none')]
    with duckdb.connect() as db:
        db.read_parquet(str(src)).filter("row_id='measured fish'").create('template')
        db.execute('CREATE TABLE obs AS SELECT *, \'1.3\' age_european FROM template LIMIT 0')
        for rid, terms, ruled in cases:
            proof = dict(records=[3], pending=[], terms=terms if mapped else [])
            db.execute('INSERT INTO obs SELECT * REPLACE (? AS row_id, ? AS recipe_evidence, ? AS assumptions), \'1.3\' FROM template',
                       [rid, json.dumps(proof), ruled if mapped else 'none'])
        db.table('obs').write_parquet(str(src))
    path = folder/'manifest.json'
    manifest = json.loads(path.read_bytes())
    manifest['profile'] = version
    manifest['assumptions']['C-toy'] = 'Separate quantity rule.'
    manifest['assumption_evidence'] = {'A-toy': dict(kind='coordinator-inference', terms=[EU]),
                                       'B-toy': dict(kind='', terms=[]),
                                       'C-toy': dict(kind='coordinator-inference', terms=[PROP])}
    manifest['outputs'][src.name] = sha256_file(src)
    path.write_text(json.dumps(manifest), encoding='utf-8')
    dest = root/(version+'.nq')
    project(folder, dest)
    return dest


def test_mapping_scope(tmp_path):
    store = Store()
    for version, mapped in [('mapped', True), ('plain', False)]:
        store.load(path=mapped_release(tmp_path, version, mapped), format=RdfFormat.N_QUADS)
    def obs(version, row):
        return iri.obs('cohort', version, 'observations', row)
    assert shape_targets(store, 'smolt-abundance', 'Record') == {obs('mapped', 'one')}
    assert {r['row'].value for r in query(store, 'SELECT ?row WHERE { ?row sosa:observedProperty/iadopt:hasProperty/rdf:type smn:Abundance }')} == {
        obs('mapped', x) for x in ('one', 'inferred-other-role')}
    assert not query(store, f'''ASK {{ <{obs('mapped','one')}> sosa:observedProperty ?v . <{obs('plain','one')}> sosa:observedProperty ?v }}''')
    answers = question(store, 'age-basis')
    assert len(answers) == 1
    one, = answers
    assert shape_targets(store, 'age-basis', 'Record') == {one['item'].value}
    assert query(store, f"ASK {{ <{one['field'].value}> dct:isPartOf <{obs('mapped', 'inferred')}> }}")
    assert one['ruling'].value == iri.code('assumption', 'A-toy')
    inferred = question(store, 'inference-ruling')
    assert {(r['item'].value, r['ruling'].value) for r in inferred} == {
        (one['item'].value, one['ruling'].value), (obs('mapped','inferred-other-role'), iri.code('assumption','C-toy'))}
    for rid, term in [('alternative', GR), ('declared', EU), ('inferred', EU)]:
        values = list(query(store, f'''SELECT ?value WHERE {{ ?a dct:subject/dct:isPartOf <{obs('mapped',rid)}> ; rdf:value ?value }}'''))
        assert len(values) == 1
        value, = values
        assert value['value'].value == term['iri']
        assert query(store, f'''ASK {{ ?a dct:subject/dct:isPartOf <{obs('mapped',rid)}> ; dct:source <{iri.code('age-basis','European F.O')}> }}''')


def test_assumption_file(tmp_path):
    import csv
    path = tmp_path/'rules.csv'
    rows = [dict(id='old', table='exposures', predicate='true', statement='Toy caution.',
                 ruled_by='author', terms='', kind=''),
            dict(id='new', table='observations', predicate='true', statement='Toy rule.',
                 ruled_by='decision X', terms=json.dumps([EU]), kind='coordinator-inference')]
    def read():
        with path.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
        return release_mappings.decisions(path, dict(assumptions={'old':'Toy caution.'}))
    _, statements, evidence = read()
    assert statements == {'old':'Toy caution.', 'new':'Toy rule.'}
    assert evidence == {'new': dict(kind='coordinator-inference', terms=[EU], ruled_by='decision X', predicate='true', table='observations')}
    rows[1]['kind'] = 'coordinator opinion'
    with pytest.raises(ValueError, match='unknown assumption kind'):
        read()
    rows[1].update(kind='coordinator-inference', ruled_by='')
    with pytest.raises(ValueError, match='attributed inference'):
        read()
    rows.pop()
    for k in ('terms','kind'):
        del rows[0][k]
    assert read()[2] == {}
    rows[0]['statement'] = 'Different.'
    with pytest.raises(ValueError, match='predecessor assumption changed'):
        read()


def test_conflicting_sources(tmp_path):
    folder = tmp_path/'r'
    release(folder)
    src = folder/'observations.parquet'
    with duckdb.connect() as db:
        db.read_parquet(str(src)).create('obs')
        db.execute('UPDATE obs SET recipe_evidence=?', [json.dumps(dict(records=[], pending=[], terms=[GR]))])
        db.table('obs').write_parquet(str(src))
    path = folder/'manifest.json'
    manifest = json.loads(path.read_bytes())
    manifest.update(assumption_evidence={'A-toy':dict(kind='', terms=[EU])})
    manifest['outputs'][src.name] = sha256_file(src)
    path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError, match='conflicting row term evidence'):
        project(folder, tmp_path/'v')