"""One temporary, offline, synthetic same-package tracer; no scientific approval.

The process accepts no paths, queries, Spec or interpretations from its caller.
Its package-creation engine is reported evidence; the installed graph reader is
verified separately. Only structural lexical facts enter the genuine graph.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import asdict
import hashlib
import importlib.metadata
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import zipfile

from . import __version__, combine, config, iri, release, review
from ._build import _implementation_snapshot, _saved_spec, _sdk_snapshot
from .executor import build_dataset_from_package
from .io import det
from .serve import sparql_server
from .spec import SpecError, load_spec
from .vocab import VocabIndex

RECIPE_ID = "synthetic-ocean-tracer-v1"
SOURCE_CSV = ("station_id,sample_date,temperature_text,catch_text\n"
              "DEMO-001,2020-11-15,7.2,NA\nDEMO-002,2020-11-16,,0\n001,2020-12-01,8.0,3\n")
SOURCE_SHA256 = hashlib.sha256(SOURCE_CSV.encode()).hexdigest()
CREATOR_COMMIT = "943fe1f50d7ac5b88b8be81250dca2e7aeb0f632"
READER_COMMIT = "3f5320abcc9cba653cee4bd78bae4c580d3b8477"
READER_SOURCE_SHA256 = "8dc94028cd749684595dd1e171775840c3649fa6eb168ce3fcdfafe6ba6a1a8b"
FILES = frozenset({".sdp-package", "datapackage.json", "metadata/dataset.csv",
                   "metadata/tables.csv", "metadata/column_dictionary.csv", "data/encounters.csv"})
MAX_INPUT = 2 * 1024 * 1024
MAX_OUTPUT = 16 * 1024 * 1024
_RECIPE = Path(__file__).parent / "recipes" / (RECIPE_ID + ".yaml")


def _request(value):
    if (not isinstance(value, dict) or set(value) != {"schema", "recipeId", "sourceCsv", "package"}
            or value["schema"] != "workbench-local-tracer-request/1" or value["recipeId"] != RECIPE_ID
            or value["sourceCsv"] != SOURCE_CSV):
        raise ValueError("tracer: unsupported request or source recipe")
    package = value["package"]
    if not isinstance(package, dict):
        raise ValueError("tracer: package object required")
    engine = package.get("engine", {})
    engine_fields = {"name", "version", "sourceCommit", "sourceArchiveUrl", "sourceSha256", "schemaSource",
                     "sourceReferenceKind", "sourceHashScope", "pythonFileCount", "originMetadata", "semanticSeeding", "llmAssessment"}
    if (not isinstance(engine, dict) or set(engine) != engine_fields or engine.get("name") != "metasalmonpy"
            or engine.get("version") != "0.6.0" or engine.get("sourceCommit") != CREATOR_COMMIT
            or engine.get("sourceArchiveUrl") != "https://github.com/salmon-data-mobilization/metasalmonpy/archive/" + CREATOR_COMMIT + ".tar.gz"
            or engine.get("sourceSha256") != "e6d5285e222673d5e786fa4c97c2655072bc722305500d020e763e18596a3f8e"
            or engine.get("sourceReferenceKind") != "declared_pinned_build_source"
            or engine.get("sourceHashScope") != "Complete installed metasalmonpy Python file paths and bytes; not dependency or data-resource inventory."
            or type(engine.get("pythonFileCount")) is not int or engine.get("pythonFileCount") != 52
            or engine.get("originMetadata") != "present_verified"
            or engine.get("schemaSource") != "vendored" or engine.get("semanticSeeding") is not False
            or engine.get("llmAssessment") is not False):
        raise ValueError("tracer: unsupported reported package engine")
    if (package.get("schema") != "research-metasalmonpy-package/1" or package.get("status") != "executed"
            or package.get("sourceSha256") != SOURCE_SHA256
            or package.get("datasetId") != "synthetic-ocean-tracer" or package.get("tableId") != "encounters"
            or package.get("originalFileName") != "synthetic-ocean.csv"
            or package.get("summary") != {"rows": 3, "columns": 4, "files": 6, "literalNACells": 1, "blankCells": 1}):
        raise ValueError("tracer: package identifiers or source summary disagree")
    items = package.get("files")
    if not isinstance(items, list) or len(items) != len(FILES):
        raise ValueError("tracer: exact six-file package required")
    payloads = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"path", "content", "bytes", "sha256"}:
            raise ValueError("tracer: invalid package file record")
        name = item["path"]
        if not isinstance(name, str) or name not in FILES or name in payloads or not isinstance(item["content"], str):
            raise ValueError("tracer: unsupported or duplicate package path")
        data = item["content"].encode("utf-8")
        if (type(item["bytes"]) is not int or item["bytes"] != len(data)
                or item["sha256"] != det.sha256_bytes(data)):
            raise ValueError("tracer: package file hash or size differs")
        payloads[name] = data
    if payloads["data/encounters.csv"] != SOURCE_CSV.encode() or payloads[".sdp-package"] != b"sdp-owned\n":
        raise ValueError("tracer: source serialization or package marker differs")
    descriptor = json.loads(payloads["datapackage.json"])
    # No remote/tabular resource can be followed by the reader.
    expected_paths = {"metadata/dataset.csv", "metadata/tables.csv", "metadata/column_dictionary.csv", "data/encounters.csv"}
    if (not isinstance(descriptor, dict) or not isinstance(descriptor.get("resources"), list)
            or len(descriptor["resources"]) != 4
            or {r.get("path") for r in descriptor["resources"] if isinstance(r, dict)} != expected_paths
            or descriptor.get("sdp", {}).get("metadata") != {
                "dataset": "metadata/dataset.csv", "tables": "metadata/tables.csv",
                "columnDictionary": "metadata/column_dictionary.csv", "codes": None}):
        raise ValueError("tracer: package descriptor has unsupported resource references")
    records = [{"path": p, "bytes": len(data), "sha256": det.sha256_bytes(data)} for p, data in sorted(payloads.items())]
    return payloads, records, engine


@contextmanager
def _offline():
    """Selected Python DNS/socket hooks, with swallowed-attempt detection.

    This is not an OS sandbox or a claim about native-library networking.
    """
    originals, attempts = {}, []
    def blocked(*args, **kwargs):
        attempts.append(True)
        raise ValueError("tracer: network access forbidden")
    targets = [(socket, n) for n in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo", "create_connection")]
    targets += [(socket.socket, n) for n in ("connect", "connect_ex", "sendto", "sendmsg") if hasattr(socket.socket, n)]
    try:
        for owner, name in targets:
            originals[owner, name] = getattr(owner, name)
            setattr(owner, name, blocked)
        yield attempts
        if attempts:
            raise ValueError("tracer: component attempted network access")
    finally:
        for (owner, name), original in originals.items():
            setattr(owner, name, original)


def _reader():
    import metasalmonpy as ms
    distribution = importlib.metadata.distribution("metasalmonpy")
    origin = json.loads(distribution.read_text("direct_url.json") or "{}")
    if (ms.__version__ != "0.6.0" or origin.get("vcs_info", {}).get("commit_id") != READER_COMMIT
            or Path(ms.__file__).resolve().parent != Path(distribution.locate_file("metasalmonpy")).resolve()):
        raise ValueError("tracer: installed graph reader provenance differs")
    snapshot = _sdk_snapshot(ms)
    if snapshot["source_sha256"] != READER_SOURCE_SHA256 or len(snapshot["source_files"]) != 104:
        raise ValueError("tracer: installed graph reader runtime bytes differ")
    return {"name": "metasalmonpy", "version": snapshot["version"], "sourceCommit": READER_COMMIT,
            "sourceSha256": snapshot["source_sha256"], "runtimeFileCount": len(snapshot["source_files"]),
            "evidenceKind": "installed PEP610 metadata plus actual runtime inventory"}


def _query_inspection(combined, spec):
    metadata = iri.dataset_graphs(spec.slug, spec.version)["metadata"]
    dataset = iri.dataset(spec.slug, spec.version)
    query = ("PREFIX dct: <http://purl.org/dc/terms/> PREFIX csvw: <http://www.w3.org/ns/csvw#> "
             "SELECT ?table ?tableId ?column ?name ?datatype ?title WHERE { GRAPH <" + metadata + "> { <" + dataset + "> "
             "dct:title ?title; dct:hasPart ?table. ?table a csvw:Table; dct:identifier ?tableId; csvw:tableSchema ?schema. "
             "?schema csvw:column ?column. ?column csvw:name ?name; csvw:datatype ?datatype. }} ORDER BY ?table ?column")
    queries = {"tablesAndColumns": {"sparql": query, "result": sparql_server.query(combined.store_dir, query, view="reviewed")}}
    for key, part, pattern in (("hasObservations", "cube", "?s a <http://purl.org/linked-data/cube#Observation>"),
                                ("hasIdentityLinks", "identity", "?s ?p ?o")):
        text = "ASK { GRAPH <" + iri.dataset_graphs(spec.slug, spec.version)[part] + "> { " + pattern + " } }"
        queries[key] = {"sparql": text, "result": sparql_server.query(combined.store_dir, text, view="reviewed")}
        if queries[key]["result"].get("boolean") is not False:
            raise ValueError("tracer: unexpected observation or identity assertion")
    bindings = queries["tablesAndColumns"]["result"]["results"]["bindings"]
    if len(bindings) != 4 or {b["name"]["value"] for b in bindings} != {"station_id", "sample_date", "temperature_text", "catch_text"}:
        raise ValueError("tracer: structural column inspection differs")
    import pyoxigraph as ox
    store = ox.Store.read_only(str(combined.store_dir))
    try:
        queue = [asdict(item) for item in review.review_queue(store)]
        graphs = {g.value: len(list(store.quads_for_pattern(None, None, None, g))) for g in store.named_graphs()}
    finally:
        del store
    if queue:
        raise ValueError("tracer: unexpected review proposal")
    return {"dataset": {"iri": dataset, "title": bindings[0]["title"]["value"], "version": spec.version},
            "tables": [{"iri": bindings[0]["table"]["value"], "tableId": bindings[0]["tableId"]["value"]}],
            "columns": [{"iri": b["column"]["value"], "name": b["name"]["value"], "tableIri": b["table"]["value"], "datatype": b["datatype"]["value"]} for b in bindings],
            "graphs": dict(sorted(graphs.items())), "reviewQueue": queue, "queries": queries}


def run_request(value, *, vocab=None):
    """Run the fixed recipe. Internal vocab injection supports local fixture tests only."""
    payloads, records, engine = _request(value)
    with _offline() as attempts:
        reader = _reader()
        implementation = _implementation_snapshot(True)
        vocab = vocab if vocab is not None else VocabIndex(offline=True)
        with config.override(vocab.cfg), tempfile.TemporaryDirectory(prefix="salmongraph-tracer-") as temporary:
            root = Path(temporary).resolve()
            root.chmod(0o700)
            raw, package = root / "raw", root / "package"
            raw.mkdir(); package.mkdir()
            (raw / "synthetic-ocean.csv").write_bytes(SOURCE_CSV.encode())
            for path, data in payloads.items():
                det.write_bytes(package / path, data, gzip=False)
            spec = load_spec(_RECIPE)
            decisions, ledger = root / "empty-decisions.csv", root / "empty-ledger.csv"
            built = build_dataset_from_package(spec, package, build_date="2026-10-25", vocab=vocab,
                raw_dir=raw, out_dir=root / "dataset-build", decisions_path=decisions)
            for path, data in payloads.items():
                if (built.out_dir / "sdp" / path).read_bytes() != data:
                    raise ValueError("tracer: package bytes changed in build")
            combined = combine.combine([built.out_dir], corpus_version="synthetic-ocean-tracer-v1", build_date="2026-10-25",
                                       vocab=vocab, out_dir=root / "combined")
            inspection = _query_inspection(combined, spec)
            result = release.build_release(combined, build_dirs=[built.out_dir], build_date="2026-10-25", public=False,
                out_dir=root / "private-release", record_dir=root / "release-record", decisions_path=decisions, ledger_path=ledger)
            problems = release.verify_release(result.dist_dir)
            if problems:
                raise ValueError("tracer: private release integrity failed")
            exported = result.dist_dir / "sdp" / spec.slug / iri.segment(spec.version)
            if any((exported / p).read_bytes() != data for p, data in payloads.items()):
                raise ValueError("tracer: package bytes changed in private release")
            _saved_spec(spec)
            if _reader() != reader or _implementation_snapshot(True) != implementation:
                raise ValueError("tracer: runtime changed during execution")
            if attempts:
                raise ValueError("tracer: component attempted network access")
            receipt = {"sourceSha256": SOURCE_SHA256, "packageFiles": records,
                "packageCreation": {"evidenceKind": "reported package-creation metadata", "engine": engine},
                "graphRuntime": {"version": __version__, "sourceSha256": implementation["source_sha256"], "runtimeFileCount": len(implementation["source_files"])},
                "readerRuntime": reader, "queryView": "reviewed", "reviewState": {"pending": 0, "decisionsApplied": False},
                "integrity": {"verified": True, "problems": []}, "packageBytesPreserved": True, "sourceGridPreserved": True,
                "temporaryRetention": "all per-run files removed before return", "publicationReady": False, "scientificApproval": False,
                "network": {"selectedPythonHookAttempts": len(attempts), "hookCount": 10, "scope": "selected Python DNS/socket hooks; not an OS sandbox"}}
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
                for path in sorted(result.dist_dir.rglob("*")):
                    if path.is_file():
                        zipped.writestr("private-release/" + path.relative_to(result.dist_dir).as_posix(), path.read_bytes())
                zipped.writestr("tracer-receipt.json", det.json_bytes(receipt))
            data = archive.getvalue()
            response = {"schema": "workbench-local-tracer-result/1", "recipeId": RECIPE_ID, "sourceSha256": SOURCE_SHA256,
                "packageFiles": records, "inspection": inspection, "receipt": receipt,
                "bundle": {"fileName": "synthetic-ocean-tracer-private.zip", "bytes": len(data), "sha256": det.sha256_bytes(data), "base64": base64.b64encode(data).decode("ascii")}}
    return response


def main():
    """One bounded JSON request; no diagnostics containing source on either stream."""
    try:
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            raise ValueError("tracer: input exceeds bound")
        def unique(pairs):
            result = {}
            for key, item in pairs:
                if key in result:
                    raise ValueError("tracer: duplicate JSON key")
                result[key] = item
            return result
        value = json.loads(data, object_pairs_hook=unique)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            response = run_request(value)
        encoded = det.json_bytes(response)
        if len(encoded) > MAX_OUTPUT:
            raise ValueError("tracer: output exceeds bound")
    except Exception:
        sys.stdout.write('{"schema":"workbench-local-tracer-error/1","error":{"code":"TRACER_REFUSED","message":"Local synthetic graph processing refused; no partial result retained."}}\n')
        return 1
    sys.stdout.buffer.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
