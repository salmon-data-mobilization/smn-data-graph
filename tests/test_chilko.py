"""Pilot extraction checks; integration portion requires local pinned sources."""
import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('chilko', Path(__file__).resolve().parents[1] / 'cohort/chilko.py')
c = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(c)


class Chilko(unittest.TestCase):
    def test_sentinel_and_zero(self):
        self.assertEqual(c.cell('-989898', {'-989898'}), '')
        self.assertEqual(c.cell('0', {'NA'}), '0')
        with self.assertRaises(ValueError):
            c.cell('-989898', {'NA'})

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
            self.assertEqual(len({(r['brood_year'], r['source_column']) for r in obs}), 90)
            self.assertEqual(sum(r['value'] != '' for r in obs), 75)
            src = dict(c.records(c.SUMMARY))
            for r in obs:
                v = src[int(r['source_record'])][r['source_column']]
                self.assertEqual(v, r['value'] if r['value'] else 'NA')
            self.assertEqual([r['recruit_cells_present'] for r in read('coverage')], ['13/13']*3+['12/13','9/13'])
            self.assertEqual([r['difference'] for r in read('reference_checks')], ['-263','-364','1811','-113851','-1131'])
            cross = read('pse_comparison')
            self.assertEqual(len(cross), 20)
            self.assertEqual(sum(r['verdict']=='no CU-year row' for r in cross), 10)
            summer = [r for r in cross if r['cuid']=='721']
            self.assertEqual([int(r['difference_pse_minus_psc']) for r in summer if r['pse_column']=='observed_count'], [0]*5)
            self.assertEqual([int(r['difference_pse_minus_psc']) for r in summer if r['pse_column']=='estimated_count'], [-9109,-21187,-15944,-10162,-3956])