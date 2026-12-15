"""The legacy corpus pipeline checks IRIs against smn and gcdfo as they are on main at each run."""

import hashlib
import subprocess
from pathlib import Path

import pytest

from pipelines import corpuslib as C

OWL_CLASS = '<http://www.w3.org/2002/07/owl#Class>'


@pytest.fixture
def github(monkeypatch, tmp_path):
    """An offline stand-in for `git ls-remote` and `curl`. Each test sets main and the files."""
    state = {'main': '', 'files': {}}

    def run(cmd, **kwargs):
        if cmd[:2] == ['git', 'ls-remote']:
            out = f"{state['main']}\trefs/heads/main\n" if state['main'] else ''
            return subprocess.CompletedProcess(cmd, 0, stdout=out)
        Path(cmd[cmd.index('-o') + 1]).write_bytes(state['files'][cmd[-1]])
    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setenv('HOME', str(tmp_path / 'empty-home'))
    return state


def test_both_files_are_kept_in_the_project_not_the_home_folder():
    assert set(C.VOCAB_FILES) == {'gcdfo', 'smn'}
    for _, _, path in C.VOCAB_FILES.values():
        assert path.parent == C.ROOT / 'data/raw/_vocab'


def test_each_run_loads_the_file_at_the_current_commit_of_main(github, monkeypatch, tmp_path):
    path = tmp_path / '_vocab/smn.ttl'
    monkeypatch.setattr(C, 'VOCAB_FILES', {'smn': ('example/invented', 'invented.ttl', path)})
    terms = []
    for commit in ('a' * 40, 'b' * 40):
        url = f'https://raw.githubusercontent.com/example/invented/{commit}/invented.ttl'
        terms.append(f'https://w3id.org/smn/Term{commit[0]}')
        body = f'<{terms[-1]}> a {OWL_CLASS} .\n'.encode()
        github.update(main=commit, files={url: body})

        vocab = C.VocabIndex()
        assert vocab.exists(terms[-1])
        assert vocab.sources == {'smn': {'url': url, 'path': str(path), 'sha256': hashlib.sha256(body).hexdigest()}}
    assert not vocab.exists(terms[0])


def test_a_run_stops_when_main_cannot_be_found(github, monkeypatch, tmp_path):
    monkeypatch.setattr(C, 'VOCAB_FILES', {'smn': ('example/invented', 'invented.ttl', tmp_path / 'smn.ttl')})
    with pytest.raises(SystemExit, match='example/invented'):
        C.VocabIndex()
