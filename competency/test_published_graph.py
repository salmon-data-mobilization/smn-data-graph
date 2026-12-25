"""Check the committed graph against the abundance questions, its guide and its saved query results."""
import csv
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from pyoxigraph import Literal, NamedNode, Quad, RdfFormat, Store

import door
from pipelines import corpuslib
from test_register import NS, PREFIXES, ROOT, profile_bytes, read

GRAPH = ROOT.parent / 'graph/psf-nuseds-cleaned.trig'
QUERIES = ROOT.parent / 'queries/psf-nuseds-cleaned'
METADATA = ROOT.parent / 'packages/psf-nuseds-cleaned/metadata'


@pytest.fixture(scope='module')
def store():
    store = Store()
    store.bulk_load(path=GRAPH, format=RdfFormat.TRIG)
    return store


@pytest.fixture(scope='module')
def snapshots():
    """The committed smn and gcdfo files, so a check of their terms needs no network."""
    stores = {}
    for pin in json.loads((ROOT / 'snapshots/class-hierarchy.json').read_text(encoding='utf-8')):
        stores[pin['source']] = Store()
        stores[pin['source']].load(profile_bytes(pin), RdfFormat.TURTLE)
    return stores


def select(store, query):
    return store.query(PREFIXES + query, use_default_graph_as_union=True)


def variables(store, pattern):
    return {row['v'].value for row in select(store, f'SELECT DISTINCT ?v WHERE {{ ?v a iadopt:Variable ; {pattern} }}')}


def ontology_files(store):
    """The address and the SHA-256 of each ontology file, as the build recorded them in the graph."""
    [note] = [row['note'].value for row in select(store, 'SELECT ?note WHERE { ?build a prov:Activity ; rdfs:comment ?note }')]
    files = json.loads(note.partition(': ')[2])
    # The queries give the same rows without some of the files, so a file that the build does not record must fail here.
    assert set(files) == set(corpuslib.VOCAB_FILES), f'The graph records these ontology files: {sorted(files)}'
    return files


def test_group_question_answers_from_the_published_graph(store):
    # This question is about variables, which the graph holds, so it runs here as written.
    # Select by the property alone: an abundance variable that names no group must fail this test.
    key = 'group-abundance'
    stated = variables(store, 'iadopt:hasProperty smn:Abundance')
    _, report = door.question_report(door.dataset(store), key, read(ROOT / 'questions' / f'{key}.toml'))
    assert stated and report['rows'] == sorted([f'<{v}>', f'<{NS["smn"]}SalmonGroup>'] for v in stated)
    assert report['status'] == 'conforms' and report['targeted'] == sorted(f'<{v}>' for v in stated)


@pytest.mark.parametrize('key', ['abundance-error', 'smolt-abundance'])
def test_question_selects_published_abundance_variables(store, key):
    # The graph has no observation records for the questions to read. Give each published variable an invented
    # record that has everything else the two questions ask for, so only the variable's form decides the answer.
    records = ''.join(f'''
        <{v}> iadopt:hasConstraint <http://vocab.nerc.ac.uk/collection/S11/current/S1173/> .
        <{v}/record> sosa:observedProperty <{v}> ; sosa:hasFeatureOfInterest ex:system ; sosa:usedProcedure ex:method ; sosa:hasSimpleResult 1 .
        <{v}/error> a obo:STATO_0000562 ; dct:subject <{v}/record> ; prov:wasGeneratedBy ex:method ;
            qudt:numericValue 1 ; qudt:scaleType ex:scale ; qudt:hasUnit unit:NUM .''' for v in variables(store, ''))
    invented = NamedNode('urn:toy:records')
    statements = len(store)
    try:
        store.load(PREFIXES + records, format=RdfFormat.TURTLE, to_graph=invented)
        stated = variables(store, 'iadopt:hasProperty smn:Abundance')
        answered = sorted(row['item'].value for row in select(store, read(ROOT / 'questions' / f'{key}.toml')['query']))
    finally:
        store.remove_graph(invented)  # The other tests read the published graph alone.
    assert len(store) == statements
    assert stated and answered == sorted(f'{v}/record' for v in stated)


