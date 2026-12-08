"""Fault injection on a disposable copy. A broken import or runtime error is not a kill."""

import os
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
    ('rdf_view', "(r.get('source_version'), sorted(terms.items())) if terms else ()", '()', 'mapping_scope'),
    ('rdf_view', "'rdf:type', terms['property_class']", "'dcterms:type', terms['property_class']", 'mapping_scope'),
    ('rdf_view', "'iop:hasConstraint', terms['constraint_value']", "'dcterms:type', terms['constraint_value']", 'mapping_scope'),
    ('rdf_view', 'terms.setdefault(role, value) != value', 'terms.setdefault(role, value) is None', 'conflicting_sources'),
    ('rdf_view', "rule['kind'] == 'coordinator-inference'", 'True', 'mapping_scope'),
    ('rdf_view', "if role == 'age_basis_value' else item", "if 'age_basis_value' in terms else item", 'mapping_scope'),
    ('rdf_view', "add(assoc, 'prov:hadPlan', plan)", 'pass', 'mapping_scope'),
    ('rdf_view', "add(plan, 'rdf:type', 'prov:Plan')", 'pass', 'mapping_scope'),
    ('rdf_view', "'rdf:value', terms['age_basis_value']", "'rdf:value', 'smn:EuropeanAgeNotation'", 'mapping_scope'),
    ('rdf_view', "'dcterms:source', iri.code('age-basis', basis)", "'rdf:value', iri.code('age-basis', basis)", 'mapping_scope'),
    ('rdf_view', 'if terms else ()', 'if terms else (None,)', 'no_mapping_bytes'),
]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp)
        for folder in ('cohort','competency','tests'):
            shutil.copytree(ROOT/folder, dest/folder, ignore=shutil.ignore_patterns('__pycache__'))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join(map(str, [dest, ROOT/'python/src'])))
        command = [sys.executable, '-m', 'pytest', '-q']
        spec = 'tests/test_mapping_terms.py'
        subprocess.run(command+[spec], cwd=dest, env=env, check=True)
        for module, old, new, test in MUTANTS:
            path = dest/'cohort'/(module+'.py')
            source = path.read_text(encoding='utf-8')
            assert source.count(old) == 1, old
            path.write_text(source.replace(old, new), encoding='utf-8')
            p = subprocess.run(command+[spec+'::test_'+test], cwd=dest, env=env, capture_output=True, encoding='utf-8')
            if p.returncode != 1 or not re.search(r'^E\s+(?:AssertionError|assert |Failed: DID NOT RAISE)', p.stdout, re.M):
                raise SystemExit(f'Not killed by contract: {old}\n{p.stdout}{p.stderr}')
            print(f'KILLED {module}: {old} → test_{test}', flush=True)
            path.write_text(source, encoding='utf-8')


if __name__ == '__main__':
    main()