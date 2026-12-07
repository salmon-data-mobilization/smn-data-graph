"""Invented releases only. Assert the RDF contract rather than implementation call counts."""

import json
import tomllib
from pathlib import Path

import duckdb
import pytest
from pyoxigraph import RdfFormat, Store
from salmongraph import config, iri
from salmongraph.io.det import sha256_file

from cohort.rdf_view import project

REGISTER = Path(__file__).resolve().parents[1] / 'competency'
PREFIXES = json.loads((REGISTER / 'prefixes.json').read_bytes())
OBS = iri.obs('cohort', 'toy', 'observations', 'measured fish')
EXP = iri.obs('cohort', 'toy', 'exposures', 'window')
GRAPH = iri.named_graph('cohort', 'toy', 'cube')
NATIVE = iri.obs('cohort', 'toy', 'native_only', 'native')
OTHER = iri.obs('cohort', 'toy', 'observations', 'other')
SCALED = iri.obs('cohort', 'toy', 'observations', 'scaled')
INDEX = iri.obs('cohort', 'toy', 'observations', 'score')
PARENT, PRIMARY, RUN, PRIOR = (iri.ident('lineage', 'toy', key) for key in ('parent', 'primary', 'run', 'prior'))


def release(folder, reverse=False):
    folder.mkdir()
    with duckdb.connect() as db:
        db.execute('''create table observations as select 'measured fish' row_id, 'test/system' population,
            2101 brood_year, 'smolt' stage, 'outmigrants' estimand, '1.2' age, 'European F.O' age_basis,
            'outmigration' event_year_basis, 2103 event_year, 0.000000010::decimal(20,9) as value, 'fish' unit,
            'toy book' source, 'issue A' source_version, 3 source_record, 'counts' source_column,
            '{"records":[3,4],"pending":["toy comparison","toy coordinate"]}' recipe_evidence,
            'test' authority, 'single_read' evidence_status, 'toy short series' censor_reason,
            'toy provisional' source_status, 'Q-toy;check-toy' contested_by, 'A-toy;B-toy' assumptions,
            'big_bar_flag=toy;exclude_SR_modelling_spawners=toy; with punctuation' source_flags,
            'toy terms' rights, 'care;local-only' holds, 'extraction note' method_detail,
            ? derived_from_iri, ? primary_source_iri, ? generation_activity_iri, ? informed_by_activity_iri''',
            [PARENT, PRIMARY, RUN, PRIOR])
        db.execute('''insert into observations select * replace ('other' as row_id, NULL as value,
            'juvenile' as stage, 'Gilbert-Rich' as age_basis, 'issue B' as source_version,
            NULL as source_record, '{"records":[],"pending":["toy follow-up"]}' as recipe_evidence,
            'no_value' as evidence_status, 'no-rehost' as holds,
            NULL as censor_reason, 'none' as assumptions, 'none' as contested_by, 'none' as source_flags,
            NULL as generation_activity_iri, NULL as primary_source_iri, NULL as derived_from_iri) from observations''')
        db.execute('''create table native_only as select * replace ('native' as row_id) from observations where row_id='measured fish' ''')
        db.execute('''insert into observations select * replace ('scaled' as row_id, 'test B' as authority,
            'bundles' as unit, 'reproduced' as evidence_status, 'none' as holds) from observations where row_id='measured fish' ''')
        db.execute('''insert into observations select * replace ('score' as row_id, 'toy score' as estimand,
            'reproduced' as evidence_status, 'local-only' as holds) from observations where row_id='measured fish' ''')
        db.execute('''create table exposures as select 'window' row_id, 'toy index series' source,
            'issue C' source_version, 'toy region' region, 'test/system' population, 'ocean_winter' stage,
            2101 brood_year, '1.2' age, DATE '2103-01-01' window_start, DATE '2103-01-31' window_end,
            'pdo' variable, 'mean' statistic, 0.0::double as value, 'index' unit,
            'care;no-rehost' holds, 'reproduced' evidence_status, 'toy partial' status, 'B-toy' assumptions,
            'none' contested_by''')
        files = {}
        for t in ('observations', 'native_only', 'exposures'):
            path = folder / f'{t}.parquet'
            db.sql(f"from {t} order by row_id {'desc' if reverse else 'asc'}").write_parquet(str(path))
            files[path.name] = sha256_file(path)
    (folder / 'sdp').mkdir()
    nested = folder / 'sdp/toy.json'
    nested.write_bytes(b'{}')
    files['sdp/toy.json'] = sha256_file(nested)
    manifest = dict(profile='toy', use='toy descriptive use', rights={'toy terms': 'A toy rights statement.'},
                    assumptions={'A-toy': 'A toy convention.', 'B-toy': 'A toy caution.'}, outputs=files)
    (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')


def query(store, text):
    return store.query(text, prefixes=PREFIXES, use_default_graph_as_union=True)


def question(store, slug):
    spec = tomllib.loads((REGISTER / 'questions' / f'{slug}.toml').read_text(encoding='utf-8'))
    return list(query(store, spec['query']))


@pytest.fixture
def store(tmp_path):
    release(tmp_path / 'input')
    path = tmp_path / 'view.nq'
    project(tmp_path / 'input', path)
    graph = Store()
    graph.load(path=path, format=RdfFormat.N_QUADS)
    return graph


def test_estimate(store):
    assert query(store, f'''ASK {{ <{OBS}> a sosa:Observation ; sosa:observedProperty ?v ;
        sosa:hasFeatureOfInterest <{iri.ident('system', 'cohort', 'test/system')}> ;
        smn:broodYear "2101"^^xsd:gYear ; dct:temporal "2103"^^xsd:gYear ;
        dct:type <{iri.code('event-year-basis', 'outmigration')}> ; sosa:hasSimpleResult ?n .
        FILTER(datatype(?n) = xsd:decimal && ?n = 0.00000001)
        ?v iadopt:hasProperty/rdfs:label "outmigrants" . }}''')
    # Each observed variable has exactly its own stage and printed unit, not a near neighbour's.
    for item, stage, unit in [(OBS, 'smolt', 'fish'), (OTHER, 'juvenile', 'fish'), (SCALED, 'smolt', 'bundles')]:
        assert {(r['c'].value, r['u'].value, r['label'].value) for r in query(store, f'''SELECT ?c ?u ?label WHERE {{
            <{item}> sosa:observedProperty ?v . ?v iadopt:hasConstraint ?c ; qudt:hasUnit ?u . ?u rdfs:label ?label }}''')} == {
                (iri.code('stage', stage), iri.code('release-unit', unit), unit)}
    assert not query(store, f'''ASK {{ <{OBS}> sosa:observedProperty/iadopt:hasProperty ?p .
        <{SCALED}> sosa:observedProperty/iadopt:hasProperty ?p }}''')
    assert query(store, f'ASK {{ <{INDEX}> sosa:observedProperty/iadopt:hasProperty/rdfs:label "toy score" }}')
    assert not query(store, 'ASK { ?v iadopt:hasProperty ?p . ?p a ?type }')
    assert not query(store, 'ASK { ?v iadopt:hasConstraint <http://vocab.nerc.ac.uk/collection/S11/current/S1173/> }')
    assert not query(store, 'ASK { ?row dwc:lifeStage ?s }')
    assert not query(store, 'ASK { ?s sosa:usedProcedure ?p }')  # prose is not a procedure
    assert not query(store, f'ASK {{ <{OTHER}> sosa:hasSimpleResult ?v }}')


def test_age(store):
    for rid, age_basis in [('measured fish', 'European F.O'), ('other', 'Gilbert-Rich')]:
        obs = iri.obs('cohort', 'toy', 'observations', rid)
        assert query(store, f'''ASK {{ ?a rdf:value <{iri.code('age-basis', age_basis)}> ; dct:subject ?f .
            ?f rdf:value "1.2" ; dct:isPartOf <{obs}> . }}''')
    assert not question(store, 'age-basis')  # basis present; no inference ruling


def test_external_object_iris(store):
    objects = query(store, 'SELECT DISTINCT ?o WHERE { ?s ?p ?o FILTER(isIRI(?o)) }')
    assert {r['o'].value for r in objects if not r['o'].value.startswith(config.current().base)} == {
        PREFIXES['sosa'] + 'Observation'}


def test_source_and_lineage(store):
    assert query(store, f'''ASK {{ <{OBS}> dct:source ?p ; prov:wasDerivedFrom ?p, <{PARENT}> ;
        prov:hadPrimarySource <{PRIMARY}>, ?c, ?d ; prov:wasGeneratedBy <{RUN}> .
        <{RUN}> prov:wasInformedBy <{PRIOR}> . ?p dcat:version "issue A" ; dct:identifier "toy book" .
        ?c dct:isPartOf ?p ; dct:identifier 3 ; dct:description "counts" .
        ?d dct:isPartOf ?p ; dct:identifier 4 . FILTER(?c != ?d) }}''')
    def product(row):
        only, = query(store, f'SELECT ?p WHERE {{ <{row}> dct:source ?p }}')
        return only['p'].value

    assert product(OBS) != product(SCALED)
    assert {(r['p'].value, r['label'].value) for r in query(store,
        'SELECT ?p ?label WHERE { ?p prov:wasAttributedTo/rdfs:label ?label }')} == {
            (product(OBS), 'test'), (product(OTHER), 'test'), (product(SCALED), 'test B')}
    assert not query(store, f'''ASK {{ <{OBS}> prov:hadPrimarySource ?c . <{SCALED}> prov:hadPrimarySource ?c .
        ?c dct:identifier ?record }}''')
    assert not query(store, f'ASK {{ <{OBS}> dct:source/dcat:version "issue B" }}')
    other = iri.obs('cohort', 'toy', 'observations', 'other')
    assert not query(store, f'ASK {{ <{other}> prov:wasGeneratedBy|prov:hadPrimarySource ?p }}')


def test_policy(store):
    assert query(store, f'''ASK {{ ?a dct:subject <{OBS}> ; dct:type sd:single_read, ?u ;
        dct:accessRights "care", "local-only" ; dct:rights ?r . ?r dct:identifier "toy terms" ;
        dct:description "A toy rights statement." . ?u rdfs:label "toy descriptive use" . }}''')
    pairs = {(r['item'].value, r['upstream'].value) for r in question(store, 'inherited-hold')}
    assert pairs == {(GRAPH, OBS), (GRAPH, NATIVE), (GRAPH, EXP)}
    expected = {OBS: {'care', 'local-only'}, NATIVE: {'care', 'local-only'}, OTHER: {'no-rehost'},
                EXP: {'care', 'no-rehost'}, SCALED: {'none'}, INDEX: {'local-only'}}
    assert {(r['row'].value, r['h'].value) for r in query(store, 'SELECT ?row ?h WHERE { ?a dct:subject ?row ; dct:accessRights ?h }')} == {
        (row, hold) for row, holds in expected.items() for hold in holds}
    assert not query(store, 'ASK { ?row dct:source ?p . ?p dct:rights|dct:accessRights ?policy }')
    assert not query(store, 'ASK { ?row dct:source ?p . ?a dct:subject ?p ; dct:rights|dct:accessRights ?policy }')
    assert not query(store, f'''ASK {{ <{NATIVE}> rdf:type|sosa:observedProperty|sosa:hasSimpleResult|smn:broodYear|
        dct:temporal|dct:type|dwc:lifeStage|^dct:isPartOf ?x }}''')
    assert {r['estimate'].value for r in question(store, 'single-read')} == {OBS, NATIVE}


def test_value_qualifiers(store):
    shared = {iri.code(s, t) for s, tokens in [('contested-by', ['Q-toy', 'check-toy']), ('assumption', ['A-toy', 'B-toy']),
        ('pending', ['toy comparison', 'toy coordinate']), ('source-flag', ['big_bar_flag=toy', 'exclude_SR_modelling_spawners=toy; with punctuation'])]
        for t in tokens}
    relations = {OBS: shared, NATIVE: shared, SCALED: shared, INDEX: shared,
        OTHER: {iri.code(s, 'none') for s in ('contested-by', 'assumption', 'source-flag')} | {iri.code('pending', 'toy follow-up')},
        EXP: {iri.code('assumption', 'B-toy'), iri.code('contested-by', 'none')}}
    assert {(r['row'].value, r['c'].value) for r in query(store,
        'SELECT ?row ?c WHERE { ?a dct:subject ?row ; dct:relation ?c }')} == {
            (row, code) for row, codes in relations.items() for code in codes}

    provisional = iri.code('source-status', 'toy provisional')
    censored = {provisional, iri.code('censor-reason', 'toy short series')}
    single = censored | {iri.code('evidence-status', 'single_read')}
    reproduced = iri.code('evidence-status', 'reproduced')
    types = {OBS: single, NATIVE: single, SCALED: censored | {reproduced}, INDEX: censored | {reproduced},
        OTHER: {provisional, iri.code('evidence-status', 'no_value')}, EXP: {reproduced, iri.code('exposure-status', 'toy partial')}}
    assert {(r['row'].value, r['c'].value) for r in query(store, '''SELECT ?row ?c WHERE {
        ?row dct:isPartOf ?table . ?a dct:subject ?row ; dct:type ?c . FILTER(!CONTAINS(STR(?c), "/code/intended-use/")) }''')} == {
            (row, code) for row, codes in types.items() for code in codes}
    assert {(r['c'].value, r['d'].value) for r in query(store, '''SELECT ?c ?d WHERE {
        ?c dct:description ?d FILTER(CONTAINS(STR(?c), "/code/assumption/")) }''')} == {
            (iri.code('assumption', 'A-toy'), 'A toy convention.'), (iri.code('assumption', 'B-toy'), 'A toy caution.')}
    assert not query(store, 'ASK { ?s ?p h:CoordinatorInference }')


def test_window(store):
    # A real query catches even an extra monthly result alongside the correct interval.
    assert not question(store, 'climate-index')
    assert query(store, f'''ASK {{ <{EXP}> sosa:observedProperty ?v ; sosa:phenomenonTime ?t ; dct:temporal ?t ;
        sosa:hasSimpleResult ?n ; sosa:hasFeatureOfInterest <{iri.ident('region', 'cohort', 'toy region')}> ;
        dct:subject <{iri.ident('system', 'cohort', 'test/system')}> ; dct:type <{iri.code('window-stage','ocean_winter')}> .
        FILTER(?n = 0 && datatype(?n) = xsd:double) ?v dct:type <{iri.code('window-statistic','mean')}> ;
        iadopt:hasProperty <{iri.code('window-variable','pdo')}> ; qudt:hasUnit <{iri.code('release-unit','index')}> .
        <{iri.code('release-unit','index')}> rdfs:label "index" .
        ?t time:hasBeginning/time:inXSDDate "2103-01-01"^^xsd:date ; time:hasEnd/time:inXSDDate "2103-01-31"^^xsd:date .
        ?f dct:isPartOf <{EXP}> ; rdf:value "1.2" . }}''')
    assert not query(store, f'ASK {{ <{EXP}> dct:temporal ?d FILTER(datatype(?d) = xsd:gYearMonth) }}')


def test_artifact_boundary(tmp_path):
    a, b = tmp_path / 'a', tmp_path / 'b'
    release(a)
    release(b, reverse=True)
    left, right = tmp_path / 'left', tmp_path / 'right'
    project(a, left)
    project(b, right)
    data = left.read_bytes()
    assert data == right.read_bytes() and data.splitlines() == sorted(set(data.splitlines()))
    with pytest.raises(ValueError, match='outside the release'):
        project(a, a / 'view')
    with pytest.raises(ValueError, match='new output file'):
        project(a, left)
    # Change a digest, not the file: a reader error is not a pin check.
    manifest = a / 'manifest.json'
    original = manifest.read_bytes()
    for table in ('observations', 'exposures', 'native_only'):
        pins = json.loads(original)
        pins['outputs'][f'{table}.parquet'] = '0' * 64
        manifest.write_text(json.dumps(pins), encoding='utf-8')
        with pytest.raises(ValueError, match='pin mismatch'):
            project(a, tmp_path / 'no-view')
        assert not (tmp_path / 'no-view').exists()


@pytest.mark.parametrize('case', ['other.parquet', 'other.PARQUET', 'lost nested output', 'changed nested output',
                                  'unlisted nested file', 'unlisted native table'])
def test_release_inventory(tmp_path, case):
    folder, out = tmp_path / 'release', tmp_path / 'view'
    release(folder)
    manifest = folder / 'manifest.json'
    pins = json.loads(manifest.read_bytes())
    if case.lower().endswith('.parquet'):
        extra = folder / case
        extra.write_bytes((folder / 'exposures.parquet').read_bytes())
        pins['outputs'][extra.name] = sha256_file(extra)
    elif case == 'unlisted native table':
        del pins['outputs']['native_only.parquet']
    elif case == 'lost nested output':
        (folder / 'sdp/toy.json').unlink()
    elif case == 'changed nested output':
        (folder / 'sdp/toy.json').write_bytes(b'[]')
    elif case == 'unlisted nested file':
        (folder / 'sdp/extra.json').write_bytes(b'{}')
    manifest.write_text(json.dumps(pins), encoding='utf-8')
    with pytest.raises(ValueError, match='unknown top-level' if case.lower().endswith('.parquet') else 'pin mismatch'):
        project(folder, out)
    assert not out.exists()


@pytest.mark.parametrize(('edit', 'error'), [
    ("update t set holds=' care'", 'invalid holds'), ("update t set holds='care;'", 'invalid holds'),
    ('update t set holds=NULL', 'null holds'), ('alter table t drop column holds', 'missing holds column'),
    ('alter table t drop column contested_by', 'missing contested_by column'),
    ('alter table t drop column assumptions', 'missing assumptions column'),
    ('update t set assumptions=NULL', 'null assumptions'),
    ("update t set contested_by='Q-toy; check-toy'", 'padded contested_by token'),
    ("update t set assumptions='unknown-toy'", 'assumption not in manifest'),
    ('alter table t alter event_year type double', 'integer release year'),
    ('alter table t alter brood_year type double', 'integer release year'),
])
def test_invalid_row_fields(tmp_path, edit, error):
    folder, out = tmp_path / 'release', tmp_path / 'view'
    release(folder)
    table = folder / 'observations.parquet'
    with duckdb.connect() as db:
        db.read_parquet(str(table)).create('t')
        db.execute(edit)
        db.table('t').write_parquet(str(table))
    manifest = folder / 'manifest.json'
    pins = json.loads(manifest.read_bytes())
    pins['outputs'][table.name] = sha256_file(table)
    manifest.write_text(json.dumps(pins), encoding='utf-8')
    with pytest.raises(ValueError, match=error):
        project(folder, out)
    assert not out.exists()