def test_whole_variable_is_not_its_property(store):
    # Ruled 2026-12-23: smn:Abundance is the property; gcdfo:SpawnerAbundance is the whole variable.
    spawners = variables(store, 'dct:type gcdfo:SpawnerAbundance')
    assert spawners and spawners <= variables(store, 'iadopt:hasProperty smn:Abundance')
    assert not variables(store, 'iadopt:hasProperty gcdfo:SpawnerAbundance')


def test_mixed_counts_are_not_linked_to_the_spawner_terms(store):
    # A MAX_ESTIMATE value can count removed fish or the total return, and largest_estimate sums such values.
    corpus = 'https://w3id.org/salmon-demo-corpus/'
    column = corpus + 'id/variable/psf-nuseds-cleaned/nuseds_cuid_streamid/'
    spawners = {column + c for c in ('NATURAL_ADULT_SPAWNERS', 'NATURAL_JACK_SPAWNERS', 'NATURAL_SPAWNERS_TOTAL', 'Spawners')}
    for term in ('gcdfo:SpawnerAbundance', 'smn:SpawnerStageContext'):
        # Read the links by every property, so that a table or a cube measure cannot name the term either.
        assert {row['s'].value for row in select(store, f'SELECT ?s WHERE {{ ?s ?p {term} }}')} == spawners, term
    concepts = select(store, 'SELECT ?c WHERE { ?m a qb:MeasureProperty ; qb:concept ?c }')
    assert [row['c'].value for row in concepts] == ['https://w3id.org/smn/Abundance']
    gap = f'<{corpus}id/gap/psf-nuseds-cleaned/constraint-mixed-count-scope-spawners-removals-or-total-return-to-river>'
    assert variables(store, f'''iadopt:hasProperty smn:Abundance ; dct:type smn:ObservedRateOrAbundance ;
        <{corpus}def/hasGap> {gap} . {gap} skos:scopeNote ?note''') == {
        column + 'MAX_ESTIMATE', corpus + 'id/variable/psf-nuseds-cleaned/cu_year_largest_estimates/largest_estimate'}


def test_yearly_number_has_its_approved_name(store):
    # Approved 2026-12-25: most source values are total returns, so the yearly sum is not called spawner abundance.
    rows = [(row['m'].value, row['label'].value) for row in select(
        store, 'SELECT ?m ?label WHERE { ?m a qb:MeasureProperty ; qb:concept smn:Abundance ; rdfs:label ?label }')]
    assert [m for m, _ in rows] == ['https://w3id.org/salmon-demo-corpus/def/largestEstimate']
    assert 'largest NuSEDS estimate (spawners or total return)' in rows[0][1]
    column = 'PREFIX csvw: <http://www.w3.org/ns/csvw#> SELECT ?title WHERE { ?column csvw:name "largest_estimate" ; csvw:title ?title }'
    assert [row['title'].value for row in select(store, column)] == [rows[0][1]]


def test_columns_have_the_definitions_of_dfo(store):
    # An agent once wrote these texts from the column names, and two were wrong. DFO pads some cells with 0xFF.
    dfo = {}
    for source, name, column in (('data dictionary', 'nuseds-data-dictionary-en.csv', 'Field Definition'),
                                 ('census-site definitions', 'nuseds-census-site-definitions-en.csv', 'Field Description')):
        with (ROOT.parent / 'pipelines' / name).open(encoding='latin-1', newline='') as file:
            for row in csv.DictReader(file):
                definition = ' '.join(row[column].replace('\xff', ' ').split())
                dfo.setdefault(row['Field Name'].upper(), f'DFO NuSEDS {source}: "{definition}"')
    # The two tables share nine column names, so a text belongs to a table and a column.
    texts = Counter((Path(row['file'].value).stem, row['name'].value, row['text'].value) for row in select(store, '''
        PREFIX csvw: <http://www.w3.org/ns/csvw#>
        SELECT ?file ?name ?text WHERE { ?table csvw:url ?file ; csvw:column ?column . ?column csvw:name ?name ; dct:description ?text }'''))
    quoted = {(name, text) for _, name, text in texts if text.startswith('DFO NuSEDS ')}
    assert len(quoted) == 41
    assert not [name for name, text in quoted if not re.fullmatch(re.escape(dfo[name.upper()]) + '( In this file: .+)?', text)]
    assert not [name for _, name, text in texts if name.upper() in dfo and text.startswith('[agent]')]
    # The package has the same texts in two files, and a quotation can be right in the graph and wrong there.
    with (METADATA / 'column_dictionary.csv').open(encoding='utf-8', newline='') as file:
        assert texts == Counter((row['table_id'], row['column_name'], row['column_description'].strip()) for row in csv.DictReader(file))
    package = json.loads((METADATA.parent / 'datapackage.json').read_text(encoding='utf-8'))
    tables = [resource for resource in package['resources'] if isinstance(resource['schema'], dict)]
    assert texts == Counter((t['name'], field['name'], field['description'].strip()) for t in tables for field in t['schema']['fields'])


