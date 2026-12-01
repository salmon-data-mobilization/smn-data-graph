"""Offline, official SDK -> local logical Parquet, gaps and generated discovery RDF."""

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import pandas as pd
import pyoxigraph as ox
from metasalmonpy import write_salmon_datapackage, write_sdp_observation_structures

from cohort.sdp import build_sdp
from salmongraph.io import det


def make_package(path):
    ids = dict(dataset_id='fictional-mixed', table_id='series')
    columns = ['cu', 'brood', 'age', 'returned', 'parents', 'recruits']
    data = pd.DataFrame([['CU:R', 2040, 4, 2044, 11, 0], ['CU:R', 2040, 5, 2045, 11, ''],
                         ['CU:B', 2040, 4, 2044, 11, 2]], columns=columns)
    grains = {'parents': ('cu', 'brood'), 'recruits': ('cu', 'brood', 'age', 'returned')}
    write_salmon_datapackage({'series': data}, pd.DataFrame([dict(dataset_id=ids['dataset_id'],
        title='Fictional mixed grains', description='Synthetic software test.')]),
        pd.DataFrame([dict(**ids, table_label='Series', file_name='data/series.csv', description='Invented values.')]),
        pd.DataFrame([dict(**ids, column_name=c, column_label=c, column_description=c, required=False,
            column_role='measurement' if c in grains else 'attribute', value_type='string' if c == 'cu' else 'integer',
            unit_label='fish' if c in grains else '') for c in columns]), path=str(path))
    structures, components = [], []
    for measure, dims in grains.items():
        key = dict(**ids, observation_structure_id=measure)
        structures.append(dict(**key, structure_label=measure, structure_description=measure))
        for i, col in enumerate((*dims, measure), 1):
            components.append(dict(**key, component_order=i, column_name=col, required_when_observed=True,
                component_role='measure' if col == measure else 'dimension', component_relation_iri=''))
    write_sdp_observation_structures(path, pd.DataFrame(structures), pd.DataFrame(components))


class MixedGrainAcceptance(unittest.TestCase):
    @patch.dict(os.environ, {'METASALMONPY_SDP_SCHEMA_SOURCE': 'vendored'})
    def test_stored_observations_and_packaged_cell_witnesses(self):
        with tempfile.TemporaryDirectory() as tmp, duckdb.connect() as db:
            root = Path(tmp)
            package = root / 'package'
            make_package(package)
            resource = package / 'data/series.csv'
            # Two source spellings identify one logical dimension in the SDK.
            with resource.open(newline='') as f:
                reader = csv.DictReader(f)
                fields, rows = reader.fieldnames, list(reader)
            rows[1]['cu'] = ' CU:R '
            with resource.open('w', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            with resource.open() as f:
                physical = dict(enumerate(csv.DictReader(f), 2))
            self.assertEqual([physical[i]['cu'] for i in (2, 3)], ['CU:R', ' CU:R '])
            sha = det.sha256_file(resource)
            for measure, expected in [('parents', [('CU:B', 11, [4]), ('CU:R', 11, [2, 3])]),
                                      ('recruits', [('CU:B', 2, [4]), ('CU:R', 0, [2])])]:
                folder = root / measure
                build_sdp(package, folder, 'series', measure)
                graph = ox.Store()
                graph.load(path=folder / 'discovery.nq', format=ox.RdfFormat.N_QUADS)
                rows = db.execute(f'SELECT cu, {measure}, source_records, source_tokens, obs_iri FROM read_parquet(?) '
                                  'ORDER BY cu', [str(folder / 'logical.parquet')]).fetchall()
                self.assertEqual([r[:3] for r in rows], expected)
                for cu, value, records, tokens, obs in rows:
                    self.assertEqual(tokens, [physical[i][measure] for i in records])
                    for i in records:
                        self.assertEqual(physical[i]['cu'].strip(), cu)
                        self.assertTrue(graph.query(f'''ASK {{ GRAPH ?g {{ <{obs}>
                            <http://www.w3.org/ns/prov#wasDerivedFrom> <urn:sha256:{sha}> ;
                            <http://purl.org/dc/terms/identifier> "record {i}, column {measure}" }} }}'''))
                gaps = db.execute('SELECT * FROM read_parquet(?)', [str(folder / 'gaps.parquet')]).fetchall()
                self.assertEqual(gaps, [] if measure == 'parents' else [(sha, 3, 'recruits', '')])
                replay = root / (measure + '-again')
                build_sdp(package, replay, 'series', measure)
                self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()},
                                 {p.name: p.read_bytes() for p in replay.iterdir()})
            (package / 'linked.csv').symlink_to(resource)
            with self.assertRaisesRegex(ValueError, 'inventory'):
                build_sdp(package, root / 'unsafe', 'series', 'parents')
            self.assertFalse((root / 'unsafe').exists())


if __name__ == '__main__':
    unittest.main()