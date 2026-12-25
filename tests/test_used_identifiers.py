import csv
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from pipelines.used_identifiers import index_package
from metasalmonpy.sdp_schema import sdp_schema_field_names


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_PACKAGE = ROOT / 'packages/psf-nuseds-cleaned'


class UsedIdentifiers(unittest.TestCase):
    def test_public_package_records_native_roles_and_exact_file_evidence(self):
        index = index_package(PUBLIC_PACKAGE)
        path = 'metadata/column_dictionary.csv'
        self.assertEqual(index['files'][path], hashlib.sha256((PUBLIC_PACKAGE / path).read_bytes()).hexdigest())
        measure = index['identifiers']['https://w3id.org/gcdfo/salmon#SpawnerAbundance']
        self.assertTrue(any(u['role'] == 'measurement' and u['path'] == path
                            and u['column_name'] == 'NATURAL_SPAWNERS_TOTAL' and u['record'] >= 2
                            for u in measure['uses']))
        term = index['identifiers']['http://purl.obolibrary.org/obo/NCBITaxon_74940']
        self.assertTrue(any(u['role'] == 'code_term' and u['code_value'] == 'Chinook' for u in term['uses']))
        self.assertIsNone(term['authority_version'])
        self.assertIsNone(term['pin'])

    def test_mixed_counts_are_not_called_spawners(self):
        # A MAX_ESTIMATE value can count removed fish or the total return. The table cu_year_largest_estimates sums it.
        identifiers = index_package(PUBLIC_PACKAGE)['identifiers']
        spawners = {'NATURAL_ADULT_SPAWNERS', 'NATURAL_JACK_SPAWNERS', 'NATURAL_SPAWNERS_TOTAL', 'Spawners'}
        mixed = {'MAX_ESTIMATE', 'largest_estimate'}
        # component_iri is a decomposition row: a column must not lose its rows when its term changes.
        for iri, fields, columns in (
            ('https://w3id.org/gcdfo/salmon#SpawnerAbundance', ['term_iri'], spawners),
            ('https://w3id.org/smn/SpawnerStageContext', ['constraint_iri', 'component_iri'], spawners),
            ('https://w3id.org/smn/Abundance', ['property_iri', 'component_iri'], spawners | mixed),
            ('https://w3id.org/smn/SalmonGroup', ['entity_iri', 'component_iri'], spawners | mixed),
        ):
            uses = {(u['field'], u.get('column_name', u['table_id'])) for u in identifiers[iri]['uses']}
            self.assertEqual(uses, {(f, c) for f in fields for c in columns}, iri)
        uses = identifiers['https://w3id.org/smn/ObservedRateOrAbundance']['uses']
        self.assertEqual({u.get('column_name', u['table_id']) for u in uses}, mixed | {'cu_year_largest_estimates'})

    def test_package_copies_agree(self):
        # datapackage.json repeats the dictionary, and term-gaps.csv repeats the gap rows of the decompositions.
        def rows(path):
            with (PUBLIC_PACKAGE / path).open(encoding='utf-8', newline='') as fp:
                return list(csv.DictReader(fp))

        dictionary = rows('metadata/column_dictionary.csv')
        [label] = [r['column_label'] for r in dictionary if r['column_name'] == 'largest_estimate']
        self.assertIn('largest NuSEDS estimate (spawners or total return)', label)
        names = {'name': 'column_name', 'title': 'column_label', 'description': 'column_description',
                 **{n: n for n in dictionary[0] if n.endswith('_iri') or n == 'term_type'}}
        resources = json.loads((PUBLIC_PACKAGE / 'datapackage.json').read_text(encoding='utf-8'))['resources']
        self.assertEqual(
            [[t['name'], *(f.get(n, '') for n in names)] for t in resources if isinstance(t['schema'], dict)
             for f in t['schema']['fields']],
            [[r['table_id'], *(r[n] for n in names.values())] for r in dictionary])
        gaps = {(r['table_id'], r['column_name'], 'I-ADOPT ' + r['component_role'], r['component_label'], r['rationale'])
                for r in rows('metadata/semantic/measurement-decompositions.csv') if r['component_status'] == 'gap'}
        listed = [tuple(r.values()) for r in rows('review/term-gaps.csv') if r['gap_kind'].startswith('I-ADOPT ')]
        self.assertEqual(sorted(listed), sorted(gaps))
        self.assertEqual({column for _, column, _, label, _ in gaps if label.startswith('mixed count scope')},
                         {'MAX_ESTIMATE', 'largest_estimate'})

    def test_decomposition_keeps_stated_source_separate_from_authority_pin(self):
        entry = index_package(PUBLIC_PACKAGE)['identifiers']['https://w3id.org/smn/Abundance']
        use = next(u for u in entry['uses'] if u['field'] == 'component_iri')
        self.assertEqual(use['source_version_as_stated'], 'local flattened build checked 2026-10-22')
        self.assertEqual(use['source_url_as_stated'], 'https://w3id.org/smn')
        self.assertIsNone(entry['authority_version'])
        self.assertIsNone(entry['pin'])

    def test_native_parameter_unit_and_method_need_no_namespace_registration(self):
        p01 = 'http://vocab.nerc.ac.uk/collection/P01/current/TEMPPR01/'
        p06 = 'http://vocab.nerc.ac.uk/collection/P06/current/UPAA/'
        procedure = 'https://example.org/local;procedure'
        first, second = 'urn:example:first', 'urn:example:second'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'metadata/structure').mkdir(parents=True)
            used_procedure = 'http://www.w3.org/ns/sosa/usedProcedure'
            for table, row in {
                'dataset': {'dataset_id': 'fixture', 'modified': '2026-01-01T00:00:00Z'},
                'tables': {'table_id': 'samples', 'method_iri': procedure},
                'column_dictionary': {'column_role': 'measurement', 'column_name': 'temperature', 'term_iri': p01, 'unit_iri': p06, 'constraint_iri': first + ';' + second},
                'codes': {'table_id': 'samples', 'column_name': 'how', 'code_value': 'A', 'term_iri': 'urn:example:method'},
                'observation_components': {'table_id': 'samples', 'column_name': 'how', 'observation_structure_id': 'temp_series', 'component_role': 'attribute', 'component_relation_iri': used_procedure},
            }.items():
                folder = root / ('metadata/structure' if table == 'observation_components' else 'metadata')
                with (folder / f'{table}.csv').open('w', newline='') as fp:
                    writer = csv.DictWriter(fp, fieldnames=sdp_schema_field_names(table, source='vendored'))
                    writer.writeheader()
                    writer.writerow({'dataset_id': 'fixture', **row})
            entries = index_package(root)['identifiers']
            self.assertEqual({k: e['uses'][0]['role'] for k, e in entries.items()},
                             {p01: 'measurement', p06: 'unit', procedure: 'method', first: 'constraint', second: 'constraint',
                              'urn:example:method': 'code_term', used_procedure: 'component_relation'})
            binding = entries['urn:example:method']['uses'][0]['procedure_bindings'][0]
            self.assertEqual((binding['path'], binding['record'], binding['observation_structure_id']),
                             ('metadata/structure/observation_components.csv', 2, 'temp_series'))
            self.assertTrue(all(e['authority_version'] is None and e['pin'] is None for e in entries.values()))

    def test_scoped_snapshot_requires_expected_bytes_and_preserves_unknown_versions(self):
        # Illustrative receipt, not a release assertion about either authority.
        unit = 'http://qudt.org/vocab/unit/NUM'
        taxon = 'http://purl.obolibrary.org/obo/NCBITaxon_74940'
        unused = 'https://example.org/unused'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(PUBLIC_PACKAGE / 'metadata', root / 'metadata')
            rel = 'vocab.ttl'
            raw = (f'<{unit}> <http://purl.org/pav/version> "test-version" .\n'
                   f'<{taxon}> <http://www.w3.org/2000/01/rdf-schema#seeAlso> <{unused}> .\n'
                   f'<{unused}> <http://purl.org/pav/version> "other" .\n').encode()
            (root / rel).write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            rows = index_package(root, snapshot=(rel, digest))['identifiers']
            self.assertEqual(rows[unit]['authority_version'], 'test-version')
            self.assertIsNone(rows[unit]['original_version'])
            self.assertEqual(rows[taxon]['pin'], {'path': rel, 'sha256': digest})
            self.assertIsNone(rows[taxon]['authority_version'])
            self.assertNotIn(unused, rows)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                index_package(root, snapshot=(rel, '0' * 64))
            with self.assertRaisesRegex(ValueError, 'package-local'):
                index_package(root, snapshot=('../vocab.ttl', digest))

    def test_reject_changed_decomposition_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(PUBLIC_PACKAGE / 'metadata', root / 'metadata')
            path = root / 'metadata/semantic/measurement-decompositions.csv'
            path.write_bytes(path.read_bytes().replace(b'checked 2026-10-22', b'checked 2026-10-23'))
            with self.assertRaisesRegex(ValueError, '(?i)sha256|sha-256|checksum'):
                index_package(root)