def test_angling_method_has_its_ruled_term(store):
    # Ruled 2026-10-23, metasalmon question Q73. The code must have this match and no other one.
    rows = select(store, '''SELECT ?p ?term { ?code skos:notation "Based on Angling Catch" ; ?p ?term
        FILTER(?p IN (skos:exactMatch, skos:closeMatch, skos:broadMatch, skos:narrowMatch, skos:relatedMatch)) }''')
    assert [(row['p'].value, row['term'].value) for row in rows] == [
        ('http://www.w3.org/2004/02/skos/core#broadMatch', 'https://w3id.org/gcdfo/salmon#EnumerationMethod')]


def test_points_outside_the_region_are_the_flagged_ones(store):
    # A wrong source point is copied, not corrected, so the graph and the guide must flag it. The box holds British Columbia and Yukon.
    geo = 'PREFIX wgs: <http://www.w3.org/2003/01/geo/wgs84_pos#> PREFIX geo: <http://www.opengis.net/ont/geosparql#>'
    rows = select(store, geo + 'SELECT ?s ?long ?lat ?wkt WHERE { ?s wgs:long ?long ; wgs:lat ?lat OPTIONAL { ?s geo:hasGeometry ?wkt } }')
    points = [(row['s'].value, float(row['long'].value), float(row['lat'].value), row['wkt']) for row in rows]
    streams = [p for p in points if p[3]]
    summary = json.loads((ROOT.parent / 'packages/psf-nuseds-cleaned/review/graph-summary.json').read_text(encoding='utf-8'))
    assert len(streams) == summary['streams'] and len(points) > len(streams)  # The others are the centres of Conservation Units.
    assert all(re.findall(r'[-.\d]+', wkt.value) == [str(long), str(lat)] for _, long, lat, wkt in streams)
    wrong = {'https://w3id.org/salmon-demo-corpus/id/stream/dfo-nuseds-gfe/719256264'}
    assert {s for s, long, lat, _ in points if not (-142 < long < -114 and 48 < lat < 70)} == wrong
    assert {row['s'].value for row in select(store, geo + 'SELECT ?s WHERE { ?s wgs:long ?long ; skos:editorialNote ?note }')} == wrong
    assert '719256264' in (ROOT.parent / 'docs/nuseds-graph.md').read_text(encoding='utf-8')


CORPUS = 'https://w3id.org/salmon-demo-corpus/def/'
UNIT_LINKS = {(NS['smn'] + 'populationOf', NS['smn'] + 'Population'), (CORPUS + 'siteConservationUnit', CORPUS + 'SurveySite'),
              (CORPUS + 'conservationUnit', NS['qb'] + 'Observation'),
              (NS['skos'] + 'exactMatch', NS['gcdfo'] + 'ConservationUnit'), (NS['skos'] + 'broadMatch', NS['gcdfo'] + 'ConservationUnit')}
MANAGEMENT_UNIT_LINK = NS['gcdfo'] + 'hasConservationUnit'  # It starts at a Stock Management Unit, and the graph has none.


def unit_link_faults(store):
    """Compare the property and the starting class of every link to a Conservation Unit with the expected pairs. Return the number of links and the faults."""
    found = Counter((row['p'].value, row['class'].value if row['class'] else None) for row in select(store, '''
        SELECT ?p ?class WHERE { ?unit a gcdfo:ConservationUnit . ?s ?p ?unit OPTIONAL { ?s a ?class } }'''))
    # No statement may name the DFO property: as a parent property it would make each yearly value a Stock Management Unit.
    return sum(found.values()), (set(found) ^ UNIT_LINKS) | (ontology_terms(store) & {MANAGEMENT_UNIT_LINK})


