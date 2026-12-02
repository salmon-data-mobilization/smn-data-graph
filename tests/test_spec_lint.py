"""Mechanical checks on dataset intake Specs; judgement about rights stays with review."""
import re
from pathlib import Path

import pytest

# The Spec lint workflow installs PyYAML; other suites skip this module.
yaml = pytest.importorskip('yaml')

SPECS = sorted(Path(__file__).resolve().parents[1].glob('specs/*/*.yaml'))
REQUIRED = {'spec_version', 'slug', 'version', 'title', 'description', 'source', 'parser', 'tables'}
SOURCE = {'publisher', 'landing_page', 'licence', 'redistribution', 'attribution', 'files'}


def test_specs_found():
    assert SPECS


@pytest.mark.parametrize('path', SPECS, ids=lambda p: p.parent.name)
def test_spec(path):
    spec = yaml.safe_load(path.read_text(encoding='utf-8'))
    assert REQUIRED <= spec.keys(), REQUIRED - spec.keys()
    assert spec['slug'] == path.stem == path.parent.name
    source = spec['source']
    assert SOURCE <= source.keys(), SOURCE - source.keys()
    # A missing licence can only mean redistribution is unconfirmed, and the reverse.
    assert source['redistribution'] in {'confirmed', 'unconfirmed'}
    assert (source['licence'] is None) == (source['redistribution'] == 'unconfirmed')
    assert source['attribution'].strip()
    assert source['files']
    names = [f['name'] for f in source['files']]
    assert len(names) == len(set(names)), 'duplicate source file name'
    for f in source['files']:
        assert re.fullmatch(r'[0-9a-f]{64}', f['sha256']), f['name']
        assert f['url'].startswith('https://'), f['name']
