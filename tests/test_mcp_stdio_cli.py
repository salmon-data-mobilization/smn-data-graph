"""Bounded subprocess acceptance for the SDK-owned MCP stdio lifecycle."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

import pyoxigraph as ox
import pytest
from mcp_types.version import LATEST_HANDSHAKE_VERSION

from salmongraph.serve import mcp_server


ROOT = Path(__file__).resolve().parents[1]
PROG = "python -m salmongraph.serve.mcp_server"


@pytest.fixture
def subprocess_env(tmp_path):
    # This guard is loaded by the genuine -m child, not a replacement server.
    # A swallowed network/listener attempt also leaves a failing stderr canary.
    guard = tmp_path / "offline-imports"
    guard.mkdir()
    (guard / "sitecustomize.py").write_text('''import os, socket
def forbidden(*args, **kwargs):
    os.write(2, b"UNEXPECTED_NETWORK_ATTEMPT\\n")
    raise AssertionError("stdio CLI must remain offline and must not listen")
for name in ("getaddrinfo", "gethostbyname", "create_connection"):
    setattr(socket, name, forbidden)
for name in ("bind", "listen", "connect", "connect_ex", "sendto", "sendmsg"):
    if hasattr(socket.socket, name):
        setattr(socket.socket, name, forbidden)
''', encoding="utf-8")
    return {**os.environ, "PYTHONPATH": str(guard) + os.pathsep + str(ROOT),
            "SALMONGRAPH_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}


@pytest.fixture
def source_store(tmp_path):
    path = tmp_path / "invented-store"
    store = ox.Store(str(path))
    dataset = ox.NamedNode("urn:fictional:stdio-dataset")
    graph = ox.NamedNode("urn:fictional:metadata")
    store.extend([
        ox.Quad(dataset, ox.NamedNode("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
                ox.NamedNode("http://www.w3.org/ns/dcat#Dataset"), graph),
        ox.Quad(dataset, ox.NamedNode("http://purl.org/dc/terms/title"),
                ox.Literal("Invented stdio fixture"), graph),
    ])
    store.flush()
    del store
    return path


def snapshot(path):
    return {p.relative_to(path).as_posix(): (p.stat().st_mode, p.stat().st_size,
            p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in path.rglob("*") if p.is_file()}


def cli(arguments, *, env, cwd):
    return subprocess.run([sys.executable, "-B", "-m", "salmongraph.serve.mcp_server", *arguments],
                          input=b"", capture_output=True, env=env, cwd=cwd, timeout=15)


class Wire:
    """Minimal JSON-line test driver; the installed SDK owns server framing."""

    def __init__(self, process):
        self.process, self.pending, self.messages = process, b"", []

    def send(self, message):
        self.process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        self.process.stdin.flush()

    def receive(self):
        deadline = time.monotonic() + 10
        with selectors.DefaultSelector() as ready:
            ready.register(self.process.stdout, selectors.EVENT_READ)
            while b"\n" not in self.pending:
                remaining = deadline - time.monotonic()
                assert remaining > 0 and ready.select(remaining), "MCP response timed out"
                data = os.read(self.process.stdout.fileno(), 65536)
                assert data, "MCP process closed stdout before its response"
                self.pending += data
                assert len(self.pending) < 2_000_000, "unexpected oversized fixture response"
        line, self.pending = self.pending.split(b"\n", 1)
        message = json.loads(line)
        assert message["jsonrpc"] == "2.0"
        self.messages.append(message)
        return message

    def request(self, number, method, params):
        self.send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        while True:
            message = self.receive()
            if message.get("id") == number:
                assert "error" not in message, message
                return message["result"]
            assert "id" not in message, "unexpected server request or response"


def test_real_stdio_initialize_discover_read_only_tool_and_graceful_eof(source_store, subprocess_env, tmp_path):
    before = snapshot(source_store)
    parquet = tmp_path / "unused-parquet"
    process = subprocess.Popen([sys.executable, "-B", "-m", "salmongraph.serve.mcp_server",
                                str(source_store), str(parquet)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                               env=subprocess_env, cwd=tmp_path)
    try:
        wire = Wire(process)
        initialized = wire.request(1, "initialize", {
            "protocolVersion": LATEST_HANDSHAKE_VERSION, "capabilities": {},
            "clientInfo": {"name": "fictional-stdio-check", "version": "1"}})
        assert initialized["protocolVersion"] == LATEST_HANDSHAKE_VERSION
        assert initialized["serverInfo"]["name"] == "salmon-corpus"
        wire.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = wire.request(2, "tools/list", {})["tools"]
        assert {tool["name"] for tool in tools} == {"describe", "datasets", "review_queue", "sparql"}
        assert all(tool["annotations"]["readOnlyHint"] is True for tool in tools)
        result = wire.request(3, "tools/call", {"name": "datasets", "arguments": {}})
        assert not result.get("isError", False)
        content = result["structuredContent"]
        assert content["view"] == "reviewed" and content["returned"] == content["total"] == 1
        assert content["datasets"][0]["iri"] == "urn:fictional:stdio-dataset"
        assert content["truncated"] is False
        # Closing stdin is the standard graceful stdio shutdown; no signal or
        # forced termination occurs on the successful path.
        process.stdin.close()
        process.stdin = None
        remainder, stderr = process.communicate(timeout=10)
        assert process.returncode == 0
        assert b"UNEXPECTED_NETWORK_ATTEMPT" not in stderr and b"Traceback" not in stderr
        for line in (wire.pending + remainder).splitlines():
            assert json.loads(line)["jsonrpc"] == "2.0"
        assert len([m for m in wire.messages if "id" in m]) == 3
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
    assert snapshot(source_store) == before
    assert not parquet.exists()


def test_eof_without_requests_is_quiet_success(source_store, subprocess_env, tmp_path):
    result = cli([str(source_store), str(tmp_path / "unused")], env=subprocess_env, cwd=tmp_path)
    assert result.returncode == 0 and result.stdout == b""
    assert b"UNEXPECTED_NETWORK_ATTEMPT" not in result.stderr and b"Traceback" not in result.stderr


@pytest.mark.parametrize("arguments", [[], ["store-only"], ["--transport", "sse"],
                                         ["store", "parquet", "extra"], ["--port", "7878"]])
def test_usage_failures_never_write_protocol_stdout(arguments, subprocess_env, tmp_path):
    result = cli(arguments, env=subprocess_env, cwd=tmp_path)
    assert result.returncode == 2 and result.stdout == b""
    assert result.stderr.startswith(("usage: " + PROG).encode())
    assert b"error:" in result.stderr and b"Traceback" not in result.stderr


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_is_stderr_only_without_startup(flag, subprocess_env, tmp_path):
    result = cli([flag], env=subprocess_env, cwd=tmp_path)
    assert result.returncode == 0 and result.stdout == b""
    assert b"STORE_DIR PARQUET_DIR" in result.stderr and b"stdio only" in result.stderr
    assert list(tmp_path.glob("store*")) == []


@pytest.mark.parametrize("kind", ["missing", "file"])
def test_constructor_path_failures_are_stderr_only_and_do_not_create_stores(kind, subprocess_env, tmp_path):
    path = tmp_path / "bad-store"
    if kind == "file":
        path.write_bytes(b"invented canary")
    result = cli([str(path), str(tmp_path / "unused")], env=subprocess_env, cwd=tmp_path)
    assert result.returncode == 1 and result.stdout == b""
    assert result.stderr == (PROG + ": ValueError: MCP: store_dir must be an existing store directory\n").encode()
    assert path.read_bytes() == b"invented canary" if kind == "file" else not path.exists()


def test_main_delegates_only_explicit_stdio_and_redirects_pre_transport_diagnostics(monkeypatch, capsys):
    calls = []

    class Server:
        def run(self, **kwargs):
            calls.append(kwargs)

    def construct(store, parquet):
        assert store == Path("fictional-store") and parquet == Path("unused-path")
        print("fictional construction diagnostic")
        return Server()

    monkeypatch.setattr(mcp_server, "build_server", construct)
    assert mcp_server.main(["fictional-store", "unused-path"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "fictional construction diagnostic\n"
    assert calls == [{"transport": "stdio"}]


@pytest.mark.parametrize("failure,code", [(OSError("fictional runtime failure"), 1), (KeyboardInterrupt(), 130)])
def test_runtime_failure_and_interrupt_have_explicit_exit_status(monkeypatch, capsys, failure, code):
    class Server:
        def run(self, *, transport):
            assert transport == "stdio"
            raise failure

    monkeypatch.setattr(mcp_server, "build_server", lambda *args: Server())
    assert mcp_server.main(["fictional-store", "unused-path"]) == code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (PROG + ": OSError: fictional runtime failure\n" if code == 1 else "")