def test_links_to_a_conservation_unit_start_at_their_own_class(store, capsys):
    count, faults = unit_link_faults(store)
    with capsys.disabled():
        print(f'\nChecked the property and the start of {count} links to a Conservation Unit.')
    assert count and not faults


@pytest.mark.parametrize('statements,fault', [
    ('ex:stream a ex:Stream ; gcdfo:hasConservationUnit ex:unit . ex:unit a gcdfo:ConservationUnit .', (MANAGEMENT_UNIT_LINK, NS['ex'] + 'Stream')),
    (f'<{CORPUS}conservationUnit> rdfs:subPropertyOf gcdfo:hasConservationUnit .', MANAGEMENT_UNIT_LINK)])
def test_link_check_finds_the_property_of_a_management_unit(store, statements, fault):
    planted = NamedNode('urn:toy:planted')
    store.load(PREFIXES + statements, format=RdfFormat.TURTLE, to_graph=planted)
    _, faults = unit_link_faults(store)
    store.remove_graph(planted)  # The other tests read the published graph alone.
    assert fault in faults


def ontology_terms(store):
    """Every smn and gcdfo address in the statements of a store, in a wrong form too, but not the two ontologies themselves."""
    found = {node.value for quad in store for node in quad
             if isinstance(node, NamedNode) and re.match(r'https?://w3id\.org/(smn|gcdfo)(?![\w-])', node.value)}
    return found - {'https://w3id.org/smn', 'https://w3id.org/gcdfo/salmon'}


def unusable(terms, snapshots):
    """The terms that the committed file of their own ontology does not declare, or retires."""
    usable = {row['t'].value for source, file in snapshots.items() for row in file.query(PREFIXES + f'''
        SELECT ?t WHERE {{ ?t a ?type FILTER(STRSTARTS(STR(?t), "{NS[source]}"))
            FILTER NOT EXISTS {{ ?t <http://www.w3.org/2002/07/owl#deprecated> true }} }}''')}
    return sorted(terms - usable)


def test_every_ontology_term_is_declared_and_not_retired(store, snapshots, capsys):
    # The smn part of term-status.json is written by hand, so it is checked here too.
    status = json.loads((ROOT / 'snapshots/term-status.json').read_text(encoding='utf-8'))
    places = {'the graph': ontology_terms(store),
              'the smn part of term-status.json': {t for pin in status if pin['source'] == 'smn' for t in pin['checked']}}
    with capsys.disabled():
        print('\nLooked up smn and gcdfo terms: ' + ', '.join(f'{len(terms)} in {place}' for place, terms in places.items()) + '.')
    assert all(places.values()), 'A place has no term, so it was not checked.'
    faults = {place: unusable(terms, snapshots) for place, terms in places.items()}
    assert not any(faults.values()), (
        f'The committed smn or gcdfo file does not declare these terms, or retires them: {faults}. '
        'If a build used a newer ontology file, move the pin in class-hierarchy.json (docs/competency.md).')


@pytest.mark.parametrize('term', [
    NS['smn'] + 'PopulationInvented', NS['gcdfo'] + 'IntegratedStatusThreeCategory', 'https://w3id.org/smn#Population'])
def test_term_check_finds_an_invented_a_retired_and_a_miswritten_class(store, snapshots, term):
    planted = NamedNode('urn:toy:planted')
    other = 'https://w3id.org/smn-data-graph/release/1'  # Not a term of either ontology, so the check must leave it alone.
    try:
        store.load(PREFIXES + f'ex:thing a <{term}> ; rdfs:seeAlso <{other}> .', format=RdfFormat.TURTLE, to_graph=planted)
        found = unusable(ontology_terms(store), snapshots)
    finally:
        store.remove_graph(planted)  # The other tests read the published graph alone.
    assert found == [term]


