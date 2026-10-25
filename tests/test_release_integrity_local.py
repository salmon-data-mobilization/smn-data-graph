"""Synthetic, offline byte-integrity checks; no release approval or source data."""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import socket

import pytest

from salmongraph import iri, release
from salmongraph.io import det


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("release integrity checks must remain offline")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    yield
    assert attempts == []


def make_release(root: Path, files=None, *, content=None):
    files = files if files is not None else {"data/source.csv": b"id,value\n001,NA\n"}
    root.mkdir()
    records = []
    for name, data in sorted(files.items()):
        path = root / name
        det.write_bytes(path, data, gzip=False)
        record = det.file_record(path, root=root)
        if content and name in content:
            record["content_sha256"] = det.sha256_bytes(content[name])
        records.append(record)
    manifest = {"corpus_version": "fixture-v1", "build_date": "2026-10-24",
                "base": "https://example.invalid/fixture/", "profile_base": "https://example.invalid/fixture/profile/",
                "public": False, "files": records, "datasets": [], "excluded": [], "vocab_pins": {},
                "tool_versions": {}, "review_status_counts": {}, "graphs": {}}
    det.write_json(root / "manifest.json", manifest)
    return manifest


def save(root, manifest):
    det.write_json(root / "manifest.json", manifest)


def test_dist_dir_uses_existing_reversible_segment_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "DIST_DIR", tmp_path / "dist")
    for value in ("2026.10.24", "source v1/2", "..", "%2E", "café"):
        assert release.dist_dir(value) == tmp_path / "dist" / ("corpus-" + iri.segment(value))
        assert release.dist_dir(value).parent == tmp_path / "dist"
    assert not (tmp_path / "dist").exists()


@pytest.mark.parametrize("value", [None, "", True, float("nan")])
def test_dist_dir_keeps_segment_missing_value_refusal(value):
    with pytest.raises(iri.MintError):
        release.dist_dir(value)


