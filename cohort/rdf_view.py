"""Read an assessed cohort release into a local, sorted RDF view. See docs/release-rdf-view.md."""

import argparse
import heapq
import json
import os
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from functools import lru_cache
from itertools import chain
from pathlib import Path

import duckdb
from pyoxigraph import NamedNode
from salmongraph import iri
from salmongraph.graph import L, N
from salmongraph.io.det import sha256_file


SMOLT = 'http://vocab.nerc.ac.uk/collection/S11/current/S1173/'
TIME = 'http://www.w3.org/2006/time#'
AGE_BASES = {'European F.O': 'smn:EuropeanAgeNotation', 'Gilbert-Rich': 'smn:GilbertRichAgeNotation'}
# Count estimands defined by the cohort recipes, release.pse_rows and bristol_bay.observations.
ABUNDANCES = {'total spawners', 'effective female spawners', 'outmigrants', 'fry estimate',
              'returning recruits', 'estimated spawner abundance', 'observed spawner count',
              'inshore run by age', 'sockeye escapement'}
node = lru_cache(maxsize=8192)(N)


def key(*parts):
    # JSON preserves boundaries and distinguishes a missing component from the string "None".
    return iri.stable_key(json.dumps(parts, ensure_ascii=False, separators=(',', ':')), length=32)


def local(kind, *parts):
    return iri.ident(kind, 'cohort', key(*parts))


def numeric(value):
    if isinstance(value, Decimal):
        return L(format(value, 'f'), 'xsd:decimal')
    if type(value) not in (int, float):
        raise ValueError('expected a numeric release value')
    return L(value)


def observation(r, item, add):
    source, prop, stage = r.get('source'), r.get('estimand'), r.get('stage')
    if prop:
        variable = local('variable', 'observations', source, prop, stage, r.get('unit'))
        quantity = local('estimand', source, prop, r.get('unit'))
        add(item, 'sosa:observedProperty', variable)
        add(variable, 'iop:hasProperty', quantity)
        add(quantity, 'rdfs:label', L(prop))
        if prop in ABUNDANCES and r.get('unit') in ('fish', 'thousands of fish'):
            add(quantity, 'rdf:type', 'smn:Abundance')
        if stage:
            add(variable, 'iop:hasConstraint', SMOLT if stage == 'smolt' else iri.code('life-stage', stage))
        if unit := r.get('unit'):
            add(variable, 'qudt:hasUnit', iri.code('release-unit', unit))
    if stage:
        add(item, 'dwc:lifeStage', L(stage))
    if pop := r.get('population'):
        add(item, 'sosa:hasFeatureOfInterest', iri.ident('system', 'cohort', pop))
    if r.get('event_year') is not None:
        add(item, 'dcterms:temporal', L(r['event_year'], 'xsd:gYear'))
    if basis := r.get('event_year_basis'):
        add(item, 'dcterms:type', iri.code('event-year-basis', basis))
    if r.get('age') or r.get('age_basis'):
        field = local('age-field', item)
        add(field, 'dcterms:isPartOf', item)
        if age := r.get('age'):
            add(field, 'rdf:value', L(age))
        if basis := r.get('age_basis'):
            assignment = local('age-assignment', item)
            add(assignment, 'dcterms:subject', field)
            add(assignment, 'rdf:value', AGE_BASES.get(basis) or iri.code('age-basis', basis))


def exposure(r, item, add):
    # The object is a statistic over a region and window, not one of its inputs.
    name, stat = r.get('variable'), r.get('statistic')
    if name:
        variable = local('variable', 'exposures', name, stat, r.get('unit'))
        add(item, 'sosa:observedProperty', variable)
        add(variable, 'iop:hasProperty', iri.code('window-variable', name))
        if stat:
            add(variable, 'dcterms:type', iri.code('window-statistic', stat))
        if unit := r.get('unit'):
            add(variable, 'qudt:hasUnit', iri.code('release-unit', unit))
    if region := r.get('region'):
        add(item, 'sosa:hasFeatureOfInterest', iri.ident('region', 'cohort', region))
    if pop := r.get('population'):
        add(item, 'dcterms:subject', iri.ident('system', 'cohort', pop))
    if stage := r.get('stage'):
        add(item, 'dcterms:type', iri.code('window-stage', stage))
    if age := r.get('age'):
        field = local('age-field', item)
        add(field, 'dcterms:isPartOf', item)
        add(field, 'rdf:value', L(age))
    if r.get('window_start') or r.get('window_end'):
        interval = local('interval', item)
        add(item, 'sosa:phenomenonTime', interval)
        add(item, 'dcterms:temporal', interval)
        for col, pred in [('window_start', 'hasBeginning'), ('window_end', 'hasEnd')]:
            if date := r.get(col):
                instant = iri.ident('date', 'cohort', date.isoformat())
                add(interval, TIME + pred, instant)
                add(instant, TIME + 'inXSDDate', L(date))