def test_no_variable_and_no_species_code_has_a_skos_match(store):
    # SKOS says that both ends of a match are concepts, so a match from a variable or a code to a class would make both list entries.
    match = 'skos:exactMatch|skos:closeMatch|skos:broadMatch|skos:narrowMatch|skos:relatedMatch'
    assert variables(store, 'dct:type ?class') and not variables(store, f'{match} ?term')
    taxa = '?taxon FILTER(STRSTARTS(STR(?taxon), "http://purl.obolibrary.org/obo/NCBITaxon_"))'
    codes = {row['code'].value for row in select(store, f'SELECT ?code WHERE {{ ?code a skos:Concept ; rdfs:seeAlso {taxa} }}')}
    assert len(codes) == 5, codes
    assert not list(select(store, f'SELECT ?code WHERE {{ ?code {match} {taxa} }}'))


def mapping_faults(metadata, snapshots):
    """Compare the mapping files with the ontologies and with the build. Return the number of mapped codes and the faults."""
    with (metadata / 'dataset.csv').open(encoding='utf-8', newline='') as file:
        [dataset] = csv.DictReader(file)
    sets = json.loads((metadata / 'semantic/mapping-sets.json').read_text(encoding='utf-8'))
    tool = sets['provenance']['metasalmonpy_version']
    entries = {Path(s['path']).name: s for s in sets['mapping_sets']}
    listed = {name: (s['row_count'], s['sha256']) for name, s in entries.items()}
    count, faults, found = 0, [], {}
    for path in sorted((metadata / 'semantic').glob('*.sssom.tsv')):
        lines = path.read_text(encoding='utf-8').splitlines()
        header = [line for line in lines if line.startswith('#')]
        entry = entries.get(path.name, {})
        versions = [line.partition(': ')[2] for line in header if line.startswith('#mapping_set_version:')]
        if [*versions, entry.get('mapping_set_version')] != [dataset['created']] * 2:
            faults.append(f'{path.name}: mapping_set_version is not {dataset["created"]}, the day of the build, in the file and in mapping-sets.json')
        if f'#object_source_version: {entry.get("object_source_version")}' not in header:
            faults.append(f'{path.name}: mapping-sets.json gives another object_source_version')
        rows = list(csv.DictReader((line for line in lines if not line.startswith('#')), delimiter='\t'))
        named = set(re.findall(r'metasalmonpy (\d\S*\w)', '\n'.join(lines)))
        if named != {tool} or not all(row['mapping_tool'].startswith(f'metasalmonpy {tool} ') for row in rows):
            faults.append(f'{path.name}: a row or a comment does not name metasalmonpy {tool}, the version in mapping-sets.json')
        found[path.name] = len(rows), corpuslib.sha256(path)  # The hash finds a changed target or a changed match.
        for row in rows:
            labels = {''}
            if row['object_id'] != 'sssom:NoTermFound':
                count += 1
                source, _, name = row['object_id'].partition(':')
                labels = {r['l'].value for r in snapshots[source].query(
                    PREFIXES + f'''SELECT ?l WHERE {{ <{NS[source]}{name}> skos:prefLabel|rdfs:label ?l FILTER(LANG(?l) = "en")
                        FILTER NOT EXISTS {{ <{NS[source]}{name}> <http://www.w3.org/2002/07/owl#deprecated> true }} }}''')}
            if row['object_label'] not in labels:
                faults.append(f'{path.name}: {row["object_id"]} has the label {row["object_label"]!r}, the committed file {sorted(labels) or "no such term in use"}')
    if found != listed:
        faults.append(f'mapping-sets.json lists the files, row counts and hashes {listed}, the folder has {found}')
    return count, faults


def test_mapping_files_agree_with_the_ontologies_and_the_build(snapshots, capsys):
    count, faults = mapping_faults(METADATA, snapshots)
    with capsys.disabled():
        print(f'\nCompared the labels of {count} mapped codes with the committed ontology files.')
    assert count, 'No mapped code was found, so nothing was checked.'
    assert not faults, '\n'.join(faults)


