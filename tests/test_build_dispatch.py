"""Format dispatch preserves each genuine loader's evidence and refusal boundary."""
from __future__ import annotations

import json
import socket

import pyoxigraph as ox
import pytest

from test_combine_loader import built as current_build, caller, manifest, vocab
from test_legacy_manifest import built as legacy_build
from salmongraph import combine, config, legacy_manifest
from salmongraph.graph import N


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("build dispatch must not use the network")
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                 "getnameinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, forbidden)
    yield
    assert attempts == []


def test_current_sdk_build_keeps_manifest_graphs_and_caller(current_build):
    store = caller()
    prior = set(store)
    cfg = config.current()
    expected = manifest(current_build)
    assert combine.load_build(store, current_build) == expected
    once = set(store)
    assert prior < once
    assert combine.load_build(store, current_build) == expected
    assert set(store) == once and config.current() == cfg


def test_pinned_legacy_remains_distinct_and_statement_only(legacy_build):
    root, pins = legacy_build
    store = caller()
    result = combine.load_build(store, root, legacy_expected_files=pins)
    assert result["schema"] == "legacy-nuseds-admission/1"
    assert result["numeric_aggregation_eligible"] is False
    assert result["current_format_certified"] is False
    once = set(store)
    assert combine.load_build(store, root, legacy_expected_files=pins) == result
    assert set(store) == once
    assert not list(store.quads_for_pattern(N(legacy_manifest._BASE + "id/cu/source"),
                    N("skos:exactMatch"), N("https://example.test/proposed"), None))


@pytest.mark.parametrize("payload", [b"{", b'{"schema":"unknown-build/1"}'])
def test_current_manifest_never_falls_back_to_valid_legacy(legacy_build, payload):
    root, pins = legacy_build
    (root / "manifest.json").write_bytes(payload)
    store = caller()
    before = set(store)
    with pytest.raises(ValueError):
        combine.load_build(store, root)
    assert set(store) == before


def test_legacy_pin_override_is_not_silently_ignored_for_current(current_build):
    store = caller()
    before = set(store)
    with pytest.raises(ValueError, match="do not apply"):
        combine.load_build(store, current_build, legacy_expected_files={})
    assert set(store) == before


def test_unknown_and_unpinned_artifacts_preserve_caller(tmp_path, legacy_build):
    store = caller()
    before = set(store)
    unknown = tmp_path / "unknown"
    unknown.mkdir()
    (unknown / "dataset.trig").write_text("unrecognized")
    for root in (unknown, legacy_build[0]):
        with pytest.raises(ValueError):
            combine.load_build(store, root)
        assert set(store) == before


def test_manifest_symlink_is_refused_without_legacy_fallback(legacy_build, tmp_path):
    root, _ = legacy_build
    target = tmp_path / "external.json"
    target.write_text(json.dumps({"schema": "salmongraph-build/1"}))
    (root / "manifest.json").symlink_to(target)
    store = caller()
    before = set(store)
    with pytest.raises(ValueError):
        combine.load_build(store, root)
    assert set(store) == before