def lineage(r, item, add):
    if source := r.get('source'):
        product = local('source', r.get('authority'), source, r.get('source_version'))
        add(item, 'dcterms:source', product)
        add(product, 'dcterms:identifier', L(source))
        if edition := r.get('source_version'):
            add(product, 'dcat:version', L(edition))
        add(item, 'prov:wasDerivedFrom', product)
        records = set()
        if r.get('source_record') is not None:
            records.add(r['source_record'])
        if proof := r.get('recipe_evidence'):
            records.update(json.loads(proof)['records'])
        for record in records:
            cell = local('source-location', product, record, r.get('source_column'))
            add(item, 'prov:hadPrimarySource', cell)
            add(cell, 'dcterms:isPartOf', product)
            add(cell, 'dcterms:identifier', L(record))
            if col := r.get('source_column'):
                add(cell, 'dcterms:description', L(col))
    # Explicit links only. Informed-by relates activities, never two observations.
    for col, pred in [('derived_from_iri', 'prov:wasDerivedFrom'), ('primary_source_iri', 'prov:hadPrimarySource')]:
        if target := r.get(col):
            add(item, pred, NamedNode(target))
    if act := r.get('generation_activity_iri'):
        add(item, 'prov:wasGeneratedBy', NamedNode(act))
        if prior := r.get('informed_by_activity_iri'):
            add(act, 'prov:wasInformedBy', NamedNode(prior))


def assess(r, item, manifest, add):
    use = manifest.get('use')
    claim = local('assessment', item, use)
    add(claim, 'dcterms:subject', item)
    if use:
        use_id = iri.code('intended-use', key(use))
        add(claim, 'dcterms:type', use_id)
        add(use_id, 'rdfs:label', L(use))
    if status := r.get('evidence_status'):
        add(claim, 'dcterms:type', iri.code('evidence-status', status))
    if policies := r.get('holds'):
        for hold in policies.split(';'):
            add(claim, 'dcterms:accessRights', L(hold))
    if rights := r.get('rights'):
        rule = local('rights', rights, manifest.get('rights', {}).get(rights))
        add(claim, 'dcterms:rights', rule)
        add(rule, 'dcterms:identifier', L(rights))
        if statement := manifest.get('rights', {}).get(rights):
            add(rule, 'dcterms:description', L(statement))


def project(folder: Path, output: Path):
    """Write a new view, never modify an existing file or the input release."""
    if folder.resolve() in output.resolve().parents or output.exists():
        raise ValueError('choose a new output file outside the release')
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    version = manifest.get('profile') or sha256_file(folder / 'manifest.json')
    graph = N(iri.named_graph('cohort', version, 'cube'))
    suffix = f' {graph} .\n'.encode()
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp, duckdb.connect() as db, ExitStack() as stack:
        # Merge sorted batches so memory does not grow with the number of quads.
        runs = []
        batch = set()

        def add(s, p, o):
            obj = node(o) if isinstance(o, str) else o
            batch.add(f'{node(s)} {node(p)} {obj}'.encode() + suffix)

        def flush():
            path = Path(tmp) / str(len(runs))
            with path.open('wb') as handle:
                handle.writelines(sorted(batch))
            runs.append(path)
            batch.clear()

        tables = [('observations', observation), ('exposures', exposure)]
        if 'native_only.parquet' in manifest['outputs']:
            tables.append(('native_only', None))
        for table, emit in tables:
            path = folder / (table + '.parquet')
            if sha256_file(path) != manifest['outputs'][path.name]:
                raise ValueError(f'pin mismatch: {table}')
            result = db.execute('FROM read_parquet(?)', [str(path)])
            cols = [c[0] for c in result.description]
            seen = set()
            for values in chain.from_iterable(iter(lambda: result.fetchmany(1024), [])):
                r = dict(zip(cols, values, strict=True))
                rid = r['row_id']
                if not rid or rid in seen:
                    raise ValueError(f'missing or duplicate row_id in {table}')
                seen.add(rid)
                item = iri.obs('cohort', version, table, rid)
                add(item, 'dcterms:isPartOf', iri.table('cohort', version, table))
                add(graph.value, 'prov:wasDerivedFrom', item)
                if emit is not None:
                    add(item, 'rdf:type', 'sosa:Observation')
                    if r.get('brood_year') is not None:
                        add(item, 'smn:broodYear', L(r['brood_year'], 'xsd:gYear'))
                    if r.get('value') is not None:
                        add(item, 'sosa:hasSimpleResult', numeric(r['value']))
                    emit(r, item, add)
                lineage(r, item, add)
                assess(r, item, manifest, add)
                if len(batch) >= 32000:
                    flush()
        flush()
        ready = Path(tmp) / 'view.nq'
        with ready.open('wb') as out:
            previous = None
            for line in heapq.merge(*(stack.enter_context(p.open('rb')) for p in runs)):
                if line != previous:
                    out.write(line)
                    previous = line
        os.link(ready, output)  # atomic, will not replace an existing file


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('release', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    project(args.release, args.output)