"""Derive a mapping-only release from a scored predecessor and pinned decisions."""

import json
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import duckdb

from cohort import recipe, recipe_evidence, release as rc, release_index, release_rc3
from cohort.mapping_terms import assumption_evidence, row_mapping
from cohort.release_package import write_package


def measure_slots(path, root, measure):
    declaration = recipe.load(path)
    recipe.validate(declaration)
    selected = [m for m in declaration['measure'] if m.get('id') == measure and m.get('terms')]
    rc.require(len(selected) == 1, 'unknown or unmapped measure id')
    for m in declaration['measure']:
        if m is not selected[0]:
            m.pop('terms', None)
    rows, proofs, *_ = recipe.extract(declaration, root)
    slots = {}
    for row, proof in zip(rows, proofs, strict=True):
        if proof['terms']:
            key = recipe_evidence.slot(row)
            rc.require(key not in slots, 'duplicate mapped slot')
            slots[key] = row, dict(proof, stock=key[0], year=key[1], column=key[2], age=key[3])
    rc.require(slots, 'empty mapped measure')
    return slots


def paired_terms(row, slots):
    key = row['population'], row['brood_year'], row['source_column'], row['age'] or ''
    if key not in slots:
        return row['recipe_evidence']
    proof = recipe_evidence.component(row, slots)  # compare every native D1 field
    del slots[key]
    old = json.loads(row['recipe_evidence'])
    rc.require(old['terms'] in ([], proof['terms']) and dict(old, terms=proof['terms']) == proof,
               'predecessor recipe evidence differs')
    return json.dumps(proof, sort_keys=True, separators=(',', ':'))


def decisions(path, old):
    rules = rc.by_key(rc.records(path), 'id')
    statements = {k: r['statement'] for k, r in rules.items()}
    evidence = assumption_evidence(rules.values())
    rc.require(all(k and k == k.strip() and k != 'none' and ';' not in k and r['statement'].strip() and
                   r['table'] in rc.TABLES for k, r in rules.items()), 'bad assumption')
    for k, text in old['assumptions'].items():
        rc.require(statements.get(k) == text and evidence.get(k) == old.get('assumption_evidence', {}).get(k),
                   'predecessor assumption changed')
    rc.require(all(rules[k]['table'] == 'observations' for k in rules.keys() - old['assumptions'].keys()),
               'new assumption outside observations')
    return list(rules.values()), statements, evidence


def apply(prior, out, rules, existing, evidence, slots):
    with duckdb.connect(config={'threads': 1}) as db, duckdb.connect(config={'threads': 1}) as io:
        io.read_parquet(str(prior/'observations.parquet')).create('observations')
        for table in rc.TABLES:
            db.read_parquet(str(prior/f'{table}.parquet')).create(table)
        db.execute('SET enable_external_access = false')
        for table in rc.TABLES:
            matches = defaultdict(set)
            rc.apply_scopes(db, table, rules, matches, 'id')
            for row in rc.records(prior/f'{table}.parquet'):
                rid = row['row_id']
                tokens = matches[rid]
                before = set(row['assumptions'].split(';')) - {'none'}
                rc.require(tokens & existing.keys() == before, 'predecessor assumption scope differs')
                if table == 'observations':
                    proof = paired_terms(row, slots)
                    if tokens & evidence.keys():
                        row_mapping(json.loads(proof)['terms'] if proof else [], sorted(tokens), evidence)
                    if tokens != before or proof != row['recipe_evidence']:
                        io.execute('UPDATE observations SET recipe_evidence=?, assumptions=? WHERE row_id=?',
                                   [proof, ';'.join(sorted(tokens)) or 'none', rid])
        rc.require(not slots, 'mapped recipe slot missing from admitted observations')
        io.sql('FROM observations ORDER BY row_id').write_parquet(str(out/'observations.parquet'))


def build(prior, root, out, assumptions, recipe_path, measure, profile, manifest_pin, assumption_pin, recipe_pin):
    rc.require(not out.exists() and not out.resolve().is_relative_to(prior.resolve()), 'choose a fresh output outside predecessor')
    pins = [(prior/'manifest.json', manifest_pin), (assumptions, assumption_pin), (recipe_path, recipe_pin)]
    def verify():
        rc.require(all(rc.sha(p) == h for p, h in pins), 'mapping input pin mismatch')
        manifest = rc.read_json(prior/'manifest.json')
        rc.require(rc.tree(prior) == dict(manifest['outputs'], **{'manifest.json': manifest_pin}), 'predecessor output pin mismatch')
        return manifest

    old = verify()
    layout = old.get('mapping_layout', old['profile'])
    rc.require(layout in (release_rc3.PROFILE, release_index.PROFILE), 'expected scored release layout')
    rc.require(re.fullmatch('[a-z][a-z0-9-]*', profile) and profile not in (old['profile'], layout, 'cohort-rc3', 'cohort-rc4'), 'expected distinct profile')
    rules, statements, evidence = decisions(assumptions, old)
    slots = measure_slots(recipe_path, root, measure)
    with tempfile.TemporaryDirectory(prefix=out.name+'-stage-', dir=out.parent) as tmp:
        stage = Path(tmp)/'release'
        stage.mkdir()
        for name in ('exposures.parquet', 'native_only.parquet', 'join.json', 'inventory.json'):
            shutil.copyfile(prior/name, stage/name)
        apply(prior, stage, rules, old['assumptions'], evidence, slots)
        tables = release_index.tables_at(stage)
        write_package(stage/'sdp', tables, old['rights'], statements, dataset=profile)
        manifest = dict(old, profile=profile, mapping_layout=layout, prior_manifest_sha256=manifest_pin,
                        inputs={'assumptions.csv': assumption_pin, 'recipe.toml': recipe_pin}, measure_id=measure,
                        assumptions=statements, assumption_evidence=evidence, outputs=rc.tree(stage),
                        code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).parent, encoding='utf-8').strip())
        manifest['counts'] = release_index.counts(stage, manifest)
        release_rc3.write_json(stage/'manifest.json', manifest)
        rc.check(stage)
        verify()
        stage.rename(out)