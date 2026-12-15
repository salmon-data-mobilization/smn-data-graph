"""Read-only, exact current-build table bindings for later hybrid consumers.

SDP CSV resources and the existing normalized observation projection are distinct
representations. This module creates neither full-table Parquet nor RDF links,
and grants no scientific, numerical-plan, review or publication authority.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import stat

import pyoxigraph as ox

from . import combine, config, iri

__all__ = ["inspect_table_bindings"]

_SCHEMA = "salmongraph-table-bindings/1"
_RDF_TYPE = ox.NamedNode("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")
_CSVW = "http://www.w3.org/ns/csvw#"
_DCT = "http://purl.org/dc/terms/"


def inspect_table_bindings(build_dir: Path, *, expected_manifest_sha256: str) -> dict:
    """Verify a pinned current build and return deterministic table evidence.

    ``expected_manifest_sha256`` is the caller's independent pin for the exact
    manifest bytes, not a value learned from the input directory. A supplied pin
    does not authenticate its author. ``salmongraph-build/1`` and ``/2`` with
    single-file CSV resources are supported; legacy admission is unchanged.

    Authoritative current-build admission runs in a private in-memory store.
    Captured SDP metadata must agree with the descriptor, recorded table IRIs
    and exact file inventory. Paths returned are build-relative labels. The
    normalized ``observations.parquet`` remains dataset-scoped and must not be
    interpreted as a full source table. The source and global configuration are
    never modified. Failures raise ValueError, without a partial report.

    This reads/hashes the whole build, including existing admission work, and
    temporarily materializes its graph/projection. It is not a fast metadata
    lookup or a hostile-concurrent-writer guarantee. Callers keep inputs stable;
    detected file/directory/manifest changes refuse the result. No SDK, SQL,
    remote schema, model, review application or provider operation is invoked.
    """
    if not isinstance(expected_manifest_sha256, str) or not re.fullmatch(
        r"[0-9a-f]{64}", expected_manifest_sha256
    ):
        raise ValueError("table bindings: manifest pin must be 64 lowercase hexadecimal characters")

    root = combine._build_root(build_dir)
    before, directories, captured, identities = combine._snapshot(root, capture=True)
    manifest_bytes = captured.get("manifest.json", b"")
    if hashlib.sha256(manifest_bytes).hexdigest() != expected_manifest_sha256:
        raise ValueError("table bindings: manifest pin mismatch")
    manifest = combine._json(manifest_bytes, "pinned manifest")
    # Keep admission policy in its existing owner. In particular, do not use
    # legacy dispatch or install graph contents into a caller's store.
    store = ox.Store()
    admitted = combine.load_dataset_build(store, root)
    if admitted != manifest:
        raise ValueError("table bindings: manifest changed during admission")
    cfg = config.Config(**manifest["configuration"])
    metadata_graph = ox.NamedNode(iri.named_graph(manifest["slug"], manifest["version"], "metadata", cfg=cfg))
    records = {item["path"]: item for item in manifest["files"]}

    descriptor_bytes = _read_bound_file(root, "sdp/datapackage.json", before, identities)
    tables_bytes = _read_bound_file(root, "sdp/metadata/tables.csv", before, identities)
    dataset_bytes = _read_bound_file(root, "sdp/metadata/dataset.csv", before, identities)
    descriptor = combine._json(descriptor_bytes, "SDP descriptor")
    datasets = _csv_rows(dataset_bytes, {"dataset_id"}, "dataset metadata")
    if len(datasets) != 1 or not datasets[0]["dataset_id"]:
        raise ValueError("table bindings: dataset metadata must identify exactly one dataset")
    package_id = datasets[0]["dataset_id"]
    if not isinstance(descriptor, dict) or descriptor.get("id") != package_id:
        raise ValueError("table bindings: SDP descriptor and dataset metadata identities disagree")

    table_rows = _csv_rows(tables_bytes, {"dataset_id", "table_id", "file_name"}, "tables metadata")
    tables = {}
    for row in table_rows:
        table_id = row["table_id"]
        if not table_id or table_id in tables or row["dataset_id"] != package_id:
            raise ValueError("table bindings: duplicate, missing or conflicting table identity")
        relative = _relative_path(row["file_name"])
        if PurePosixPath(relative).suffix.lower() != ".csv":
            raise ValueError("table bindings: only SDP resource CSV representation is supported")
        if not relative.startswith("data/"):
            raise ValueError("table bindings: table resource must be inside SDP data/")
        tables[table_id] = relative
    if not tables or len(set(tables.values())) != len(tables):
        raise ValueError("table bindings: table resources must be nonempty and unambiguous")
    resources = _resource_index(descriptor, records)
    if resources != tables:
        raise ValueError("table bindings: descriptor resources and tables metadata disagree")

    expected_nodes = {
        table_id: ox.NamedNode(iri.table(manifest["slug"], manifest["version"], table_id, cfg=cfg))
        for table_id in tables
    }
    dataset_node = ox.NamedNode(manifest["dataset_iri"])
    parts = _objects(store, dataset_node, _DCT + "hasPart", metadata_graph)
    typed_tables = {
        q.subject for q in store.quads_for_pattern(None, _RDF_TYPE, ox.NamedNode(_CSVW + "Table"), metadata_graph)
    }
    if parts != set(expected_nodes.values()) or typed_tables != set(expected_nodes.values()):
        raise ValueError("table bindings: RDF table membership or canonical table identities disagree")

    bindings = []
    for table_id, node in expected_nodes.items():
        if (_objects(store, node, _DCT + "identifier", metadata_graph) != {ox.Literal(table_id)}
                or _objects(store, node, _CSVW + "url", metadata_graph) != {ox.Literal(tables[table_id])}):
            raise ValueError("table bindings: RDF table identifier or resource path disagrees")
        record = records["sdp/" + tables[table_id]]
        bindings.append({"table_id": table_id, "table_iri": node.value,
                         "version": manifest["version"], "version_scope": "dataset-release",
                         "representation": "sdp-resource-csv", **record})

    after, after_dirs, _, after_ids = combine._snapshot(root, capture=False)
    if before != after or directories != after_dirs or identities != after_ids:
        raise ValueError("table bindings: source inventory changed during inspection")
    return {
        "schema": _SCHEMA,
        "build": {"schema": manifest["schema"], "manifest_sha256": expected_manifest_sha256,
                  "dataset_iri": manifest["dataset_iri"], "slug": manifest["slug"], "version": manifest["version"],
                  "configuration": dict(manifest["configuration"]),
                  "datapackage_sha256": records["sdp/datapackage.json"]["sha256"],
                  "tables_metadata_sha256": records["sdp/metadata/tables.csv"]["sha256"]},
        "tables": sorted(bindings, key=lambda item: item["table_iri"]),
        "observation_projection": {"representation": "normalized-observation-projection",
                                   **records["observations.parquet"], "rows": manifest["observations"]},
        "observation_representation": dict(manifest.get("observation_representation", {
            "mode": "parquet-and-rdf", "rdf_observations": manifest["observations"]})),
        "full_observation_tables": [],
        "limitations": ["No full-observation-table Parquet materialization is established.",
                        "Semantic and numerical compatibility is not assessed.",
                        "No numerical plan, review acceptance or publication is authorized."],
    }


def _objects(store, subject, predicate, graph):
    return {q.object for q in store.quads_for_pattern(subject, ox.NamedNode(predicate), None, graph)}


def _relative_path(value):
    if (not isinstance(value, str) or not value or value.startswith("/") or "\\" in value
            or ":" in value or "\0" in value or any(part in ("", ".", "..") for part in value.split("/"))):
        raise ValueError("table bindings: unsafe or unsupported resource path")
    return value


def _resource_index(descriptor, records):
    sdp = descriptor.get("sdp")
    metadata = sdp.get("metadata") if isinstance(sdp, dict) else None
    if (not isinstance(metadata, dict) or metadata.get("dataset") != "metadata/dataset.csv"
            or metadata.get("tables") != "metadata/tables.csv"):
        raise ValueError("table bindings: unsupported SDP metadata pointers")
    metadata_paths = {_relative_path(path) for path in metadata.values() if path is not None}
    if len(metadata_paths) != sum(path is not None for path in metadata.values()):
        raise ValueError("table bindings: duplicate SDP metadata paths")
    resources = descriptor.get("resources")
    if not isinstance(resources, list) or not resources:
        raise ValueError("table bindings: descriptor resources must be a nonempty list")
    names, paths, data = set(), set(), {}
    for resource in resources:
        if not isinstance(resource, dict):
            raise ValueError("table bindings: malformed descriptor resource")
        name, path = resource.get("name"), _relative_path(resource.get("path"))
        if not isinstance(name, str) or not name or name in names or path in paths:
            raise ValueError("table bindings: duplicate or missing descriptor resource identity")
        names.add(name); paths.add(path)
        if "sdp/" + path not in records:
            raise ValueError("table bindings: resource is absent from the verified inventory")
        if path not in metadata_paths:
            if resource.get("profile") != "tabular-data-resource":
                raise ValueError("table bindings: unsupported resource representation")
            data[name] = path
    if not metadata_paths <= paths:
        raise ValueError("table bindings: metadata resource missing from descriptor")
    return data


def _csv_rows(payload, required, kind):
    try:
        text = payload.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError("NUL in CSV")
        rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except (UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"table bindings: malformed {kind} CSV") from exc
    if not rows or not rows[0] or any(not name for name in rows[0]) or len(set(rows[0])) != len(rows[0]):
        raise ValueError(f"table bindings: missing or duplicate {kind} headers")
    if not required <= set(rows[0]) or any(len(row) != len(rows[0]) for row in rows[1:]):
        raise ValueError(f"table bindings: incomplete {kind} fields")
    return [dict(zip(rows[0], row)) for row in rows[1:]]


def _read_bound_file(root, relative, records, identities):
    """Capture one small metadata file through anchored no-follow descriptors.

    Exact inventory and identities come from combine's authoritative snapshot;
    this helper only captures metadata that that snapshot does not retain.
    """
    relative = _relative_path(relative)
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = None
    try:
        fd = os.open(root.anchor, flags | os.O_DIRECTORY)
        for part in root.parts[1:]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd); fd = child
        if combine._identity(os.fstat(fd)) != identities["/"]:
            raise ValueError("table bindings: build directory changed during metadata capture")
        prefix = ""
        parts = relative.split("/")
        for part in parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd); fd = child
            prefix += part + "/"
            if combine._identity(os.fstat(fd)) != identities[prefix]:
                raise ValueError("table bindings: metadata directory changed")
        child = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(child, "rb") as stream:
            first = os.fstat(stream.fileno())
            if not stat.S_ISREG(first.st_mode) or combine._identity(first) != identities[relative]:
                raise ValueError("table bindings: metadata file changed or is not regular")
            payload = stream.read()
            if combine._identity(os.fstat(stream.fileno())) != combine._identity(first):
                raise ValueError("table bindings: metadata file changed during capture")
        expected = records[relative]
        if len(payload) != expected["bytes"] or hashlib.sha256(payload).hexdigest() != expected["sha256"]:
            raise ValueError("table bindings: metadata bytes differ from verified inventory")
        return payload
    except (OSError, KeyError) as exc:
        raise ValueError("table bindings: cannot safely capture verified metadata") from exc
    finally:
        if fd is not None:
            os.close(fd)