def test_valid_release_and_empty_regular_file_are_verified_without_mutation(tmp_path):
    root = tmp_path / "release"
    make_release(root, {"data/source.csv": b"id,value\n001,NA\n", "empty.txt": b""})
    before = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert release.verify_release(root) == []
    assert release.verify_release(root) == []
    assert {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_same_size_tampering_is_detected_by_hash(tmp_path):
    root = tmp_path / "release"
    make_release(root)
    path = root / "data/source.csv"
    path.write_bytes(path.read_bytes().replace(b"001", b"002"))
    assert release.verify_release(root) == ["'data/source.csv': sha256 mismatch"]


def test_size_and_missing_files_are_reported_deterministically(tmp_path):
    root = tmp_path / "release"
    manifest = make_release(root, {"a.txt": b"A", "b.txt": b"B"})
    (root / "a.txt").write_bytes(b"changed")
    (root / "b.txt").unlink()
    expected = release.verify_release(root)
    assert any("byte size mismatch" in problem for problem in expected)
    assert any("sha256 mismatch" in problem for problem in expected)
    assert any("missing" in problem for problem in expected)
    manifest["files"].reverse()
    save(root, manifest)
    assert release.verify_release(root) == expected == sorted(expected)


@pytest.mark.parametrize("raw", [b"{", b"\xff", b"[]", b"{}", b'{"files":null}', b'{"files":{}}', b'{"files":[]}',
                                b'{"files":[false]}', b'{"files":[],"files":[{}]}', b'{"files":[NaN]}',
                                b'{"files":' + b'[' * 2000 + b']' * 2000 + b'}'])
def test_missing_or_malformed_manifest_never_means_success(tmp_path, raw):
    root = tmp_path / "release"
    make_release(root)
    (root / "manifest.json").write_bytes(raw)
    assert release.verify_release(root)


def test_missing_manifest_and_non_directory_root_are_refused(tmp_path):
    root = tmp_path / "release"
    make_release(root)
    (root / "manifest.json").unlink()
    assert release.verify_release(root)
    assert release.verify_release(tmp_path / "absent")
    assert release.verify_release(root / "data/source.csv")
    assert release.verify_release(None)


@pytest.mark.parametrize("field,value", [("bytes", -1), ("bytes", True), ("bytes", 1.0), ("bytes", "1"),
                                        ("bytes", None), ("sha256", "a" * 63), ("sha256", "A" * 64),
                                        ("sha256", "g" * 64), ("sha256", None), ("content_sha256", "invalid")])
def test_malformed_size_or_hash_is_refused(tmp_path, field, value):
    root = tmp_path / "release"
    manifest = make_release(root)
    manifest["files"][0][field] = value
    save(root, manifest)
    assert release.verify_release(root)


def test_required_record_fields_and_duplicate_paths_are_refused(tmp_path):
    root = tmp_path / "release"
    original = make_release(root)
    for key in ("path", "bytes", "sha256"):
        manifest = json.loads(json.dumps(original))
        del manifest["files"][0][key]
        save(root, manifest)
        assert release.verify_release(root)
    original["files"].append(dict(original["files"][0]))
    save(root, original)
    assert any("duplicate" in problem for problem in release.verify_release(root))


@pytest.mark.parametrize("name", ["../outside", "/outside", "data/../outside", "data//source.csv", "./data/source.csv",
                                 "data\\source.csv", "C:/outside", "data/", "", ".", "manifest.json", "file\x00name"])
def test_escaping_noncanonical_and_self_referencing_paths_are_refused(tmp_path, name):
    root = tmp_path / "release"
    manifest = make_release(root)
    manifest["files"][0]["path"] = name
    save(root, manifest)
    assert any("path" in problem for problem in release.verify_release(root))


def test_unlisted_files_are_not_certified_by_a_partial_inventory(tmp_path):
    root = tmp_path / "release"
    make_release(root)
    (root / "unexpected.txt").write_text("unlisted synthetic content")
    assert "'unexpected.txt': file is not listed in manifest" in release.verify_release(root)


@pytest.mark.parametrize("kind", ["file", "parent", "manifest", "root", "unlisted"])
def test_symlinks_are_refused_even_when_target_bytes_match(tmp_path, kind):
    root = tmp_path / "release"
    manifest = make_release(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "source.csv"
    target.write_bytes((root / "data/source.csv").read_bytes())
    outside_manifest = outside / "manifest.json"
    outside_manifest.write_bytes((root / "manifest.json").read_bytes())
    path = root
    if kind == "file":
        (root / "data/source.csv").unlink()
        (root / "data/source.csv").symlink_to(target)
    elif kind == "parent":
        (root / "data/source.csv").unlink()
        (root / "data").rmdir()
        (root / "data").symlink_to(outside, target_is_directory=True)
    elif kind == "manifest":
        (root / "manifest.json").unlink()
        (root / "manifest.json").symlink_to(outside_manifest)
    elif kind == "root":
        path = tmp_path / "linked-root"
        path.symlink_to(root, target_is_directory=True)
    else:
        (root / "unlisted-link").symlink_to(outside, target_is_directory=True)
    assert release.verify_release(path)
    assert target.read_bytes() == b"id,value\n001,NA\n"
    assert json.loads(outside_manifest.read_text()) == manifest


def test_fifo_and_directories_cannot_be_hashed_as_regular_files(tmp_path):
    root = tmp_path / "release"
    manifest = make_release(root)
    (root / "data/source.csv").unlink()
    os.mkfifo(root / "data/source.csv")
    assert any("regular file" in problem for problem in release.verify_release(root))
    (root / "data/source.csv").unlink()
    (root / "data/source.csv").mkdir()
    assert release.verify_release(root)
    assert manifest["files"]


def test_valid_gzip_checks_decompressed_content_including_concatenated_members(tmp_path):
    root = tmp_path / "release"
    compressed = det.gzip_bytes(b"first\n") + det.gzip_bytes(b"second\n")
    make_release(root, {"corpus.trig.gz": compressed}, content={"corpus.trig.gz": b"first\nsecond\n"})
    assert release.verify_release(root) == []


def test_a_valid_empty_gzip_member_is_distinct_from_an_empty_file(tmp_path):
    root = tmp_path / "release"
    make_release(root, {"corpus.trig.gz": det.gzip_bytes(b"")}, content={"corpus.trig.gz": b""})
    assert release.verify_release(root) == []


def test_gzip_content_hash_mismatch_is_separate_from_exact_compressed_bytes(tmp_path):
    root = tmp_path / "release"
    manifest = make_release(root, {"corpus.trig.gz": det.gzip_bytes(b"synthetic content\n")},
                            content={"corpus.trig.gz": b"different content\n"})
    assert release.verify_release(root) == ["'corpus.trig.gz': content_sha256 mismatch"]
    del manifest["files"][0]["content_sha256"]
    save(root, manifest)
    assert release.verify_release(root) == []  # Optional means no fabricated content claim.


@pytest.mark.parametrize("compressed", [b"", b"\x1f", b"\x1f\x8b", b"not gzip", det.gzip_bytes(b"synthetic content\n")[:-5]])
def test_invalid_or_truncated_gzip_is_reported_cleanly(tmp_path, compressed):
    root = tmp_path / "release"
    make_release(root, {"corpus.trig.gz": compressed}, content={"corpus.trig.gz": b"synthetic content\n"})
    assert release.verify_release(root) == ["'corpus.trig.gz': invalid or truncated gzip content"]


def test_content_hash_on_uncompressed_path_is_a_contract_error(tmp_path):
    root = tmp_path / "release"
    manifest = make_release(root)
    manifest["files"][0]["content_sha256"] = manifest["files"][0]["sha256"]
    save(root, manifest)
    assert "'data/source.csv': content_sha256 is only defined for .gz files" in release.verify_release(root)


def test_build_release_requires_a_combined_snapshot():
    with pytest.raises(ValueError, match="combined must be a CombineResult"):
        release.build_release(None, build_dirs=[], build_date="2026-10-24", public=False)
