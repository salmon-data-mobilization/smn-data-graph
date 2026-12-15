"""The legacy corpus pipeline checks IRIs against pinned gcdfo and smn files, offline."""

import hashlib
import re
import subprocess

import pytest

from pipelines import corpuslib as C

COMMIT_URL = re.compile(r'https://raw\.githubusercontent\.com/[\w.-]+/[\w.-]+/[0-9a-f]{40}/[\w./-]+\.ttl')
TERM = 'https://w3id.org/smn/InventedTerm'
BODY = f'<{TERM}> a <http://www.w3.org/2002/07/owl#Class> .\n'.encode()
URL = 'https://raw.githubusercontent.com/example/invented/' + '0' * 40 + '/invented.ttl'


@pytest.fixture
def offline(monkeypatch, tmp_path):
    """No download and an empty home folder, so a file loads only if it is already in place."""
    def no_network(*args, **kwargs):
        raise AssertionError(f'unexpected subprocess: {args}')
    monkeypatch.setattr(subprocess, 'run', no_network)
    monkeypatch.setenv('HOME', str(tmp_path / 'empty-home'))
    return tmp_path


def test_each_vocabulary_is_a_commit_url_and_a_hash_kept_under_data_raw_vocab():
    assert set(C.VOCAB_FILES) == {'gcdfo', 'smn'}
    for url, path, pin in C.VOCAB_FILES.values():
        assert COMMIT_URL.fullmatch(url), url
        assert path.parent == C.ROOT / 'data/raw/_vocab'
        assert re.fullmatch('[0-9a-f]{64}', pin)


def test_a_downloaded_or_kept_file_loads_only_when_its_hash_matches_the_pin(offline, monkeypatch):
    path = offline / '_vocab/smn.ttl'
    pin = hashlib.sha256(BODY).hexdigest()
    monkeypatch.setattr(C, 'VOCAB_FILES', {'smn': (URL, path, pin)})
    fetched = []

    def curl(cmd, **kwargs):
        fetched.append(cmd[-1])
        path.write_bytes(BODY)
    monkeypatch.setattr(subprocess, 'run', curl)

    vocab = C.VocabIndex()
    assert fetched == [URL]
    assert vocab.exists(TERM)
    assert vocab.sources == {'smn': {'url': URL, 'path': str(path), 'sha256': pin}}

    C.VocabIndex()
    assert fetched == [URL]

    path.write_bytes(BODY + b'\n')
    found = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(SystemExit, match=f'smn .*{found}.*{pin}'):
        C.VocabIndex()


def test_the_pinned_files_load_from_the_project_when_present(offline):
    if not all(path.exists() for _, path, _ in C.VOCAB_FILES.values()):
        pytest.skip('the pinned files are not in data/raw/_vocab')
    vocab = C.VocabIndex()
    assert vocab.sources == {key: {'url': url, 'path': f'data/raw/_vocab/{path.name}', 'sha256': pin}
                             for key, (url, path, pin) in C.VOCAB_FILES.items()}
