"""Fault injection on a disposable copy. A broken import or runtime error is not a kill."""

import os
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUTANTS = [
    ('mapping_terms', 'not isinstance(t, dict) or', 'isinstance(t, str):\n            continue\n        if', 'measure_terms'),
    ('mapping_terms', 'role not in ROLES or role in result', 'role in result', 'measure_terms'),
    ('mapping_terms', 'or role in result', 'or False', 'measure_terms'),
    ('mapping_terms', 'iri not in subjects()', 'False', 'measure_terms'),
    ('mapping_terms', 'hashlib.sha256(data).hexdigest() != pin', 'False', 'snapshot_digest'),
    ('recipe', "not terms or 'id' in m", 'True', 'measure_terms'),
    ('release_mappings', 'if m is not selected[0]:', 'if False:', 'named_slots'),
    ('release_mappings', 'statements.get(k) == text', 'True', 'assumption_file'),
    ('mapping_terms', "kind not in ('', 'coordinator-inference')", 'False', 'assumption_file'),
    ('mapping_terms', "(kind and not r.get('ruled_by', '').strip())", 'False', 'assumption_file'),
    ('rdf_view', 'tuple((role, terms[role]) for role in roles if role in terms)', '()', 'mapping_scope'),
    ('rdf_view', "'rdf:type', terms['property_class']", "'dcterms:type', terms['property_class']", 'mapping_scope'),
    ('rdf_view', "'iop:hasConstraint', terms['constraint_value']", "'dcterms:type', terms['constraint_value']", 'mapping_scope'),
    ('mapping_terms', 'terms.setdefault(role, value) != value', 'terms.setdefault(role, value) is None', 'conflicting_rulings'),
    ('mapping_terms', "rule['kind'] == 'coordinator-inference'", 'True', 'mapping_scope'),
    ('rdf_view', "if role == 'age_basis_value' else item", "if 'age_basis_value' in terms else item", 'mapping_scope'),
    ('rdf_view', "add(assoc, 'prov:hadPlan', plan)", 'pass', 'mapping_scope'),
    ('rdf_view', "add(plan, 'rdf:type', 'prov:Plan')", 'pass', 'mapping_scope'),
    ('rdf_view', "'rdf:value', terms['age_basis_value']", "'rdf:value', 'smn:EuropeanAgeNotation'", 'mapping_scope'),
    ('rdf_view', "'dcterms:source', iri.code('age-basis', basis)", "'rdf:value', iri.code('age-basis', basis)", 'mapping_scope'),
    ('rdf_view', 'for role in roles if role in terms)', 'for role in roles if role in terms) or (None,)', 'no_mapping_bytes'),
    ('mapping_terms', 'if terms and not kind:', 'if False:', 'assumption_file'),
    ('mapping_terms', 'elif approved:', 'elif False:', 'conflicting_sources'),
    ('mapping_terms', 'role in declared or ', '', 'conflicting_sources'),
    ('rdf_view', 'for role in roles if role in terms', 'for role in sorted(terms)', 'mapping_scope'),
    ('rdf_view', "*term_scope(terms, 'property_class'))", "*term_scope(terms, 'property_class', 'constraint_value'))", 'mapping_scope'),
    ('release_mappings', 'if tokens & evidence.keys():', 'if False:', 'derive_mappings:refuse_derivation[overlap'),
    ('release_mappings', 'tokens & existing.keys() == before', 'True', 'derive_mappings:refuse_derivation[scope'),
    ('release_mappings', "old['terms'] in ([], proof['terms']) and dict(old, terms=proof['terms']) == proof", 'True', 'derive_mappings:refuse_derivation[proof'),
    ('release_mappings', "old['terms'] in ([], proof['terms']) and ", '', 'derive_mappings:refuse_derivation[prior-terms'),
    ('release_mappings', "rc.require(not slots, 'mapped recipe slot missing from admitted observations')", 'pass', 'derive_mappings:refuse_derivation[missing'),
    ('release_mappings', 'all(rc.sha(p) == h for p, h in pins)', 'True', 'derive_mappings:refuse_derivation[pin'),
    ('release_mappings', "rc.tree(prior) == dict(manifest['outputs'], **{'manifest.json': manifest_pin})", 'True', 'derive_mappings:refuse_derivation[tree'),
    ('release_mappings', "all(rules[k]['table'] == 'observations' for k in rules.keys() - old['assumptions'].keys())", 'True', 'derive_mappings:refuse_derivation[other-table'),
    ('release_mappings', 'recipe_evidence.component(row, slots)  # compare every native D1 field', 'slots[key][1]', 'derive_mappings:refuse_derivation[native'),
    ('release_mappings', "';'.join(sorted(tokens)) or 'none'", "'none'", 'derive_mappings:checked_derivation'),
    ('mapping_terms', "r['table'] != 'observations' or ", '', 'assumption_file'),
    ('rdf_view', "if targets.keys() != terms.keys():\n        raise ValueError('mapped role missing native field')", 'pass', 'missing_target'),
    ('mapping_terms', "elif rule['kind'] != '':\n            raise ValueError('unknown assumption kind')", '', 'conflicting_sources'),
    ('release', "if ruled:\n        manifest['assumption_evidence'] = ruled", 'pass', 'release_rc3:repeated_release_preserves_prior_and_pairs_every_new_row'),
    ('release_index', "if 'assumption_evidence' in old:\n            manifest['assumption_evidence'] = old['assumption_evidence']", 'pass', 'release_index:build_selects_full_age_paths_and_records_requested_domain'),
    ('release_rc3', "if 'assumption_evidence' in old:\n        manifest['assumption_evidence'] = old['assumption_evidence']", 'pass', 'release_rc3:repeated_release_preserves_prior_and_pairs_every_new_row'),
    ('release_mappings', "m.get('id') == measure and m.get('terms')", "m.get('terms')", 'derive_mappings:refuse_derivation[measure'),
    ('release_mappings', 'layout in (release_rc3.PROFILE, release_index.PROFILE)', 'True', 'derive_mappings:refuse_derivation[layout'),
    ('release_mappings', "profile not in (old['profile'], layout, 'cohort-rc3', 'cohort-rc4')", 'True', 'derive_mappings:refuse_derivation[profile'),
    ('release_mappings', "k != 'none' and ", '', 'derive_mappings:refuse_derivation[assumption'),
    ('release_mappings', 'not out.exists() and ', '', 'derive_mappings:refuse_derivation[output'),
]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)
        for folder in ('cohort','competency','tests'):
            shutil.copytree(ROOT/folder, dest/folder, ignore=shutil.ignore_patterns('__pycache__'))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join(map(str, [dest, ROOT/'python/src'])),
                   GIT_DIR=subprocess.check_output(['git', 'rev-parse', '--absolute-git-dir'], cwd=ROOT, encoding='utf-8').strip())
        command = [sys.executable, '-m', 'pytest', '-q']
        specs = ['tests/test_'+s+'.py' for s in ('mapping_terms','derive_mappings','release_rc3','release_index')]
        subprocess.run(command+specs+['--basetemp', str(dest/'control')], cwd=dest, env=env, check=True)
        for module, old, new, test in MUTANTS:
            path = dest/'cohort'/(module+'.py')
            source = path.read_text(encoding='utf-8')
            assert source.count(old) == 1, old
            path.write_text(source.replace(old, new), encoding='utf-8')
            spec, name = test.split(':') if ':' in test else ('mapping_terms', test)
            cmd = command+[f'tests/test_{spec}.py']
            if '[' in name:
                name, case = name.split('[')
                cmd += ['-k', f'test_{name} and {case}']
            else:
                cmd[-1] += '::test_'+name
            p = subprocess.run(cmd, cwd=dest, env=env, capture_output=True, encoding='utf-8')
            if p.returncode != 1 or not re.search(r'^E\s+(?:AssertionError|assert |Failed: DID NOT RAISE)', p.stdout, re.M):
                raise SystemExit(f'Not killed by contract: {old}\n{p.stdout}{p.stderr}')
            print(f'KILLED {module}: {old} → test_{test}', flush=True)
            path.write_text(source, encoding='utf-8')
        # Rewriting an unchanged canonical row has no release-level effect.
        path = dest/'cohort/release_mappings.py'
        source = path.read_text(encoding='utf-8')
        guard = "if tokens != before or proof != row['recipe_evidence']:"
        assert source.count(guard) == 1
        path.write_text(source.replace(guard, 'if True:'), encoding='utf-8')
        subprocess.run(command+[specs[1]+'::test_checked_derivation', '--basetemp', str(dest/'unconditional')], cwd=dest, env=env, check=True)
        def digests(basename):
            folder = dest/basename/'test_checked_derivation0/derived'
            assert (folder/'manifest.json').is_file()
            return {p.relative_to(folder):hashlib.sha256(p.read_bytes()).digest() for p in folder.rglob('*') if p.is_file()}
        assert digests('control') == digests('unconditional')
        print('EQUIVALENT unconditional UPDATE: all derived files match the control')


if __name__ == '__main__':
    main()