@pytest.mark.parametrize('old,new,fault', [
    ('\tgcdfo:ReddCount\tRedd Count\t', '\tgcdfo:ReddCount\tRedd Counts\t', "gcdfo:ReddCount has the label 'Redd Counts'"),
    ('\tgcdfo:ReddCount\tRedd Count\t', '\tgcdfo:IntegratedStatusThreeCategory\tIntegrated status (3-category collapsed)\t', 'no such term in use'),
    ('#mapping_set_version: ', '#mapping_set_version: 1', 'mapping_set_version is not'),
    ('#mapping_set_version: ', '#mapping_set_version: 1999-01-01\n#mapping_set_version: ', 'mapping_set_version is not'),
    ('#object_source_version: ', '#object_source_version: 1', 'another object_source_version'),
    ('\tmetasalmonpy ', '\tmetasalmonpy 1', 'does not name metasalmonpy'),
    ('\tmetasalmonpy ', '\tinvented-tool ', 'does not name metasalmonpy'),
    ('\tskos:broadMatch\tgcdfo:ReddCount\t', '\tskos:exactMatch\tgcdfo:ReddCount\t', 'mapping-sets.json lists')])
def test_mapping_check_finds_a_changed_file(snapshots, tmp_path, old, new, fault):
    metadata = shutil.copytree(METADATA, tmp_path / 'metadata')
    path = metadata / 'semantic/psf-nuseds-cleaned-enumeration-method.sssom.tsv'
    text = path.read_text(encoding='utf-8')
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding='utf-8')
    _, faults = mapping_faults(metadata, snapshots)
    assert any(fault in found for found in faults) and any('mapping-sets.json lists' in found for found in faults)


def test_mapping_check_finds_a_missing_file(snapshots, tmp_path):
    metadata = shutil.copytree(METADATA, tmp_path / 'metadata')
    (metadata / 'semantic/psf-nuseds-cleaned-enumeration-method.sssom.tsv').unlink()
    _, faults = mapping_faults(metadata, snapshots)
    assert len(faults) == 1 and 'mapping-sets.json lists' in faults[0]


def test_guide_names_the_ontology_files_of_the_build(store):
    # Each build reads the newest ontology files, so the addresses in the guide must move with the graph.
    guide = (ROOT.parent / 'docs/nuseds-graph.md').read_text(encoding='utf-8')
    assert all(file['url'] in guide for file in ontology_files(store).values())


def download(name, file, folder):
    path = folder / f'{name}.ttl'
    # --retry alone does not try again after a dropped connection.
    curl = subprocess.run(['curl', '-L', '--fail', '-sS', '--retry', '3', '--retry-all-errors', '--max-time', '30',
                           '--retry-max-time', '60', '-o', str(path), file['url']], capture_output=True, encoding='utf-8')
    assert curl.returncode == 0, (
        f'DOWNLOAD FAILED, so no saved query was checked. The graph names this {name} file: {file["url"]} '
        f'If the address opens in a browser, run the test again. {curl.stderr.strip()}')
    found = corpuslib.sha256(path)
    assert found == file['sha256'], (
        f'WRONG FILE, so no saved query was checked. {file["url"]} has SHA-256 {found}; the graph records {file["sha256"]}.')
    return path


def result_rows(path):
    if not path.exists():
        return Counter()  # A result has at least its header, so a missing file never equals one.
    # SPARQL leaves the order of tied rows and of joined parts open, so neither counts. The header must stay first.
    with path.open(encoding='utf-8', newline='') as file:
        rows = csv.reader(file)
        header = ('header', *next(rows, ()))
        return Counter([header, *(tuple(' | '.join(sorted(cell.split(' | '))) for cell in row) for row in rows)])


def disagreements(store, saved, work):
    """Run the queries of the folder `saved` as the pipeline does. Return the row counts and the rows that only one side has."""
    work.mkdir()
    for query in saved.glob('*.rq'):
        shutil.copy(query, work)
    counts = corpuslib.run_queries(store, work)
    found = {}
    for name in sorted({path.name for folder in (saved, work) for path in folder.glob('*.csv')}):
        old, new = result_rows(saved / name), result_rows(work / name)
        if old != new:
            found[name] = {'only in the saved file': sorted(old - new), 'only from the graph': sorted(new - old)}
    return counts, found


@pytest.fixture(scope='module')
def queried(store, tmp_path_factory):
    """The committed graph with the exact ontology files that it names, as in the store of the pipeline."""
    folder = tmp_path_factory.mktemp('ontologies')
    paths = {name: download(name, file, folder) for name, file in ontology_files(store).items()}
    queried = Store()  # The other tests read the published graph alone.
    queried.bulk_load(path=GRAPH, format=RdfFormat.TRIG)
    for name, path in paths.items():
        queried.bulk_load(path=path, format=RdfFormat.TURTLE, to_graph=NamedNode(f'urn:ontology:{name}'))
    return queried


