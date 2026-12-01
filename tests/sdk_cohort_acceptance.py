"""Explicit SDK-backed integration test; not part of the SDK-free discovery suite."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

import duckdb
import pandas as pd
import pyoxigraph as ox
from metasalmonpy import extract_sdp_observations, write_salmon_datapackage, write_sdp_observation_structures

from cohort.slice import FIELDS, USES, build, candidates
from salmongraph.io import det


# The example's stated dimensions and units, not a schema inferred from column names.
GRAINS = {'parents': ('cu', 'brood'), 'recruits': ('cu', 'brood', 'age', 'returned')}


def make_package(path):
    ids = dict(dataset_id='fictional-mixed', table_id='series')
    columns = ['cu', 'brood', 'age', 'returned', 'parents', 'recruits']
    data = pd.DataFrame([['CU:R', 2040, 4, 2044, 11, 0], ['CU:R', 2040, 5, 2045, 11, ''],
                         ['CU:B', 2040, 4, 2044, 11, 2]], columns=columns)
    write_salmon_datapackage({'series': data}, pd.DataFrame([dict(dataset_id=ids['dataset_id'],
        title='Fictional mixed grains', description='Synthetic software test.')]),
        pd.DataFrame([dict(**ids, table_label='Series', file_name='data/series.csv', description='Invented values.')]),
        pd.DataFrame([dict(**ids, column_name=c, column_label=c, column_description=c, required=False,
            column_role='measurement' if c in GRAINS else 'attribute', value_type='string' if c == 'cu' else 'integer',
            unit_label='fish' if c in GRAINS else '') for c in columns]), path=str(path))
    structures, components = [], []
    for measure, dims in GRAINS.items():
        key = dict(**ids, observation_structure_id=measure)
        structures.append(dict(**key, structure_label=measure, structure_description=measure))
        for i, col in enumerate((*dims, measure), 1):
            components.append(dict(**key, component_order=i, column_name=col, required_when_observed=True,
                component_role='measure' if col == measure else 'dimension', component_relation_iri=''))
    write_sdp_observation_structures(path, pd.DataFrame(structures), pd.DataFrame(components))


def bridge_fixture(normalized, resource, d1):
    """Fixture-specific D1 mapping. SDK values + explicit physical witnesses, not an SDP reader."""
    with resource.open() as f:
        physical = list(enumerate(csv.DictReader(f), 2))
    source_hash = det.sha256_file(resource)
    d1.mkdir()
    witness = d1 / 'logical.csv'
    observations = d1 / 'observations.csv'
    with witness.open('w', newline='') as wf, observations.open('w', newline='') as of:
        cells = csv.writer(wf)
        cells.writerow(['source_sha256', 'measure', 'records', 'value'])
        writer = csv.DictWriter(of, FIELDS)
        writer.writeheader()
        record = 1
        for measure, dims in GRAINS.items():
            projected = normalized['series::' + measure].to_dict('records')
            # Only add a gap for an actual blank physical recruit cell. Never fill in absent age or CU rows.
            gaps = [r for _, r in physical if measure == 'recruits' and r[measure] == '']
            for r in [*projected, *gaps]:
                value = str(r[measure])
                locations = [i for i, raw in physical if all(raw[k] == str(r[k]) for k in dims)
                             and raw[measure] == value]
                if not locations:
                    raise ValueError('projected measure has no matching physical cell')
                cells.writerow([source_hash, measure, json.dumps(locations), value])
                record += 1
                ages = measure == 'recruits'
                writer.writerow(dict(stock=r['cu'], brood_year=r['brood'], estimand=measure,
                    stage='recruit' if ages else 'parent spawner', age=r['age'] if ages else '',
                    age_basis='total years' if ages else '', event_year_basis='return' if ages else 'spawning',
                    event_year=r['returned'] if ages else r['brood'], value=value, unit='fish',
                    status='provisional' if value else 'source NA', uncertainty='not supplied', version='example-v1',
                    source=witness.name, source_record=record, source_column='value'))
    det.write_json(d1 / 'manifest.json', {
        'inputs': {witness.name: det.sha256_file(witness), resource.name: source_hash},
        'outputs': {observations.name: det.sha256_file(observations)},
    })


class MixedGrainAcceptance(unittest.TestCase):
    def test_official_projection_to_stored_cells_and_source_witnesses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package, d1, out = (root / name for name in ('package', 'd1', 'stored'))
            make_package(package)
            normalized = extract_sdp_observations(package, table_id='series')
            self.assertEqual({k: len(v) for k, v in normalized.items()}, {'series::parents': 2, 'series::recruits': 2})
            resource = package / 'data/series.csv'
            bridge_fixture(normalized, resource, d1)
            build(d1, out, 'fictional-mixed')

            graph = ox.Store()
            graph.load(path=out / 'discovery.nq', format=ox.RdfFormat.N_QUADS)
            with duckdb.connect() as db:
                rows = db.execute('SELECT stock, estimand, age, value, source_record, source_sha256, source_column, '
                                  'obs_iri FROM read_parquet(?) ORDER BY stock, estimand, age',
                                  [str(out / 'cohort.parquet')]).fetchall()
                states = db.execute('SELECT DISTINCT evidence_status, len(checks) FROM read_parquet(?)',
                                    [str(out / 'evidence_use.parquet')]).fetchall()
                self.assertEqual(states, [('unsupported', 0)])
            self.assertEqual([r[:4] for r in rows], [('CU:B', 'parents', None, 11), ('CU:B', 'recruits', '4', 2),
                ('CU:R', 'parents', None, 11), ('CU:R', 'recruits', '4', 0), ('CU:R', 'recruits', '5', None)])
            witness = d1 / 'logical.csv'
            with witness.open() as f:
                logical = list(csv.DictReader(f))
            with resource.open() as f:
                raw = list(csv.DictReader(f))
            for row, records in zip(rows, [[4], [4], [2, 3], [2], [3]], strict=True):
                cu, measure, _, value, record, sha, col, obs = row
                self.assertEqual((sha, col), (det.sha256_file(witness), 'value'))
                anchor = logical[record - 2]
                self.assertEqual((anchor['source_sha256'], anchor['measure'], json.loads(anchor['records'])),
                                 (det.sha256_file(resource), measure, records))
                for i in records:
                    self.assertEqual((raw[i-2]['cu'], raw[i-2][measure]), (cu, '' if value is None else str(int(value))))
                self.assertTrue(graph.query(f'''ASK {{ GRAPH ?g {{ <{obs}>
                    <http://www.w3.org/ns/prov#wasDerivedFrom> <urn:sha256:{sha}> ;
                    <http://purl.org/dc/terms/identifier> "record {record}, column value" }} }}'''))
            for use in USES:
                self.assertEqual(candidates(out, use), [])


if __name__ == '__main__':
    unittest.main()