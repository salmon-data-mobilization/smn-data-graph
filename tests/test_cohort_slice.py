"""Offline D1 integration, including one optional owner-supplied local fixture."""

import csv
import json
import os
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import duckdb
import pyoxigraph as ox

from cohort.slice import TABLES, USES, build, candidates, evidence_status, number, project, read_record
from salmongraph import iri
from salmongraph.io import det

FIXTURE = Path(__file__).parent / 'fixtures' / 'cohort'
DATASET = 'fictional-d1'


def receipt():
    return json.loads((FIXTURE / 'receipt.json').read_bytes())


class CohortSlice(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / 'out'

    def test_stored_projection_and_candidates(self):
        basis = receipt()
        source = FIXTURE / 'fictional-source.csv'
        ref = FIXTURE / 'fictional-checks.txt'
        self.assertEqual(set(basis['holds']), {det.sha256_file(source), det.sha256_file(ref)})
        build(FIXTURE, self.out, DATASET, basis)
        with duckdb.connect() as db:
            rows = db.execute('SELECT source_record, source_column, value, value_lexical, obs_iri '
                              'FROM read_parquet(?) ORDER BY 1,2', [str(self.out / TABLES[0])]).fetchall()
            with source.open() as f:
                raw = list(csv.DictReader(f))
            for rec, col, value, lexical, obs in rows:
                cell = raw[rec - 2][col]
                self.assertEqual(value, None if cell == 'NA' else Decimal(cell))
                self.assertEqual(lexical, None if cell == 'NA' else cell)
                self.assertEqual(obs, iri.obs(DATASET, 'example-v1', det.sha256_file(source), rec, col))
            states = db.execute('SELECT obs_iri, intended_use, evidence_status FROM read_parquet(?)',
                                [str(self.out / TABLES[1])]).fetchall()
            self.assertEqual(project(db, self.out), (self.out / 'discovery.nq').read_bytes())
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(states), 4 * len(USES))
        self.assertEqual([r[2] for r in sorted(states) if r[1] == 'trend'],
                         ['reproduced', 'unsupported', 'contested', 'quote-verified'])
        self.assertEqual(candidates(self.out, 'trend'), [(rows[0][-1], Decimal(0))])
        self.assertEqual(candidates(self.out, 'stock_recruit'), [])
        self.assertEqual(candidates(self.out, 'regional_sum'), [])
        for unspecified in (None, '', '*', 'humanAccepted'):
            with self.assertRaises(ValueError):
                candidates(self.out, unspecified)

        store = ox.Store()
        store.load(path=self.out / 'discovery.nq', format=ox.RdfFormat.N_QUADS)
        found = store.query('''SELECT ?cell ?use ?status WHERE { GRAPH ?g {
          ?claim <http://purl.org/dc/terms/subject> ?cell ; <http://purl.org/dc/terms/type> ?use, ?status .
          FILTER(CONTAINS(STR(?use), '/intended-use/') && CONTAINS(STR(?status), '/evidence-status/')) }}''')
        self.assertEqual({tuple(x.value for x in row) for row in found},
                         {(obs, iri.code('intended-use', use), iri.code('evidence-status', status))
                          for obs, use, status in states})
        self.assertFalse(any(q.predicate.value.endswith(('reviewStatus', 'hasSimpleResult', 'sameAs')) for q in store))
        self.assertIn('urn:sha256:' + det.sha256_file(ref), (self.out / 'discovery.nq').read_text())

    def test_repeatable_and_tamper_evident(self):
        def snapshot(folder):
            return {p.name: p.read_bytes() for p in folder.iterdir()}
        build(FIXTURE, self.out, DATASET, receipt())
        second = self.root / 'other'
        build(FIXTURE, second, DATASET, receipt())
        self.assertEqual(snapshot(self.out), snapshot(second))
        with self.assertRaisesRegex(ValueError, 'already exists'):
            build(FIXTURE, self.out, DATASET)
        (second / TABLES[1]).write_bytes(b'not the pinned table')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            candidates(second, 'trend')

    def test_rights_and_evidence_are_independent(self):
        for mode in ('held source', 'held reference', 'unknown reference'):
            with self.subTest(mode=mode):
                basis = receipt()
                first = basis['checks'][0]
                dep = first['source_sha256' if mode == 'held source' else 'reference_sha256']
                if mode.startswith('held'):
                    basis['holds'][dep] = ['hold:example']
                else:
                    del basis['holds'][dep]
                folder = self.root / mode
                build(FIXTURE, folder, DATASET, basis)
                with duckdb.connect() as db:
                    self.assertEqual(db.execute("SELECT hold_ids, unassessed_inputs FROM read_parquet(?) "
                                                "WHERE evidence_status='reproduced'", [str(folder / TABLES[1])]).fetchall(),
                                     [(['hold:example'], []) if mode.startswith('held') else ([], [dep])])
                self.assertEqual(candidates(folder, 'trend'), [])

    def test_fail_closed_on_invalid_receipts(self):
        with self.assertRaisesRegex(ValueError, 'duplicate JSON field'):
            read_record('{"holds":{"ref":["hold:x"],"ref":[]}}')
        for key, bad in [('source_record', True), ('source_record', 99), ('source_column', 'other'),
                         ('use', ''), ('outcome', 'humanAccepted'), ('locator', ''), ('test', 'bogus'),
                         ('reference_sha256', 'unversioned')]:
            with self.subTest(key=key, value=bad):
                basis = receipt()
                basis['checks'][0][key] = bad
                with self.assertRaises(ValueError):
                    build(FIXTURE, self.out, DATASET, basis)
                self.assertFalse(self.out.exists())
        for key, bad in [('dataset', 'other'), ('manifest_sha256', 'a' * 64), ('review_status', 'humanAccepted')]:
            basis = {**receipt(), key: bad}
            with self.assertRaises(ValueError):
                build(FIXTURE, self.out, DATASET, basis)

    def test_refuses_mismatched_or_duplicate_cells(self):
        src = self.root / 'd1'
        shutil.copytree(FIXTURE, src)
        observations = src / 'observations.csv'
        lines = observations.read_text().splitlines()
        observations.write_text('\n'.join([*lines, lines[-1]]) + '\n')
        with self.assertRaisesRegex(ValueError, 'export hash mismatch'):
            build(src, self.out, DATASET)
        self.assertFalse(self.out.exists())
        manifest = json.loads((src / 'manifest.json').read_bytes())
        manifest['outputs']['observations.csv'] = det.sha256_file(observations)
        det.write_json(src / 'manifest.json', manifest)
        with self.assertRaises(duckdb.ConstraintException):
            build(src, self.out, DATASET)
        self.assertFalse(self.out.exists())

    def test_negative_evidence_and_exact_numbers(self):
        def state(*outcomes, value=0):
            return evidence_status(value, [{'outcome': o} for o in outcomes])
        self.assertEqual(state('stable'), 'stable')
        self.assertEqual(state('reproduced', 'unstable'), 'contested')
        self.assertEqual(state('resolved', 'silent_mismatch'), 'contested')
        self.assertEqual(state('open', 'reproduced'), 'open-question')
        self.assertEqual(state('reproduced', 'unresolved'), 'unsupported')
        self.assertEqual(state('reproduced', value=None), 'unsupported')
        self.assertEqual(state('missing'), 'unsupported')
        for invalid in ('NA', '-1', 'nan', 'inf', '1' * 27, '0.' + '1' * 13):
            with self.assertRaises(ValueError):
                number(invalid)

    @unittest.skipUnless(os.environ.get('COHORT_D1_FIXTURE'), 'optional local D1 export not configured')
    def test_local_chilko_export_without_scoped_receipt(self):
        source = Path(os.environ['COHORT_D1_FIXTURE'])
        build(source, self.out, 'local-d1')
        with (source / 'observations.csv').open() as f:
            rows = list(csv.DictReader(f))
        with duckdb.connect() as db:
            self.assertEqual(db.execute('SELECT count(*), count(value) FROM read_parquet(?)',
                                        [str(self.out / TABLES[0])]).fetchone(),
                             (len(rows), sum(bool(r['value']) for r in rows)))
        for use in USES:
            self.assertEqual(candidates(self.out, use), [])