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

from cohort.release_rules import flag_tokens, parse_holds
from cohort.mapping_terms import bindings

TIME = 'http://www.w3.org/2006/time#'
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


def year(value):
    if type(value) is not int:
        raise ValueError('expected an integer release year')
    return L(('-' if value < 0 else '') + f'{abs(value):04d}', 'xsd:gYear')


def add_unit(variable, unit, add):
    if unit:
        code = iri.code('release-unit', unit)
        add(variable, 'qudt:hasUnit', code)
        add(code, 'rdfs:label', L(unit))


def mapping(r, manifest):
    terms = bindings((r.get('recipe_evidence') or {}).get('terms', []))
    rulings = []
    for token in (r.get('assumptions') or '').split(';'):
        rule = manifest.get('assumption_evidence', {}).get(token)
        if rule is None:
            continue
        approved = bindings(rule['terms'])
        for role, value in approved.items():
            if terms.setdefault(role, value) != value:
                raise ValueError('conflicting row term evidence')
        if rule['kind'] == 'coordinator-inference':
            rulings.append((token, approved))
        elif rule['kind'] != '':
            raise ValueError('unknown assumption kind')
    return terms, rulings


def observation(r, item, add, manifest=None):
    source, prop, stage = r.get('source'), r.get('estimand'), r.get('stage')
    terms, rulings = mapping(r, manifest or {})
    # Empty evidence keeps the historical keys. Mapped keys include the whole tuple.
    scope = (r.get('source_version'), sorted(terms.items())) if terms else ()
    targets = {}
    if prop:
        variable = local('variable', 'observations', source, prop, stage, r.get('unit'), *scope)
        quantity = local('estimand', source, prop, r.get('unit'), *scope)
        add(item, 'sosa:observedProperty', variable)
        add(variable, 'iop:hasProperty', quantity)
        add(quantity, 'rdfs:label', L(prop))
        if 'property_class' in terms:
            add(quantity, 'rdf:type', terms['property_class'])
            targets['property_class'] = quantity
        if 'constraint_value' in terms:
            add(variable, 'iop:hasConstraint', terms['constraint_value'])
            targets['constraint_value'] = variable
        if stage:
            add(variable, 'iop:hasConstraint', iri.code('stage', stage))
        add_unit(variable, r.get('unit'), add)
    if pop := r.get('population'):
        add(item, 'sosa:hasFeatureOfInterest', iri.ident('system', 'cohort', pop))
    if r.get('event_year') is not None:
        add(item, 'dcterms:temporal', year(r['event_year']))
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
            if 'age_basis_value' in terms:
                add(assignment, 'rdf:value', terms['age_basis_value'])
                add(assignment, 'dcterms:source', iri.code('age-basis', basis))
                targets['age_basis_value'] = assignment
            else:
                add(assignment, 'rdf:value', iri.code('age-basis', basis))
    if targets.keys() != terms.keys():
        raise ValueError('mapped role missing native field')
    for token, approved in rulings:
        act = local('inference', item, token)
        assoc = local('association', act)
        plan = iri.code('assumption', token)
        # A shared variable is not itself the inferred observation. Only the age
        # assignment has its own row-local node; other inferences qualify the row.
        for target in {targets['age_basis_value'] if role == 'age_basis_value' else item for role in approved} or {item}:
            add(target, 'prov:wasGeneratedBy', act)
        add(act, 'dcterms:type', 'https://w3id.org/smn/profile/integration-harness/CoordinatorInference')
        add(act, 'prov:qualifiedAssociation', assoc)
        add(assoc, 'prov:hadPlan', plan)
        add(plan, 'rdf:type', 'prov:Plan')


def exposure(r, item, add):
    # The object is a statistic over a region and window, not one of its inputs.
    name, stat = r.get('variable'), r.get('statistic')
    if name:
        variable = local('variable', 'exposures', name, stat, r.get('unit'))
        add(item, 'sosa:observedProperty', variable)
        add(variable, 'iop:hasProperty', iri.code('window-variable', name))
        if stat:
            add(variable, 'dcterms:type', iri.code('window-statistic', stat))
        add_unit(variable, r.get('unit'), add)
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
        if authority := r.get('authority'):
            agent = iri.code('source-authority', authority)
            add(product, 'prov:wasAttributedTo', agent)
            add(agent, 'rdfs:label', L(authority))
        if edition := r.get('source_version'):
            add(product, 'dcat:version', L(edition))
        add(item, 'prov:wasDerivedFrom', product)
        records = set()
        if r.get('source_record') is not None:
            records.add(r['source_record'])
        if (proof := r.get('recipe_evidence')) is not None:
            records.update(proof['records'])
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
    for column, scheme in [('censor_reason', 'censor-reason'), ('source_status', 'source-status'), ('status', 'exposure-status')]:
        if value := r.get(column):
            add(claim, 'dcterms:type', iri.code(scheme, value))
    for column, scheme in [('contested_by', 'contested-by'), ('assumptions', 'assumption'), ('source_flags', 'source-flag')]:
        if value := r.get(column):
            for token in (flag_tokens(value) if column == 'source_flags' else value.split(';')):
                if column != 'source_flags' and token != token.strip():
                    raise ValueError(f'padded {column} token')
                if column == 'assumptions' and token != 'none' and token not in manifest['assumptions']:
                    raise ValueError('assumption not in manifest')
                code = iri.code(scheme, token)
                add(claim, 'dcterms:relation', code)
                if column == 'assumptions' and (statement := manifest.get('assumptions', {}).get(token)):
                    add(code, 'dcterms:description', L(statement))
        elif column in ('contested_by', 'assumptions'):
            raise ValueError(f'empty or null {column}')
    if (proof := r.get('recipe_evidence')) is not None:
        pending = proof['pending']
        if not isinstance(pending, list) or not all(isinstance(t, str) and t.strip() for t in pending):
            raise ValueError('expected a list of pending assertions')
        for token in pending:
            add(claim, 'dcterms:relation', iri.code('pending', token))
    if r['holds'] is None:
        raise ValueError('null holds')
    for hold in parse_holds(r['holds']):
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
    outputs = {p.relative_to(folder).as_posix(): sha256_file(p) for p in folder.rglob('*')
               if p.is_file() and p != folder / 'manifest.json'}
    if outputs != manifest['outputs']:
        raise ValueError('release output pin mismatch')
    known = {'observations.parquet', 'exposures.parquet', 'native_only.parquet'}
    if any('/' not in name and name.lower().endswith('.parquet') and name not in known for name in outputs):
        raise ValueError('unknown top-level Parquet table')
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
            result = db.execute('FROM read_parquet(?)', [str(path)])
            cols = [c[0] for c in result.description]
            for required in ('holds', 'contested_by', 'assumptions'):
                if required not in cols:
                    raise ValueError(f'missing {required} column in {table}')
            seen = set()
            for values in chain.from_iterable(iter(lambda: result.fetchmany(1024), [])):
                r = dict(zip(cols, values, strict=True))
                if (proof := r.get('recipe_evidence')) is not None:
                    r['recipe_evidence'] = json.loads(proof)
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
                        add(item, 'smn:broodYear', year(r['brood_year']))
                    if r.get('value') is not None:
                        add(item, 'sosa:hasSimpleResult', numeric(r['value']))
                    if emit is observation:
                        emit(r, item, add, manifest)
                    else:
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