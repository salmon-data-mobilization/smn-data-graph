"""Answer a typed Chilko survival request against a host-pinned local release."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from salmongraph.graph import GraphBuilder, L

from cohort.akenhead_compare import MARINE_COMPARISON_DEFINITIONS, REFERENCE, REFERENCE_LINEAGE, REFERENCE_LOCATOR
from cohort.chilko import VERSION, require
from cohort.release_package import USE
from cohort.release_rules import COMMON, PSC, parse_holds, row_id
from cohort.survival import DEFINITIONS, POPULATION, S1, brood_cells, display, ratio
from cohort import recipe_evidence as policy
from cohort.slice import FIELDS as D1_FIELDS

OBS = 'observations.parquet'
ESTIMANDS = ('marine_age1', 'marine_age2', 'marine_all')
REFERENCES = ('none', 'akenhead_table_1')
FIELDS = {'release', 'population', 'year_basis', 'brood_years', 'estimand', 'comparison'}
WITNESS = (*COMMON, 'source', 'source_version', 'source_record', 'source_column', 'source_flags')
LOCAL_HOLDS = {'none', 'local-only', 'redistribution-unconfirmed'}
RULE = 'chilko-local-descriptive/v1'
SCOPE = 'descriptive use on this host only; not for model input, external model context, deposit or publication'
RC2_YEARS = range(1948, 2020)  # Declared Chilko scope of this release and source edition.
GRAIN = ('stage', 'estimand', 'age', 'age_basis', 'event_year_basis')
PROFILE = 'urn:smn:pilot:chilko-marine:v1'
REQUEST_LIMIT = 8192


def discovery_graph():
    """Generate a definitions-only, versioned RDF profile; no release or row is read."""
    graph = GraphBuilder()
    graph.add(PROFILE, 'rdf:type', 'skos:ConceptScheme', PROFILE)
    for series in ESTIMANDS + MARINE_COMPARISON_DEFINITIONS:
        node = f'{PROFILE}:{series}'
        graph.add(node, 'rdf:type', 'skos:Concept', PROFILE)
        graph.add(node, 'skos:inScheme', PROFILE, PROFILE)
        graph.add(node, 'skos:notation', L(series), PROFILE)
        graph.add(node, 'dcterms:subject', L('brood_year'), PROFILE)
        if series in MARINE_COMPARISON_DEFINITIONS:
            graph.add(node, 'dcterms:source', REFERENCE, PROFILE)
        for role, columns in zip(('numerator', 'denominator'), DEFINITIONS[series], strict=True):
            for col in columns:
                slot = f'{node}:{role}:{col}'
                graph.add(node, 'dcterms:hasPart', slot, PROFILE)
                graph.add(slot, 'dcterms:type', f'{PROFILE}:{role}', PROFILE)
                graph.add(slot, 'dcterms:identifier', L(col), PROFILE)
    return graph.nquads()


def _checked_bytes(path, expected, limit):
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, 'release member exceeds pilot size limit')
    require(hashlib.sha256(data).hexdigest() == expected, f'{path.name.removesuffix(".json")} pin mismatch')
    return data


def _strict_json(data):
    def object_pairs(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), 'duplicate JSON field')
        return result
    return json.loads(data, object_pairs_hook=object_pairs)


def _validate(request, pin):
    require(isinstance(request, dict) and request.keys() == FIELDS, 'invalid request fields')
    require(isinstance(pin, str) and re.fullmatch(r'[0-9a-f]{64}', pin) and request['release'] == pin,
            'release not admitted by this host')
    require(request['population'] == POPULATION and request['year_basis'] == 'brood_year',
            'only Chilko on a brood-year basis is supported')
    require(request['estimand'] in ESTIMANDS and request['comparison'] in REFERENCES,
            'unrecognized estimand or comparison')
    years = request['brood_years']
    require(isinstance(years, list) and 1 <= len(years) <= 20
            and all(type(y) is int and 1000 <= y <= 9999 for y in years) and len(years) == len(set(years)),
            'expected 1–20 distinct four-digit brood years')
    return sorted(years)


def _rows(db, columns, params):
    query = db.execute(f'SELECT {columns} FROM read_parquet(?) WHERE population = ? AND source = ? '
                       'AND brood_year IN (SELECT unnest(?)) AND source_column IN (SELECT unnest(?))', params)
    names = [item[0] for item in query.description]
    return [dict(zip(names, row, strict=True)) for row in query.fetchall()]


def _valid_grain(row):
    col = row['source_column']
    expected = ('recruit', 'returning recruits', col[-2:], 'Gilbert-Rich', 'return') if col.startswith('recruits_age') else (
        'smolt', 'outmigrants', '1' if col == S1 else '2', 'years rearing in freshwater', 'outmigration')
    return tuple(row[k] for k in GRAIN) == expected


def answer(folder, trusted_manifest_sha256, request, *, recipe_export=None, recipe_pin=None):
    """Return a local receipt. Folder and pin must come from the host, never the model."""
    years = _validate(request, trusted_manifest_sha256)
    estimand = request['estimand']
    manifest = _strict_json(_checked_bytes(folder / 'manifest.json', trusted_manifest_sha256, 256 * 1024))
    observation_pin = manifest['outputs'][OBS]
    require(manifest['use'] == USE and manifest['rights'].get('PSC') and
            re.fullmatch(r'[0-9a-f]{40}', manifest['code_commit']), 'unsupported release use, rights or build commit')
    snapshot = _checked_bytes(folder / OBS, observation_pin, 16 * 1024 * 1024)
    index = None
    if recipe_export is not None or not policy.legacy_release(observation_pin, manifest):
        require(recipe_export is not None and recipe_pin, 'host-pinned component evidence required')
        export = policy.Export(recipe_export)
        export.check_release_inputs(manifest)
        require(hashlib.sha256(json.dumps(export.pins, sort_keys=True).encode()).hexdigest() == recipe_pin,
                'component evidence pin mismatch')
        index = export.components(D1_FIELDS)
    with TemporaryDirectory(prefix='chilko-guard-') as temp:
        path = Path(temp) / OBS
        path.write_bytes(snapshot)
        with duckdb.connect() as db:
            cohorts = _cohorts(db, path, years, estimand, index)

    comparison = {'status': 'not_requested'}
    if request['comparison'] == 'akenhead_table_1':
        comparison = {'status': 'incompatible_estimand', 'reference': REFERENCE, 'locator': REFERENCE_LOCATOR,
                      'lineage': REFERENCE_LINEAGE, 'comparison_definitions': list(MARINE_COMPARISON_DEFINITIONS),
                      'reason': 'Table 1 prints components for an all-ages comparison, not annual age-matched ratios.'}
    return dict(rule=RULE, profile=PROFILE, profile_sha256=hashlib.sha256(discovery_graph()).hexdigest(),
                scope=SCOPE, population=POPULATION, year_basis='brood_year', estimand=estimand,
                release=dict(manifest_sha256=trusted_manifest_sha256, observations_sha256=observation_pin,
                             build_commit=manifest['code_commit']), comparison=comparison, cohorts=cohorts)


def _cohorts(db, path, years, estimand, index):
    required = sum(DEFINITIONS[estimand], ())
    cohorts = []
    params = [str(path), POPULATION, PSC, [y for y in years if y in RC2_YEARS], list(required)]
    rows = _rows(db, ', '.join(('brood_year', 'unit', *GRAIN, *WITNESS)), params) if params[3] else []
    allowed = {}
    for year in years:
        if year not in RC2_YEARS:
            cohorts.append(dict(brood_year=year, status='out_of_release', value=None))
            continue
        selected = [r for r in rows if r['brood_year'] == year]
        valid = all(r['rights'] == 'PSC' and parse_holds(r['holds']) <= LOCAL_HOLDS for r in selected)
        if not valid:
            cohorts.append(dict(brood_year=year, status='blocked', value=None, reason='local use not allowed'))
            continue
        if index is not None:
            denied = policy.Abstentions()
            for row in _rows(db, '*', [*params[:3], [year], params[4]]):
                denied.blocked(POPULATION, policy.component(row, index), 'age', 'smolt scope')
            if denied:
                cohorts.append(dict(brood_year=year, status='blocked', value=None, abstained=denied.report()))
                continue
        # An absent required row is different from a present, explicitly null observation.
        require(len(selected) == len(required) and {r['source_column'] for r in selected} == set(required),
                'missing or duplicate expected observation')
        require(all(_valid_grain(r) for r in selected), 'invalid stage, estimand, age basis or event basis')
        require(all(r['source_version'] == VERSION and r['unit'] == 'fish' and
                    r['row_id'] == row_id(r, 'observations') and all(r[k] for k in WITNESS) for r in selected),
                'invalid observation edition, unit or witness')
        if any(r['evidence_status'] not in {'reproduced', 'no_value'} for r in selected):
            cohorts.append(dict(brood_year=year, status='unsupported', value=None, reason='insufficient recorded evidence'))
            continue
        allowed[year] = {r['source_column']: r for r in selected}

    if allowed:
        values = _rows(db, 'population, brood_year, source, source_column, value',
                       [*params[:3], sorted(allowed), params[4]])
        for row in values:
            witness = allowed[row['brood_year']][row['source_column']]
            require(((row['value'] is None) == (witness['evidence_status'] == 'no_value'))
                    and (row['value'] is None or row['value'] >= 0), 'observation value inconsistent with evidence')
            row.update(unit=witness['unit'], source_flags=witness['source_flags'])
        for year, brood in brood_cells(values).items():
            computed = ratio(brood, year, estimand)
            evidence = [{k: allowed[year][col][k] for k in WITNESS} for col in required]
            holds = {h for r in evidence for h in parse_holds(r['holds'])} - {'none'}
            cohorts.append(dict(brood_year=year, value=display(computed['value']) or None,
                                status='no_estimate' if computed['null_reason'] else computed['completeness'],
                                completeness=computed['completeness'], null_reason=computed['null_reason'] or None,
                                bound=computed['bound'] or None, components_missing=computed['components_missing'],
                                holds=sorted(holds), evidence=evidence))
    return sorted(cohorts, key=lambda r: r['brood_year'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release_directory', type=Path, help='Host-configured release directory')
    parser.add_argument('--trusted-manifest-sha256', required=True, help='Host-configured manifest digest')
    parser.add_argument('--recipe-export', type=Path)
    parser.add_argument('--trusted-recipe-pin')
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
        require(len(data) <= REQUEST_LIMIT, 'request too large')
        request = _strict_json(data)
        result = answer(args.release_directory, args.trusted_manifest_sha256, request,
                        recipe_export=args.recipe_export, recipe_pin=args.trusted_recipe_pin)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError, duckdb.Error):
        # Do not echo denied request data, malformed evidence or internal paths.
        print(json.dumps({'status': 'rejected', 'reason': 'invalid request or release evidence'}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())