def test_saved_query_results_agree_with_the_graph(queried, tmp_path, capsys):
    counts, found = disagreements(queried, QUERIES, tmp_path / 'work')
    with capsys.disabled():
        print(f'\nCompared {len(counts)} saved queries and {sum(counts.values())} rows with the committed graph.')
    assert counts and all(counts.values()), f'No query was found, or a query has no row, so nothing was checked: {counts}'
    assert not found, 'The saved results are not those of the committed graph. Rows that only one side has:\n' + '\n'.join(
        f'{name}, {side}: {row}' for name, sides in found.items() for side, rows in sides.items() for row in rows)


def test_comparison_finds_a_deleted_observation(queried, tmp_path):
    observation = next(select(queried, 'SELECT ?o WHERE { ?o a qb:Observation }'))['o']
    deleted = list(queried.quads_for_pattern(observation, None, None, None))
    try:
        for quad in deleted:
            queried.remove(quad)
        _, found = disagreements(queried, QUERIES, tmp_path / 'work')
    finally:
        queried.extend(deleted)
    assert '02-classification-by-decade.csv' in found


def test_comparison_finds_a_changed_yearly_value(queried, tmp_path):
    old = next(queried.quads_for_pattern(None, NamedNode('https://w3id.org/salmon-demo-corpus/def/largestEstimate'), None, None))
    new = Quad(old.subject, old.predicate, Literal('1' + old.object.value, datatype=old.object.datatype), old.graph_name)
    try:
        queried.remove(old)
        queried.add(new)
        _, found = disagreements(queried, QUERIES, tmp_path / 'work')
    finally:
        queried.remove(new)
        queried.add(old)
    assert set(found) == {'08-largest-estimate-by-decade.csv'}


def test_comparison_finds_a_changed_saved_row(queried, tmp_path):
    saved = shutil.copytree(QUERIES, tmp_path / 'saved')
    path = saved / '05-monitoring-by-year.csv'
    before = path.read_text(encoding='utf-8').splitlines()
    path.write_text('\n'.join([*before[:-1], before[-1] + '0']) + '\n', encoding='utf-8')
    _, found = disagreements(queried, saved, tmp_path / 'work')
    old, new = tuple(f'{before[-1]}0'.split(',')), tuple(before[-1].split(','))
    assert found[path.name] == {'only in the saved file': [old], 'only from the graph': [new]}


def test_comparison_finds_a_moved_header(queried, tmp_path):
    saved = shutil.copytree(QUERIES, tmp_path / 'saved')
    path = saved / '05-monitoring-by-year.csv'
    header, first, *others = path.read_text(encoding='utf-8').splitlines()
    path.write_text('\n'.join([first, header, *others]) + '\n', encoding='utf-8')
    _, found = disagreements(queried, saved, tmp_path / 'work')
    assert list(found) == [path.name]


def test_graph_must_record_every_ontology_file():
    [name, *_] = corpuslib.VOCAB_FILES
    note = json.dumps(json.dumps({name: {'url': 'urn:toy:file', 'sha256': '0' * 64}}))[1:-1]
    store = Store()
    store.load(PREFIXES + f'ex:build a prov:Activity ; rdfs:comment "Ontology files used: {note}" .', format=RdfFormat.TURTLE)
    with pytest.raises(AssertionError, match='records these ontology files'):
        ontology_files(store)


def test_ontology_file_must_open_and_have_the_recorded_hash(tmp_path):
    source = tmp_path / 'source.ttl'
    file = {'url': source.as_uri(), 'sha256': '0' * 64}
    with pytest.raises(AssertionError, match='DOWNLOAD FAILED'):
        download('smn', file, tmp_path)
    source.write_text('# Another file.\n', encoding='utf-8')
    with pytest.raises(AssertionError, match='WRONG FILE'):
        download('smn', file, tmp_path)
    assert download('smn', {**file, 'sha256': corpuslib.sha256(source)}, tmp_path).read_bytes() == source.read_bytes()
