"""Pilot extraction checks; integration portion requires local pinned sources."""
import csv
import hashlib
import json
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from cohort import chilko as c
import pytest


def test_year_selection_is_repeatable_and_guards_existing_outputs(tmp_path, monkeypatch):
    intake = tmp_path / 'intake'
    def local(path):
        dest = intake / path.relative_to(c.INTAKE)
        dest.parent.mkdir(parents=True, exist_ok=True)
        return dest

    base = dict(dataset_version=c.VERSION, production_stock_code='7', production_stock_name='Chilko')
    counts = dict(total_broodyr_spawners='45', total_broodyr_EFS='18', total_broodyr_age1_smolt='90',
                  total_broodyr_age2_smolt='10', total_broodyr_fry_estimate='NA')
    fake_rows = [dict(base, **counts, broodyr=y, **{'recruits_age'+a:'NA' for a in c.AGES}) for y in range(2014, 2020)]
    next(row for row in fake_rows if row['broodyr'] == 2018).update(total_broodyr_age1_smolt='NA', total_broodyr_age2_smolt='NA')
    c.write_csv(local(c.SUMMARY), fake_rows)
    c.write_csv(local(c.DETAIL), [], ['age', *base, *counts, 'broodyr','num_recruits'])
    c.write_csv(local(c.PS), [], ['region','species_name','cuid','year'])
    local(c.DOC).write_bytes(b'invented documentation')
    pins = {p: hashlib.sha256(local(p).read_bytes()).hexdigest() for p in c.PINS}
    monkeypatch.setattr(c, 'PINS', pins)
    local(c.PSE / 'record.json').write_text(json.dumps(dict(datasetid=1, sha256=pins[c.PS], updatedon='2026-Oct-14',
        organization='Example', name='Example survey', doi='test', downloaded='test')), encoding='utf-8')
    first, second = tmp_path / 'first', tmp_path / 'second'
    for out in (first, second):
        c.build(out, intake, c.year_range('2015-2019'))
    assert {p.name: p.read_bytes() for p in first.iterdir()} == {p.name: p.read_bytes() for p in second.iterdir()}
    assert {int(r['brood_year']) for _, r in c.records(first/'observations.csv')} == set(range(2015, 2020))
    (first / 'manifest.json').unlink()
    before = {p.name: p.read_bytes() for p in first.iterdir()}
    with pytest.raises(ValueError, match='empty output'):
        c.build(first, intake)
    assert before == {p.name: p.read_bytes() for p in first.iterdir()}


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
    @unittest.skipUnless(os.environ.get('PSC_RECIPE_INTAKE'), 'explicit private input view required')
    def test_pinned_extract(self):
        intake = Path(os.environ['PSC_RECIPE_INTAKE'])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'first'
            c.build(out,intake)
            snapshot = {p.name:p.read_bytes() for p in out.iterdir()}
            other = Path(tmp) / 'second'
            c.build(other,intake)
            self.assertEqual(snapshot, {p.name:p.read_bytes() for p in other.iterdir()})
            def read(name):
                with (out / (name+'.csv')).open() as f:
                    return list(csv.DictReader(f))
            obs = read('observations')
            self.assertEqual(len({(r['brood_year'], r['source_column']) for r in obs}), len(obs))
            src = dict(c.records(intake/c.SUMMARY.relative_to(c.INTAKE)))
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
