"""Pilot extraction checks; integration portion requires local pinned sources."""
import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from cohort import chilko as c


class Chilko(unittest.TestCase):
    def test_csv_io_under_cohort_encoding_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'example.csv'
            c.write_csv(path, [{'note': 'température'}])
            self.assertEqual(list(c.records(path)), [(2, {'note': 'température'})])

    def test_sentinel_and_zero(self):
        self.assertEqual(c.cell('-989898', {'-989898'}), '')
        self.assertEqual(c.cell('0', {'NA'}), '0')
        with self.assertRaises(ValueError):
            c.cell('-989898', {'NA'})

    # Structure and determinism only: no source values or check outcomes belong in Git.
    @unittest.skipUnless(all(p.exists() for p in c.PINS), 'local source snapshots required')
    def test_pinned_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            c.build(out)
            snapshot = {p.name:p.read_bytes() for p in out.iterdir()}
            c.build(out)
            self.assertEqual(snapshot, {p.name:p.read_bytes() for p in out.iterdir()})
            def read(name):
                with (out / (name+'.csv')).open() as f:
                    return list(csv.DictReader(f))
            obs = read('observations')
            self.assertEqual(len({(r['brood_year'], r['source_column']) for r in obs}), len(obs))
            src = dict(c.records(c.SUMMARY))
            for r in obs:
                v = src[int(r['source_record'])][r['source_column']]
                self.assertEqual(v, r['value'] if r['value'] else 'NA')
            for r in read('coverage'):
                present, total = map(int, r['recruit_cells_present'].split('/'))
                self.assertEqual(total - present, len(r['missing_recruit_age_codes'].split(';')) if total > present else 0)
            for r in read('reference_checks'):
                self.assertEqual(Decimal(r['difference']), Decimal(r['psc']) - Decimal(r['printed']))
            for r in read('pse_comparison'):
                if r['pse_value']:
                    self.assertEqual(Decimal(r['difference_pse_minus_psc']),
                                     Decimal(r['pse_value']) - Decimal(r['psc_total_spawners']))
                else:
                    self.assertIn(r['verdict'], {'no CU-year row', 'no value'})
