"""Invented releases only. Assert the RDF contract rather than implementation call counts."""

import json
import tomllib
from pathlib import Path

import duckdb
import pytest
from pyoxigraph import RdfFormat, Store
from salmongraph import iri
from salmongraph.io.det import sha256_file

from cohort.rdf_view import project

REGISTER = Path(__file__).resolve().parents[1] / 'competency'
PREFIXES = json.loads((REGISTER / 'prefixes.json').read_bytes())
OBS = iri.obs('cohort', 'toy', 'observations', 'measured fish')
EXP = iri.obs('cohort', 'toy', 'exposures', 'window')
GRAPH = iri.named_graph('cohort', 'toy', 'cube')


def release(folder, reverse=False):
    folder.mkdir()
    with duckdb.connect() as db:
        db.execute('''create table observations as select 'measured fish' row_id, 'test/system' population,
            2101 brood_year, 'smolt' stage, 'outmigrants' estimand, '1.2' age, 'European F.O' age_basis,
            'outmigration' event_year_basis, 2103 event_year, 0.000000010::decimal(20,9) as value, 'fish' unit,
            'toy book' source, 'issue A' source_version, 3 source_record, 'counts' source_column,
            '{"records":[3,4]}' recipe_evidence, 'test' authority, 'single_read' evidence_status,
            'toy terms' rights, 'care;local-only' holds, 'extraction note' method_detail,
            'urn:toy:parent' derived_from_iri, 'urn:toy:primary' primary_source_iri,
            'urn:toy:run' generation_activity_iri, 'urn:toy:prior' informed_by_activity_iri''')
        db.execute('''insert into observations select * replace ('other' as row_id, NULL as value,
            'juvenile' as stage, 'Gilbert-Rich' as age_basis, 'issue B' as source_version,
            NULL as source_record, NULL as recipe_evidence, 'no_value' as evidence_status, 'none' as holds,
            NULL as generation_activity_iri, NULL as primary_source_iri, NULL as derived_from_iri) from observations''')
        db.execute('''create table native_only as select * replace ('native' as row_id) from observations limit 1''')
        db.execute('''create table exposures as select 'window' row_id, 'toy index series' source,
            'issue C' source_version, 'toy region' region, 'test/system' population, 'ocean_winter' stage,
            2101 brood_year, '1.2' age, DATE '2103-01-01' window_start, DATE '2103-01-31' window_end,
            'pdo' variable, 'mean' statistic, 0.0::double as value, 'index' unit,
            'none' holds, 'reproduced' evidence_status''')
        files = {}
        for t in ('observations', 'native_only', 'exposures'):
            path = folder / f'{t}.parquet'
            db.sql(f"from {t} order by row_id {'desc' if reverse else 'asc'}").write_parquet(str(path))
            files[path.name] = sha256_file(path)
    manifest = dict(profile='toy', use='toy descriptive use', rights={'toy terms': 'A toy rights statement.'}, outputs=files)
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
        dwc:lifeStage "smolt" ; sosa:hasFeatureOfInterest <{iri.ident('system', 'cohort', 'test/system')}> ;
        smn:broodYear "2101"^^xsd:gYear ; dct:temporal "2103"^^xsd:gYear ;
        dct:type <{iri.code('event-year-basis', 'outmigration')}> ; sosa:hasSimpleResult ?n .
        FILTER(datatype(?n) = xsd:decimal && ?n = 0.00000001)
        ?v iadopt:hasConstraint <http://vocab.nerc.ac.uk/collection/S11/current/S1173/> ;
           qudt:hasUnit <{iri.code('release-unit', 'fish')}> ; iadopt:hasProperty ?p .
        ?p a smn:Abundance ; rdfs:label "outmigrants" . }}''')
    assert not query(store, 'ASK { ?s sosa:usedProcedure ?p }')  # prose is not a procedure
    assert not query(store, f'''ASK {{ <{iri.obs('cohort', 'toy', 'observations', 'other')}> sosa:hasSimpleResult ?v }}''')


def test_age(store):
    for rid, age_basis in [('measured fish', 'EuropeanAgeNotation'), ('other', 'GilbertRichAgeNotation')]:
        obs = iri.obs('cohort', 'toy', 'observations', rid)
        assert query(store, f'''ASK {{ ?a rdf:value smn:{age_basis} ; dct:subject ?f .
            ?f rdf:value "1.2" ; dct:isPartOf <{obs}> . }}''')
    assert not question(store, 'age-basis')  # basis present; no inference ruling


def test_source_and_lineage(store):
    assert query(store, f'''ASK {{ <{OBS}> dct:source ?p ; prov:wasDerivedFrom ?p, <urn:toy:parent> ;
        prov:hadPrimarySource <urn:toy:primary>, ?c, ?d ; prov:wasGeneratedBy <urn:toy:run> .
        <urn:toy:run> prov:wasInformedBy <urn:toy:prior> . ?p dcat:version "issue A" ; dct:identifier "toy book" .
        ?c dct:isPartOf ?p ; dct:identifier 3 ; dct:description "counts" .
        ?d dct:isPartOf ?p ; dct:identifier 4 . }}''')
    assert not query(store, f'ASK {{ <{OBS}> dct:source/dcat:version "issue B" }}')
    other = iri.obs('cohort', 'toy', 'observations', 'other')
    assert not query(store, f'ASK {{ <{other}> prov:wasGeneratedBy|prov:hadPrimarySource ?p }}')


def test_policy(store):
    assert query(store, f'''ASK {{ ?a dct:subject <{OBS}> ; dct:type sd:single_read, ?u ;
        dct:accessRights "care", "local-only" ; dct:rights ?r . ?r dct:identifier "toy terms" ;
        dct:description "A toy rights statement." . ?u rdfs:label "toy descriptive use" . }}''')
    pairs = {(r['item'].value, r['upstream'].value) for r in question(store, 'inherited-hold')}
    native = iri.obs('cohort', 'toy', 'native_only', 'native')
    assert pairs == {(GRAPH, OBS), (GRAPH, native)}
    assert not query(store, f'ASK {{ <{native}> a sosa:Observation }}')
    assert {r['estimate'].value for r in question(store, 'single-read')} == {OBS, native}


def test_window(store):
    # A real query catches even an extra monthly result alongside the correct interval.
    assert not question(store, 'climate-index')
    assert query(store, f'''ASK {{ <{EXP}> sosa:observedProperty ?v ; sosa:phenomenonTime ?t ; dct:temporal ?t ;
        sosa:hasSimpleResult ?n ; sosa:hasFeatureOfInterest <{iri.ident('region', 'cohort', 'toy region')}> ;
        dct:subject <{iri.ident('system', 'cohort', 'test/system')}> ; dct:type <{iri.code('window-stage','ocean_winter')}> .
        FILTER(?n = 0 && datatype(?n) = xsd:double) ?v dct:type <{iri.code('window-statistic','mean')}> ;
        iadopt:hasProperty <{iri.code('window-variable','pdo')}> ; qudt:hasUnit <{iri.code('release-unit','index')}> .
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
    (a / 'exposures.parquet').write_bytes(b'broken toy pin')
    with pytest.raises(ValueError, match='pin mismatch'):
        project(a, tmp_path / 'no-view')
    assert not (tmp_path / 'no-view').exists()