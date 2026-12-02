"""Offline index of IRIs declared in canonical SDP metadata and matched SDK decompositions.

Run from the graph checkout: python -m pipelines.used_identifiers PACKAGE
Writes deterministic JSON to stdout. Records count from 1 including the CSV
header. These are metadata uses, not observations, accepted mappings or proof
that every enumerated code occurs in data. No observation data, corpus graphs,
network lookups, candidate lists or SSSOM mapping targets are traversed. Optionally
supply --snapshot RELATIVE_TURTLE EXPECTED_SHA256. Only subjects already used
in metadata receive a pin. authority_version means the term's literal version
as stated in that supplied snapshot, not a verified release. original_version
stays null: checking a snapshot now cannot establish what a producer used.
Source-version text in a decomposition is preserved verbatim on that use.
"""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

import pyoxigraph as ox
from metasalmonpy import read_sdp_measurement_decompositions
from metasalmonpy.observation_structures import SOSA_USED_PROCEDURE
from metasalmonpy.sdp_schema import sdp_schema_field_names


def _read(root, relative):
    path = root / relative
    if Path(relative).is_absolute() or '..' in Path(relative).parts or path.resolve() != path:
        raise ValueError(f'Expected a package-local non-symlink path: {relative}')
    return path.read_bytes()


def _use(identifiers, iri, **locator):
    try:
        ox.NamedNode(iri)
    except ValueError as error:
        raise ValueError(f'Invalid {locator["field"]}: {locator["path"]}:{locator["record"]}') from error
    entry = identifiers.setdefault(iri, dict(uses=[], original_version=None, authority_version=None, pin=None))
    entry['uses'].append(locator)


def _decompositions(root, files, identifiers):
    base = 'metadata/semantic/measurement-decompositions'
    csv_path, manifest_path = base + '.csv', base + '.json'
    if not any((root / p).exists() or (root / p).is_symlink() for p in (csv_path, manifest_path)):
        return
    # The SDK validates the manifest, CSV byte hash, order and dictionary bindings.
    rows = read_sdp_measurement_decompositions(root)
    manifest = _read(root, manifest_path)
    if json.loads(manifest) != rows.attrs['manifest']:
        raise ValueError('Decomposition manifest changed during indexing')
    files[csv_path] = rows.attrs['manifest']['artifact']['sha256']
    files[manifest_path] = hashlib.sha256(manifest).hexdigest()
    for record, row in enumerate(rows.itertuples(index=False), 2):
        if row.component_status != 'matched':
            continue
        _use(identifiers, row.component_iri, path=csv_path, record=record, field='component_iri',
             role=row.component_role, dataset_id=row.dataset_id, table_id=row.table_id,
             column_name=row.column_name, source_as_stated=row.source,
             source_version_as_stated=row.source_version, source_url_as_stated=row.source_url)


def _attach_snapshot(root, identifiers, snapshot):
    relative, expected = snapshot
    raw = _read(root, relative)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected:
        raise ValueError(f'SHA-256 mismatch: {relative}')
    recorded = {}
    for quad in ox.parse(raw, format=ox.RdfFormat.TURTLE):
        if not isinstance(quad.subject, ox.NamedNode) or quad.subject.value not in identifiers:
            continue
        values = recorded.setdefault(quad.subject.value, set())
        if (quad.predicate.value in ('http://purl.org/pav/version', 'http://www.w3.org/2002/07/owl#versionInfo')
                and isinstance(quad.object, ox.Literal) and quad.object.value.strip()):
            values.add(quad.object.value)
    for iri, values in recorded.items():
        if len(values) > 1:
            raise ValueError(f'Conflicting explicit term versions in {relative}: {iri}')
        identifiers[iri]['pin'] = dict(path=str(relative), sha256=digest)
        identifiers[iri]['authority_version'] = next(iter(values), None)


def index_package(package, *, snapshot=None):
    """Return exact IRI -> source uses, without expanding or rewriting the IRI."""
    root = Path(package).resolve(strict=True)
    identifiers, files = {}, {}
    for table in ('dataset', 'tables', 'column_dictionary', 'codes', 'observation_components'):
        relative = f'metadata/{"structure/" if table == "observation_components" else ""}{table}.csv'
        try:
            raw = _read(root, relative)
        except FileNotFoundError:
            if table in ('codes', 'observation_components'):
                continue
            raise
        files[relative] = hashlib.sha256(raw).hexdigest()
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        fields = sdp_schema_field_names(table, source='vendored')
        if reader.fieldnames != fields:
            raise ValueError(f'Unexpected canonical header: {relative}')
        slots = [f for f in fields if f.endswith('_iri')]
        for record, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f'Wrong cell count: {relative}:{record}')
            context = {k: row[k] for k in ('dataset_id', 'table_id', 'column_name', 'code_value', 'observation_structure_id', 'component_role') if row.get(k)}
            for field in slots:
                if not row[field]:
                    continue
                # Semicolon lists are exclusive to constraints; a scalar IRI may contain ';'.
                tokens = row[field].split(';') if field == 'constraint_iri' else [row[field]]
                for token in tokens:
                    iri = token.strip()
                    role = field.removesuffix('_iri')
                    if field == 'term_iri':
                        role = 'code_term' if table == 'codes' else ('measurement' if row['column_role'] == 'measurement' else 'column_term')
                    _use(identifiers, iri, path=relative, record=record, field=field, role=role, **context)
    _decompositions(root, files, identifiers)
    # A code allowed in a procedure-bound column is a declaration, not a record of use.
    bindings = {}

    def column(use):
        return tuple(use.get(k) for k in ('dataset_id', 'table_id', 'column_name'))

    for use in identifiers.get(SOSA_USED_PROCEDURE, {}).get('uses', []):
        if use['role'] == 'component_relation' and use.get('component_role') == 'attribute':
            bindings.setdefault(column(use), []).append(use)
    for entry in identifiers.values():
        for use in entry['uses']:
            if use['role'] == 'code_term' and column(use) in bindings:
                use['procedure_bindings'] = bindings[column(use)]
    if snapshot is not None:
        _attach_snapshot(root, identifiers, snapshot)
    return dict(scope='declared-sdp-metadata', files=files, identifiers=identifiers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--snapshot', nargs=2, metavar=('RELATIVE_TURTLE', 'EXPECTED_SHA256'))
    args = parser.parse_args()
    print(json.dumps(index_package(args.package, snapshot=args.snapshot), ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()