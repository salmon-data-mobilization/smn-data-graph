"""The combine step: one corpus store, shared graphs, cross-source checks.

The only step that reads several datasets (architecture.md section 5). It
loads every verified dataset build into one pyoxigraph store, keeps each
dataset's named graphs, adds the vocabularies and the shared corpus graphs,
and runs the cross-source checks the specs declare.

Inputs
    ``build/<slug>/<version>/`` folders (each verified by
    :func:`load_dataset_build` before its ``dataset.trig`` is loaded); a
    corpus version (e.g. ``2026.10.27``); an explicit ``build_date``; a
    ``VocabIndex``; the published identity sources (``identity.py``);
    published crosswalk rows and agent crosswalk proposals; optionally the
    previous corpus build, whose unchanged check results are reused.

Outputs, under ``build/corpus/<corpus-version>/`` (``corpus`` is a reserved
slug, so this never collides with a dataset build)::

    store/                on-disk pyoxigraph store: every dataset graph, the vocab
                          graphs (VocabIndex.load_into) and the shared graphs; a
                          runtime database whose bytes are not reproducible
    shared.trig           the shared graphs only, sorted TriG
    crosswalk.sssom.tsv   the live crosswalk links as SSSOM/TSV (metasalmonpy writes
                          the TSV); proposals awaiting review are not mappings yet
    checks.json           cross-source check results, canonical JSON
    summary.json          quads per graph, datasets, nodes per authority, links by
                          predicate, discrepancies by explanation, term-gap status

Shared graphs written here (``iri.corpus_graph(name, corpus_version)``):
``identity`` (nodes from published identity sources), ``membership``,
``crosswalk`` (published rows, asserted and reified; agent proposals as
statement-only reifiers justified by ``semapv:AgentBasedMatching``),
``quality`` (DQV annotations: ``dqv:QualityAnnotation`` with
``oa:motivatedBy dqv:qualityAssessment``, ``oa:hasTarget`` the two
observations, ``dqv:inDimension`` a concept of the
``corp:discrepancy-explanations`` profile scheme and ``oa:bodyValue`` text,
plus a ``dqv:QualityMeasurement`` holding the relative difference),
``vocab-pins`` (``VocabIndex.provenance`` and
``provenance.profile_vocabulary``). ``review`` is written by ``review.py``;
``catalog`` by ``catalog.py``.

Cross-source checks (review E10) compare each source with **one reference
per stock**: a spec's check names its reference dataset (``other``), each
source unit is joined to exactly one reference unit through the identity
node itself or a direct crosswalk link (never by name, never along a chain),
and sources that share a reference are never compared with each other, so
the work grows with the number of datasets rather than its square. Each
check result carries a fingerprint of everything it read; with ``previous``
only checks whose fingerprint changed, which are the ones that involve a new
or changed dataset or link, are recomputed. Every assertion is keyed by its
content (review E6): crosswalk reifiers by ``(mapping set, subject,
predicate, object)`` (:func:`assertion_key`), quality annotations by the
observations, link and check they describe. Aggregates de-duplicate on
observation and node identity, never on values (review E1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from collections import Counter
from collections.abc import Mapping, Sequence
import csv
import datetime as _dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
from itertools import chain
from typing import TYPE_CHECKING

import pyoxigraph as ox

from . import config, iri, provenance, review
from .config import ROOT
from .executor import AgentRun
from .graph import L, N

if TYPE_CHECKING:  # pragma: no cover
    import pyoxigraph as ox

    from .identity import CrosswalkRow, DfoSmuCuDu
    from .vocab import VocabIndex

__all__ = ["CORPUS_BUILD_DIR", "CORPUS_FILES", "CHECK_ALGORITHM", "EXPLANATIONS",
           "CombineResult", "CrosswalkProposal", "corpus_build_dir", "load_dataset_build", "load_build",
           "assertion_key", "combine", "run_cross_source_checks"]

#: ``build/corpus/`` at the repository root.
CORPUS_BUILD_DIR = ROOT / "build" / "corpus"
#: What a corpus build directory holds (``store`` is a directory).
CORPUS_FILES = ("store", "shared.trig", "crosswalk.sssom.tsv", "checks.json", "summary.json")
#: Version of the comparison rules; part of every check fingerprint, so a rule
#: change recomputes every check instead of reusing a stale result.
CHECK_ALGORITHM = "salmongraph-cross-source/1"
#: Discrepancy explanations combine assigns, as ``corp:discrepancy-explanations`` concepts.
#: The contract's age-class, age-sum and run-size-vintage classes need
#: source-specific rules that no spec declares yet; they are not minted.
EXPLANATIONS = {
    "measure-differs": (
        "Agrees with a different reference measure",
        "The source value differs from the checked reference measure beyond the check's tolerance, "
        "but agrees within tolerance with a different measure of the same reference unit and year "
        "that another declared check of the same source measure compares. A numeric coincidence to "
        "review; it does not establish what the source measure counts."),
    "aggregate-membership": (
        "Compared through an aggregate link",
        "The source and reference units are joined by a broadMatch or narrowMatch link, so one "
        "covers part of the other and their values are not expected to agree."),
    "unexplained": (
        "Unexplained",
        "No rule combine applies explains the difference."),
}


@dataclass
class CombineResult:
    """What :func:`combine` wrote."""

    corpus_version: str
    out_dir: Path
    store_dir: Path
    graphs: dict[str, str] = field(default_factory=dict)        # shared graph name -> IRI
    datasets: list[str] = field(default_factory=list)           # dataset release IRIs loaded
    quads: int = 0
    crosswalk_links: dict[str, int] = field(default_factory=dict)   # live links: predicate CURIE -> count
    discrepancies: dict[str, int] = field(default_factory=dict)     # explanation -> count
    pending_links: dict[str, int] = field(default_factory=dict)     # awaiting review: predicate CURIE -> count
    files: dict[str, Path] = field(default_factory=dict)           # CORPUS_FILES name -> path
    checks: dict[str, int] = field(default_factory=dict)           # status/evaluation -> count


@dataclass(frozen=True)
class CrosswalkProposal:
    """One crosswalk link an agent proposes (review S4, S5).

    Written by :func:`combine` through ``identity.add_crosswalk`` as a
    critical, statement-only reifier awaiting review, justified by
    ``semapv:AgentBasedMatching``: never a live triple until a person accepts
    it. ``skos:exactMatch`` is refused (only a published source may state it);
    propose ``closeMatch``, ``broadMatch``, ``narrowMatch`` or
    ``relatedMatch`` and give the numbers as ``evidence``. ``run`` is the
    agent run that made the proposal (model and date).
    """

    subject: str
    predicate: str
    object: str
    mapping_set: str
    run: AgentRun
    confidence: str
    evidence: tuple[str, ...]
    confidence_score: float | None = None


def corpus_build_dir(corpus_version: str) -> Path:
    """``build/corpus/<segment(corpus_version)>/``."""
    iri.corpus_graph("catalog", corpus_version)
    return CORPUS_BUILD_DIR / iri.segment(corpus_version)


def load_dataset_build(store: "ox.Store", build_dir: Path) -> dict:
    """Verify ``build_dir/manifest.json`` and load ``dataset.trig`` into ``store``.

    ``salmongraph-build/1`` retains its RDF/Parquet identity contract;
    ``salmongraph-build/2`` records explicit optional observation RDF. Exact
    inventories, bytes, graph identity/counts and bounded report/Parquet/queue
    consistency are checked before one transactional ``Store.extend``. Blank
    nodes are scoped deterministically to the dataset release, so repeated
    loads are idempotent and unrelated releases cannot share blank identities.
    Reified statements remain reified. No review, science, licence or public
    release approval is inferred, and the caller's configuration is untouched.
    Combined pending/live containment supports the recorded profile namespace;
    foreign current-format review-status namespaces are refused explicitly.
    """
    if not isinstance(store, ox.Store):
        raise ValueError("combine: caller must supply a pyoxigraph Store")
    root = _build_root(build_dir)
    before, directories, captured, identities = _snapshot(root, capture=True)
    manifest = _json(captured.get("manifest.json", b""), "manifest")
    cfg, graphs = _manifest(manifest)
    _inventory(manifest, before, directories)
    staged = ox.Store()
    try:
        parsed = ox.parse(input=captured["dataset.trig"], format=ox.RdfFormat.TRIG,
                          rename_blank_nodes=False)
        staged.extend(_scoped_quad(q, manifest["dataset_iri"]) for q in parsed)
    except (ValueError, SyntaxError, OSError) as exc:
        raise ValueError("combine: dataset.trig could not be parsed as a complete TriG dataset") from exc
    _dataset(staged, manifest, cfg, graphs)
    _sidecars(captured, staged, manifest, cfg)
    _caller_graphs(store, staged, graphs)
    _pending_union(store, staged, cfg)
    # All interpretation used the captured, hash-verified bytes. Detect an
    # input replacement/edit (including manifest or directory changes) before
    # the caller transaction. No parsing/import/execution follows this check.
    after, after_dirs, _, after_ids = _snapshot(root, capture=False)
    if before != after or directories != after_dirs or identities != after_ids:
        raise ValueError("combine: dataset build changed during verification")
    store.extend(staged)
    return manifest


def load_build(store: "ox.Store", build_dir: Path, *,
               legacy_expected_files: "Mapping[str, str] | None" = None) -> dict:
    """Admit a current build or the explicitly pinned legacy NuSEDS export.

    A present ``manifest.json`` always selects the strict current loader;
    malformed, unsupported or mutated current artifacts never fall back to
    legacy admission. Without it only the legacy adapter's known 38 export
    paths and external reviewed hash pins are recognized. A legacy report
    retains its distinct schema and numeric-ineligibility flags.

    This dispatch does not broaden :func:`combine`, remint original IRIs,
    convert review profiles, materialize candidates or certify semantics.
    Each selected loader checks the combined caller/input union before its
    single transaction. Unsupported mixed review profiles still fail closed.
    """
    if not isinstance(store, ox.Store):
        raise ValueError("combine: caller must supply a pyoxigraph Store")
    root = _build_root(build_dir)
    try:
        (root / "manifest.json").lstat()
    except FileNotFoundError:
        from .legacy_manifest import load_legacy_nuseds_build
        return load_legacy_nuseds_build(store, root, expected_files=legacy_expected_files)
    if legacy_expected_files is not None:
        raise ValueError("combine: legacy hash overrides do not apply to a current-format build")
    return load_dataset_build(store, root)


_FORMAT = "salmongraph-build/1"
_FORMAT_2 = "salmongraph-build/2"
_FORMATS = frozenset({_FORMAT, _FORMAT_2})
_SELF_EXCLUSION = "excluded: manifest.json cannot hash itself"
_ROOT_FILES = frozenset({"dataset.trig", "observations.parquet", "report.json", "report.md", "review-queue.csv"})
_CAPTURE = _ROOT_FILES | {"manifest.json"}
_MANIFEST_FIELDS = frozenset({"schema", "slug", "version", "build_date", "dataset_iri", "configuration",
    "manifest_hash", "spec", "sources", "parser", "vocabularies", "tools", "sdp_schema", "review_decisions",
    "quad_counts", "observations", "review_counts", "validation", "publication_ready", "publication_gaps", "files"})


def _build_root(value):
    root = Path(value).absolute()
    if ".." in root.parts or any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError("combine: build path must not traverse parents or symlinks")
    if not root.is_dir():
        raise ValueError("combine: dataset build must be an existing directory")
    return root


def _identity(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def _snapshot(root, *, capture):
    """Read through directory descriptors, never follow a symlink or FIFO.

    Descriptors anchor each traversal even if a path is swapped concurrently;
    fstat before/after detects edits. The final snapshot checks replacements as
    well as byte changes. Source trees are not locked or modified.
    """
    records, directories, payloads, identities = {}, set(), {}, {}
    flags = os.O_RDONLY | os.O_NOFOLLOW

    def walk(fd, prefix=""):
        for name in sorted(os.listdir(fd)):
            relative = prefix + name
            entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(entry.st_mode):
                child = os.open(name, flags | os.O_DIRECTORY, dir_fd=fd)
                try:
                    if _identity(os.fstat(child)) != _identity(entry):
                        raise ValueError("combine: dataset directory changed during verification")
                    directories.add(relative)
                    identities[relative + "/"] = _identity(entry)
                    walk(child, relative + "/")
                finally:
                    os.close(child)
            elif stat.S_ISREG(entry.st_mode):
                child = os.open(name, flags | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(child, "rb") as stream:
                    first = os.fstat(stream.fileno())
                    if not stat.S_ISREG(first.st_mode) or _identity(first) != _identity(entry):
                        raise ValueError("combine: dataset file changed during verification")
                    digest, chunks = hashlib.sha256(), []
                    keep = capture and relative in _CAPTURE
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
                        if keep:
                            chunks.append(chunk)
                    if _identity(os.fstat(stream.fileno())) != _identity(first):
                        raise ValueError("combine: dataset file changed during verification")
                records[relative] = {"path": relative, "bytes": first.st_size, "sha256": digest.hexdigest()}
                identities[relative] = _identity(first)
                if keep:
                    payloads[relative] = b"".join(chunks)
            else:
                raise ValueError("combine: symlink or special entry in dataset build")

    def open_root():
        # O_NOFOLLOW on the final component alone would still follow a
        # concurrently replaced ancestor. Anchor the entire absolute chain.
        fd = os.open(root.anchor, flags | os.O_DIRECTORY)
        try:
            for part in root.parts[1:]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
            return fd
        except BaseException:
            os.close(fd)
            raise

    try:
        fd = open_root()
        try:
            identities["/"] = _identity(os.fstat(fd))
            walk(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise ValueError("combine: cannot safely read dataset build") from exc
    return records, directories, payloads, identities


def _json(payload, kind):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result
    def constant(value):
        raise ValueError("non-finite JSON constant")
    try:
        return json.loads(payload.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError(f"combine: invalid {kind} JSON") from exc


def _manifest(manifest):
    if not isinstance(manifest, dict) or manifest.get("schema") not in _FORMATS:
        raise ValueError("combine: unrecognized dataset build manifest; no legacy adapter is assumed")
    fields = _MANIFEST_FIELDS | {"observation_representation"} if manifest["schema"] == _FORMAT_2 else _MANIFEST_FIELDS
    if set(manifest) != fields:
        raise ValueError("combine: unrecognized dataset build manifest; no legacy adapter is assumed")
    if manifest["manifest_hash"] != _SELF_EXCLUSION:
        raise ValueError("combine: manifest self-exclusion is not declared honestly")
    if not all(isinstance(manifest[k], str) and manifest[k] for k in ("slug", "version", "build_date", "dataset_iri")):
        raise ValueError("combine: invalid manifest dataset identity")
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", manifest["build_date"]):
            raise ValueError("invalid date")
        _dt.date.fromisoformat(manifest["build_date"])
        if not isinstance(manifest["configuration"], dict) or set(manifest["configuration"]) != {"base", "profile_base", "sdpv"}:
            raise ValueError("invalid configuration")
        if not all(isinstance(v, str) and v for v in manifest["configuration"].values()):
            raise ValueError("invalid configuration values")
        cfg = config.Config(**manifest["configuration"])
        expected = iri.dataset(manifest["slug"], manifest["version"], cfg=cfg)
        graphs = iri.dataset_graphs(manifest["slug"], manifest["version"], cfg=cfg)
    except ValueError as exc:
        raise ValueError("combine: invalid manifest namespace/dataset configuration") from exc
    if manifest["dataset_iri"] != expected:
        raise ValueError("combine: manifest dataset IRI disagrees with recorded configuration")
    counts = manifest["quad_counts"]
    if (not isinstance(counts, dict) or not counts or not set(counts) <= set(graphs.values())
            or not all(type(n) is int and n > 0 for n in counts.values())):
        raise ValueError("combine: invalid named-graph count inventory")
    if type(manifest["observations"]) is not int or manifest["observations"] < 0:
        raise ValueError("combine: invalid observation count")
    if manifest["schema"] == _FORMAT_2:
        representation = manifest["observation_representation"]
        if (not isinstance(representation, dict) or set(representation) != {"mode", "rdf_observations"}
                or representation["mode"] not in ("parquet-only", "parquet-and-rdf")
                or type(representation["rdf_observations"]) is not int
                or representation["rdf_observations"] != (manifest["observations"]
                    if representation["mode"] == "parquet-and-rdf" else 0)):
            raise ValueError("combine: invalid observation representation/count agreement")
    if manifest["publication_ready"] is not False:
        raise ValueError("combine: current private build format cannot certify publication readiness")
    for key in ("spec", "parser", "vocabularies", "tools", "sdp_schema", "review_decisions", "review_counts", "validation"):
        if not isinstance(manifest[key], dict):
            raise ValueError(f"combine: malformed manifest {key}")
    if any(k not in provenance.REVIEW_STATUSES or type(v) is not int or v <= 0 for k, v in manifest["review_counts"].items()):
        raise ValueError("combine: invalid review count inventory")
    if not isinstance(manifest["sources"], list) or not isinstance(manifest["publication_gaps"], list):
        raise ValueError("combine: malformed manifest source/gap inventory")
    return cfg, graphs


def _inventory(manifest, actual, directories):
    declared = manifest["files"]
    if not isinstance(declared, list) or not declared:
        raise ValueError("combine: missing file inventory")
    records = {}
    for item in declared:
        if not isinstance(item, dict) or set(item) != {"path", "bytes", "sha256"}:
            raise ValueError("combine: malformed file inventory")
        name = item["path"]
        if (not isinstance(name, str) or not name or name.startswith("/") or "\\" in name
                or any(part in ("", ".", "..") for part in name.split("/")) or ":" in name or "\0" in name):
            raise ValueError("combine: unsafe inventory path")
        if name == "manifest.json" or name in records:
            raise ValueError("combine: manifest must exclude itself and contain unique paths")
        if name not in _ROOT_FILES and not name.startswith("sdp/"):
            raise ValueError("combine: unrecognized root artifact")
        if type(item["bytes"]) is not int or item["bytes"] < 0 or not isinstance(item["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
            raise ValueError("combine: invalid file size/hash")
        records[name] = item
    required = _ROOT_FILES | {"sdp/.sdp-package", "sdp/datapackage.json", "sdp/metadata/dataset.csv", "sdp/metadata/tables.csv", "sdp/metadata/column_dictionary.csv"}
    if not required <= set(records) or "manifest.json" not in actual:
        raise ValueError("combine: current dataset build artifacts are missing")
    expected_dirs = {parent.as_posix() for name in records for parent in Path(name).parents if parent != Path(".")}
    if {k: v for k, v in actual.items() if k != "manifest.json"} != records or directories != expected_dirs:
        raise ValueError("combine: file bytes/hash/set or directory inventory disagrees with manifest")


def _scoped_quad(q, dataset):
    if not isinstance(q.graph_name, ox.NamedNode):
        raise ValueError("combine: dataset must contain only IRI-named graphs")
    def term(value):
        if isinstance(value, ox.BlankNode):
            digest = hashlib.sha256((dataset + "\x1f" + value.value).encode()).hexdigest()
            return ox.BlankNode("b" + digest[:32])
        if isinstance(value, ox.Triple):
            return ox.Triple(term(value.subject), value.predicate, term(value.object))
        return value
    return ox.Quad(term(q.subject), q.predicate, term(q.object), q.graph_name)


def _dataset(staged, manifest, cfg, graphs):
    counts = Counter(q.graph_name.value for q in staged)
    if dict(counts) != manifest["quad_counts"]:
        raise ValueError("combine: actual RDF named graphs/counts disagree with manifest")
    dataset = ox.NamedNode(manifest["dataset_iri"])
    metadata = ox.NamedNode(graphs["metadata"])
    declared = {q.subject for q in staged if q.predicate == N("rdf:type") and q.object == N("dcat:Dataset")}
    if declared != {dataset} or ox.Quad(dataset, N("rdf:type"), N("dcat:Dataset"), metadata) not in staged:
        raise ValueError("combine: RDF dataset identity disagrees with manifest")
    for predicate, obj in (("pav:version", L(manifest["version"])), ("dcterms:created", L(manifest["build_date"], "xsd:date"))):
        values = {q.object for q in staged if q.subject == dataset and q.predicate == N(predicate)}
        if values != {obj}:
            raise ValueError("combine: RDF dataset version/build date disagrees with manifest")
    terms = provenance.terms(cfg)
    by_target = {}
    for q in staged:
        if q.predicate.value == terms.review_status:
            if not isinstance(q.subject, ox.NamedNode):
                raise ValueError("combine: current-format review targets must be IRIs")
            by_target.setdefault(q.subject, set()).add(q.object)
    tokens = {value: key for key, value in terms.values.items() if key in provenance.REVIEW_STATUSES}
    actual = Counter()
    for values in by_target.values():
        if len(values) != 1 or not all(isinstance(v, ox.NamedNode) and v.value in tokens for v in values):
            raise ValueError("combine: invalid/conflicting recorded review status")
        actual[tokens[next(iter(values)).value]] += 1
    if dict(actual) != manifest["review_counts"]:
        raise ValueError("combine: RDF review counts disagree with manifest")


def _no_observation_rdf(staged, manifest, cfg, observation_ids):
    """Enforce /2 Parquet-only policy, including nested candidate statements.

    Counts alone cannot detect an untyped result or a rehashed row injection.
    Structure/measure-property declarations remain valid graph metadata.
    """
    prefix = cfg.base + "obs/"
    row_types = {N("qb:Observation"), N("sosa:Observation"), N("sosa:Result")}
    row_predicates = {N(p) for p in ("qb:dataSet", "sosa:hasSimpleResult", "sosa:hasResult",
                                    "sosa:observedProperty", "sosa:resultTime", "sosa:phenomenonTime")}
    measures = {q.object for q in staged if q.predicate == N("qb:measure")}

    def term(value):
        if isinstance(value, ox.NamedNode) and (value.value in observation_ids or value.value.startswith(prefix)):
            raise ValueError("combine: Parquet-only build contains observation RDF")
        if isinstance(value, ox.Triple):
            statement(value.subject, value.predicate, value.object)

    def statement(subject, predicate, obj):
        if (predicate in row_predicates or predicate in measures
                or (predicate == N("rdf:type") and obj in row_types)):
            raise ValueError("combine: Parquet-only build contains observation RDF/results")
        for value in (subject, predicate, obj):
            term(value)

    for quad in staged:
        statement(quad.subject, quad.predicate, quad.object)


def _sidecars(captured, staged, manifest, cfg):
    import pyarrow as pa
    import pyarrow.parquet as pq
    report = _json(captured["report.json"], "report")
    pairs = {"slug": "slug", "version": "version", "observations": "observations", "quad_counts": "quad_counts",
             "review_counts": "review_counts", "checks": "validation", "publication_ready": "publication_ready", "publication_gaps": "publication_gaps"}
    if manifest["schema"] == _FORMAT_2:
        pairs["observation_representation"] = "observation_representation"
    if (not isinstance(report, dict) or any(report.get(k) != manifest[v] for k, v in pairs.items())
            or type(report.get("observations")) is not int or type(report.get("quads")) is not int
            or report.get("quads") != len(staged)):
        raise ValueError("combine: report disagrees with manifest/RDF")
    try:
        parquet = pq.ParquetFile(pa.BufferReader(captured["observations.parquet"]))
        required = _parquet_schema(parquet.schema_arrow, pa)
        fixed = parquet.read(columns=list(required))
        if any(fixed[name].null_count for name, field in required.items() if not field.nullable):
            raise ValueError("combine: required observation fields contain null values")
        rows = fixed.select(["obs_iri", "dataset_iri"]).to_pylist()
    except (ValueError, OSError, pa.ArrowException) as exc:
        raise ValueError("combine: invalid observation Parquet") from exc
    if parquet.metadata.num_rows != manifest["observations"] or not {"obs_iri", "dataset_iri"} <= set(parquet.schema_arrow.names):
        raise ValueError("combine: Parquet observation schema/count disagrees with manifest")
    if any(not isinstance(r.get("obs_iri"), str) or not isinstance(r.get("dataset_iri"), str) for r in rows):
        raise ValueError("combine: observation identity columns must contain actual IRI strings")
    observations = {q.subject.value for q in staged if q.predicate == N("rdf:type") and q.object == N("qb:Observation") and isinstance(q.subject, ox.NamedNode)}
    if manifest["schema"] == _FORMAT:
        # Historical /1 always required a matching RDF instance for every
        # normalized Parquet row. Do not reinterpret existing manifests.
        if (len(observations) != manifest["observations"] or len({r.get("obs_iri") for r in rows}) != len(rows)
                or {r.get("obs_iri") for r in rows} != observations
                or any(r.get("dataset_iri") != manifest["dataset_iri"] for r in rows)):
            raise ValueError("combine: RDF/Parquet observation identities disagree")
    else:
        ids = {r["obs_iri"] for r in rows}
        if len(ids) != len(rows) or any(r["dataset_iri"] != manifest["dataset_iri"] for r in rows):
            raise ValueError("combine: Parquet observation identities disagree")
        representation = manifest["observation_representation"]
        if representation["mode"] == "parquet-only":
            _no_observation_rdf(staged, manifest, cfg, ids)
        else:
            sosa = {q.subject for q in staged if q.predicate == N("rdf:type") and q.object == N("sosa:Observation")}
            qb = {q.subject for q in staged if q.predicate == N("rdf:type") and q.object == N("qb:Observation")}
            if (len(observations) != representation["rdf_observations"] or observations != ids
                    or sosa != qb or any(not isinstance(node, ox.NamedNode) for node in qb)):
                raise ValueError("combine: RDF/Parquet observation identities disagree")
    try:
        reader = csv.DictReader(io.StringIO(captured["review-queue.csv"].decode("utf-8")), strict=True)
        if reader.fieldnames != list(review.REVIEW_QUEUE_COLUMNS):
            raise ValueError("invalid review queue header")
        items = list(reader)
    except (ValueError, UnicodeError, csv.Error) as exc:
        raise ValueError("combine: invalid review queue CSV") from exc
    terms = provenance.terms(cfg)
    pending = {q.subject.value for q in staged if q.predicate.value == terms.review_status and q.object == ox.NamedNode(terms.values["awaitingReview"]) and isinstance(q.subject, ox.NamedNode)}
    if (len(items) != len(pending) or {r.get("target") for r in items} != pending
            or len(pending) != manifest["review_counts"].get("awaitingReview", 0)
            or any(set(r) != set(review.REVIEW_QUEUE_COLUMNS) or any(v is None for v in r.values()) for r in items)
            or any(r.get("status") != "awaitingReview" or r.get("suggested_decision") != "" for r in items)):
        raise ValueError("combine: review queue disagrees with recorded pending targets")


def _parquet_schema(schema, pa):
    """The fixed writer contract, with its permitted optional source columns."""
    required = {name: pa.field(name, dtype, nullable=nullable) for name, dtype, nullable in (
        ("obs_iri", pa.string(), False), ("dataset_iri", pa.string(), False),
        ("measure_iri", pa.string(), False), ("value", pa.float64(), False),
        ("unit_iri", pa.string(), False), ("year", pa.int32(), False),
        ("year_basis_iri", pa.string(), False), ("estimate_type_iri", pa.string(), True),
        ("method_iri", pa.string(), True), ("review_status", pa.string(), True))}
    if len(schema.names) != len(set(schema.names)) or not set(required) <= set(schema.names):
        raise ValueError("combine: missing/duplicate current writer Parquet fields")
    for field in schema:
        if field.name in required:
            expected = required[field.name]
        elif field.name in ("standard_error", "cv", "lower", "upper"):
            expected = pa.field(field.name, pa.float64())
        elif field.name.endswith("_iri") and field.name != "_iri":
            expected = pa.field(field.name, pa.string())
        else:
            raise ValueError("combine: unsupported observation Parquet field")
        if field.type != expected.type or field.nullable != expected.nullable:
            raise ValueError("combine: observation Parquet type/nullability differs from current writer")
    return required


def _pending_union(store, staged, cfg):
    """Check exact original RDF terms globally without asserting reified SPOs.

    The bounded loader has no registry of other datasets' configurations.
    Another current-format profile's reviewStatus predicate therefore fails
    closed, rather than silently leaving its pending statements unprotected.
    """
    terms = provenance.terms(cfg)
    values, live = {}, set()
    for q in chain(store, staged):
        predicate = q.predicate.value
        if predicate.endswith(("/reviewStatus", "#reviewStatus")) and predicate != terms.review_status:
            raise ValueError("combine: unsupported mixed review profile namespace")
        values.setdefault((q.subject, predicate), set()).add(q.object)
        live.add((q.subject, q.predicate, q.object))
    known = {ox.NamedNode(terms.values[token]) for token in provenance.REVIEW_STATUSES}
    pending = ox.NamedNode(terms.values["awaitingReview"])
    for (target, predicate), statuses in values.items():
        if predicate != terms.review_status:
            continue
        if not isinstance(target, ox.NamedNode) or len(statuses) != 1 or not statuses <= known:
            raise ValueError("combine: invalid/conflicting combined review target/status")
        if pending not in statuses:
            continue
        modern = values.get((target, config.STATIC_NS["rdf"] + "reifies"), set())
        legacy = [values.get((target, config.STATIC_NS["rdf"] + part), set())
                  for part in ("subject", "predicate", "object")]
        statements = set()
        if modern:
            if len(modern) != 1 or not all(isinstance(t, ox.Triple) for t in modern):
                raise ValueError("combine: malformed pending RDF 1.2 reifier")
            triple = next(iter(modern))
            statements.add((triple.subject, triple.predicate, triple.object))
        if any(legacy):
            if any(len(v) != 1 for v in legacy):
                raise ValueError("combine: incomplete/ambiguous pending RDF 1.1 reifier")
            s, p, o = (next(iter(v)) for v in legacy)
            if not isinstance(s, (ox.NamedNode, ox.BlankNode)) or not isinstance(p, ox.NamedNode):
                raise ValueError("combine: invalid pending RDF 1.1 terms")
            statements.add((s, p, o))
        if len(statements) > 1:
            raise ValueError("combine: conflicting pending statement encodings")
        if statements & live:
            raise ValueError("combine: awaitingReview SPO is live in the combined input union")


def _caller_graphs(store, staged, graphs):
    for graph in graphs.values():
        existing = set(store.quads_for_pattern(None, None, None, ox.NamedNode(graph)))
        incoming = set(staged.quads_for_pattern(None, None, None, ox.NamedNode(graph)))
        if existing and existing != incoming:
            raise ValueError("combine: caller already contains different content for this dataset graph")


# ==========================================================================
# Corpus assembly and cross-source checks
# ==========================================================================

_CHECKS_SCHEMA = "salmongraph-corpus-checks/1"
_SUMMARY_SCHEMA = "salmongraph-corpus-summary/1"
#: The licence sssom-py, SSSOM's reference implementation, writes when none is
#: given (``DEFAULT_LICENSE`` in ``sssom/constants.py``, read 2026-10-24); the
#: SSSOM 1.1 schema itself says only that a set with no licence has none. The
#: corpus crosswalk mixes sources whose terms differ, so a public release
#: states a licence first (ADR-0001 D2).
_SSSOM_UNSPECIFIED_LICENSE = "https://w3id.org/sssom/license/unspecified"
_WRITTEN_GRAPHS = ("identity", "membership", "crosswalk", "quality", "vocab-pins")
_CHECK_KEYS = ("id", "other", "join", "measure", "other_measure", "tolerance", "expect")
_PARQUET_FIXED = frozenset({"obs_iri", "dataset_iri", "measure_iri", "value", "unit_iri", "year",
                            "year_basis_iri", "standard_error", "cv", "lower", "upper",
                            "estimate_type_iri", "method_iri", "review_status"})
_SKOS = config.STATIC_NS["skos"]
_EQUIVALENCE = (_SKOS + "exactMatch", _SKOS + "closeMatch")   # same unit (both symmetric)
_AGGREGATE = (_SKOS + "broadMatch", _SKOS + "narrowMatch")    # one unit covers part of the other
_RDF_REIFIES = ox.NamedNode(config.STATIC_NS["rdf"] + "reifies")
_UNIT_KEYS = ("source", "reference", "check", "status", "reason", "fingerprint", "source_column",
              "reference_column", "unit_iri", "year_basis_iri", "pairs", "unmatched", "ambiguous",
              "not_unique", "conflicting_references")


def assertion_key(subject: object, predicate: object, obj: object, mapping_set: str) -> str:
    """Content key of a mapping assertion (review E6): sha256 hex of its mapping set, subject,
    predicate and object (full IRIs).

    It depends on nothing else: not on row order, counters, runs or the corpus
    version, so the same assertion keeps its key across rebuilds and a review
    decision cannot drift to another pair. Crosswalk reifiers are minted from
    the same content (``iri.xwalk(mapping_set, iri.stable_key(s, p, o))`` for an
    agent proposal; ``identity.add_crosswalk``), so the reifier IRI, on which
    review decisions are keyed, is content-addressed too.
    """
    parts = [iri._name(mapping_set, "mapping set")]
    for value in (subject, predicate, obj):
        term = value if isinstance(value, ox.NamedNode) else N(value)
        parts.append(term.value)
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def combine(build_dirs: Sequence[Path], *, corpus_version: str, build_date: str,
            vocab: "VocabIndex | None" = None, out_dir: Path | None = None,
            identity_sources: Sequence["DfoSmuCuDu"] = (),
            crosswalks: Sequence["CrosswalkRow | CrosswalkProposal"] = (),
            previous: "Path | Mapping | None" = None) -> CombineResult:
    """Build the combined store and the shared graphs; run the declared cross-source checks.

    Every build is verified and loaded by :func:`load_dataset_build`, which
    is the only format recognised: a legacy export needs its explicit adapter
    first. All builds must record the corpus configuration (``vocab.cfg``),
    and a corpus holds one release per dataset slug (review E4). Every smn,
    gcdfo and PSC IRI the builds use must be declared at the corpus pins.

    ``identity_sources`` are parsed published identity sources
    (``identity.read_dfo_smu_cu_du``), ingested into the shared identity,
    membership and crosswalk graphs. ``crosswalks`` are published
    ``identity.CrosswalkRow`` rows (asserted and reified with their source)
    and :class:`CrosswalkProposal` agent proposals (statement-only reifiers,
    critical, awaiting review, ``semapv:AgentBasedMatching``). Every write
    goes through the identity gate, which also sees the pending statements of
    the loaded builds, so nothing awaiting review becomes live in any graph.

    Cross-source checks run through :func:`run_cross_source_checks`;
    ``previous`` (an earlier corpus build directory, or its parsed
    ``checks.json``) lets unchanged checks be reused. Discrepancies beyond
    tolerance through a live join become DQV annotations in the quality graph.

    Nothing is published, uploaded or approved. Outputs replace ``out_dir``
    (default :func:`corpus_build_dir`) all at once, and only when it is absent
    or a recognised corpus build of the same version. Returns what was written.
    """
    from . import identity
    from . import validate as validation
    from .graph import GraphBuilder

    _date_text(build_date, "build_date")
    if isinstance(build_dirs, (str, Path)) or not isinstance(build_dirs, Sequence) or not build_dirs:
        raise ValueError("combine: build_dirs must be a non-empty sequence of dataset build directories")
    if vocab is None:
        from .vocab import VocabIndex
        vocab = VocabIndex(cfg=config.current(), offline=True)
    cfg = vocab.cfg
    with config.override(cfg):
        graphs = {name: iri.corpus_graph(name, corpus_version, cfg=cfg) for name in _WRITTEN_GRAPHS}
        destination = Path(out_dir if out_dir is not None else corpus_build_dir(corpus_version)).absolute()
        roots = [_build_root(path) for path in build_dirs]
        _separate(destination, roots)
        prior = _prior_corpus(destination, corpus_version)
        published, proposals = _crosswalk_inputs(crosswalks, identity)
        sources = _identity_inputs(identity_sources, identity)

        store = ox.Store()
        datasets = _load_builds(store, roots, cfg)
        _declared_at_pins(store, vocab)
        context = _gate_context(store, cfg)
        vocab_graphs = vocab.load_into(store)

        builder = GraphBuilder(vocab, cfg=cfg)
        builder.extend(context)
        from . import __version__
        software = provenance.software_agent(builder, "salmongraph", __version__, graph=graphs["quality"])
        activity = provenance.activity_node(
            builder, iri.activity("combine", corpus_version, cfg=cfg), graph=graphs["quality"],
            label=f"combine corpus {corpus_version}", date=build_date,
            used=sorted(set(datasets) | {s.source_iri for s in sources} | set(vocab_graphs.values())),
            associated_with=[software])
        builder.extend(vocab.provenance(graphs["vocab-pins"]))
        builder.extend(provenance.profile_vocabulary(graphs["vocab-pins"], cfg=cfg))
        for data in sources:
            identity.ingest_dfo_smu_cu_du(builder, data, corpus_version=corpus_version)
            ingest = iri.activity("ingest", "dfo-smu-cu-du", data.source_version, cfg=cfg)
            provenance.activity_node(builder, ingest, graph=graphs["identity"],
                                     label=f"ingest DFO SMU-CU-DU crosswalk {data.source_version}",
                                     date=build_date, used=[data.source_iri], associated_with=[software],
                                     informed_by=[activity])
            builder.type(data.source_iri, "prov:Entity", graphs["identity"])
            builder.add(data.source_iri, "dcterms:identifier", L("sha256:" + data.sha256), graphs["identity"])
        for row in published:
            identity.add_crosswalk(builder, row.subject, row.predicate, row.object, mapping_set=row.mapping_set,
                                   graph=graphs["crosswalk"], justification=row.justification,
                                   evidence=row.evidence, published_source=row.published_source,
                                   source_version=row.source_version)
        _write_proposals(builder, proposals, graphs["crosswalk"], identity, cfg)
        shared_names = {ox.NamedNode(g) for g in graphs.values()}
        store.extend(q for q in builder.quads if q.graph_name in shared_names)

        checks = run_cross_source_checks(
            store, corpus_version=corpus_version, build_date=build_date,
            parquet_dirs=[datasets[d][0] for d in sorted(datasets)],
            manifests={d: datasets[d][1] for d in datasets}, previous=previous)
        builder.extend(_quality_quads(checks, graphs["quality"], software, activity, cfg))
        shared = [q for q in builder.quads if q.graph_name in shared_names]
        builder.assert_vocab()
        _no_vocabulary_subjects(shared)
        validation.assert_valid(shared)
        store.extend(shared)
        # The global backstop over every graph: no awaiting-review SPO is live.
        _pending_union(store, ox.Store(), cfg)
        summary = _summary(store, cfg, corpus_version, build_date, datasets, checks, graphs,
                           vocab, vocab_graphs, sources, identity)
        result = _write_corpus(destination, prior, store, shared, checks, summary, cfg, corpus_version)
        result.graphs = dict(sorted(graphs.items()))
        result.datasets = sorted(datasets)
        result.quads = len(store)
        result.crosswalk_links = dict(summary["crosswalk_links"]["live"])
        result.pending_links = dict(summary["crosswalk_links"]["awaitingReview"])
        result.discrepancies = dict(summary["discrepancies"])
        result.checks = dict(summary["checks"])
        return result


def run_cross_source_checks(store: "ox.Store", *, corpus_version: str, build_date: str,
                            parquet_dirs: Sequence[Path], manifests: "Mapping[str, dict] | None" = None,
                            previous: "Path | Mapping | None" = None) -> dict:
    """Evaluate every spec's ``cross_source_checks`` with DuckDB over the observation Parquet.

    ``parquet_dirs`` are the dataset build directories; each one's
    ``manifest.json`` names its checks (the saved spec's
    ``cross_source_checks``) and the sha256 its ``observations.parquet`` must
    have, and ``store`` must hold exactly the named graphs the manifest
    counts. ``manifests`` (dataset IRI -> manifest, as
    :func:`load_dataset_build` returned them) must then agree with the files.

    A check compares its source measure with ``other_measure`` of its
    reference dataset (``other``), one reference per stock (review E10):

    * the source rows are the observations whose ``sosa:observedProperty``
      is the source's column named ``measure`` (from the dataset's own cube
      graph, so a copy of a graph elsewhere changes nothing); the join node
      is the row's identity dimension of kind ``join``;
    * a source node joins the reference node that is the same identity node,
      or that one direct ``exactMatch``/``closeMatch`` link in the shared
      crosswalk graph names; failing those, one direct ``broadMatch`` or
      ``narrowMatch`` link (an aggregate). Joins never go by name, never
      follow a chain and never use ``relatedMatch``. Two candidates make the
      node ambiguous; it is reported and not compared. A source node joined
      to two different reference datasets by its checks is reported and left
      out of both (one reference per stock);
    * live links (published or reviewed) and links awaiting review both join,
      and each pair records its link's state: numbers through a pending link
      are evidence for its review, not an annotation;
    * unit and year basis must be equal on both sides (nothing is
      converted), and a (node, year) with more than one value on either side
      is reported and skipped rather than multiplied. Rows are taken by
      observation IRI, so duplicate inputs change nothing (review E1).

    The relative difference is ``|source - reference| / |reference|``; a pair
    agrees when it is at most ``tolerance``. Agreement is never turned into a
    crosswalk link, and certainly not into ``skos:exactMatch`` (review S5): it
    shows that two measures agree, not that two units are the same.

    Each run check carries a ``fingerprint`` of its definition, both
    datasets' content hashes and the joins it used. With ``previous`` (an
    earlier corpus build directory, or its parsed ``checks.json``), a check
    whose fingerprint is unchanged is reused instead of recomputed, so only
    checks that involve a new or changed dataset or link are computed
    (``evaluation.computed`` / ``evaluation.reused``). A reused result is
    trusted as the earlier build wrote it; hashes are not signatures.

    Returns the results for ``checks.json``. ``discrepancies`` (recomputed
    every run) lists the comparisons beyond tolerance through a live join,
    with their explanation and the quality annotation IRIs that
    :func:`combine` writes. The DuckDB connection is in memory, single
    threaded, with external access, extension loading and configuration
    changes disabled.
    """
    if not isinstance(store, ox.Store):
        raise ValueError("combine: run_cross_source_checks needs a pyoxigraph Store")
    _date_text(build_date, "build_date")
    if isinstance(parquet_dirs, (str, Path)) or not isinstance(parquet_dirs, Sequence):
        raise ValueError("combine: parquet_dirs must be a sequence of dataset build directories")
    cfg = config.current()
    crosswalk = iri.corpus_graph("crosswalk", corpus_version, cfg=cfg)
    inputs = _check_inputs(store, parquet_dirs, manifests, cfg)
    links = _crosswalk_links(store, crosswalk, cfg)
    reusable, previous_version = _previous_checks(previous)
    con = _duckdb()
    try:
        plans = [_plan(con, store, inputs, source, check, links, cfg)
                 for source in sorted(inputs) for check in _declared_checks(inputs[source])]
        _one_reference_per_stock(plans)
        units, computed, reused = [], [], []
        for plan in plans:
            if plan["unit"]["status"] != "run":
                units.append(plan["unit"])
                continue
            fingerprint = _fingerprint(plan, inputs)
            if fingerprint in reusable:
                units.append(reusable[fingerprint])
                reused.append(fingerprint)
            else:
                units.append(_compare(con, plan, fingerprint))
                computed.append(fingerprint)
    finally:
        con.close()
    units.sort(key=lambda unit: (unit["source"], unit["check"]["id"]))
    return {"schema": _CHECKS_SCHEMA, "algorithm": CHECK_ALGORITHM, "corpus_version": str(corpus_version),
            "build_date": build_date,
            "datasets": {d: {"slug": inputs[d]["slug"], "version": inputs[d]["version"],
                             "observations_sha256": inputs[d]["parquet_sha256"],
                             "dataset_trig_sha256": inputs[d]["trig_sha256"]} for d in sorted(inputs)},
            "checks": units, "discrepancies": _discrepancies(units, inputs, cfg),
            "evaluation": {"previous": previous_version, "computed": sorted(computed), "reused": sorted(reused)}}


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------

def _date_text(value, what):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"combine: {what} must be an explicit YYYY-MM-DD date (never the wall clock)")
    try:
        _dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"combine: {what} must be a real calendar date") from exc
    return value


def _read_regular(path: Path) -> bytes:
    """Bytes of a regular file, without following a symlink at the last step."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ValueError(f"combine: cannot safely read {path.name}") from exc
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"combine: {path.name} is not a regular file")
        return stream.read()


def _separate(destination: Path, roots: Sequence[Path]) -> None:
    for root in roots:
        if destination == root or destination.is_relative_to(root) or root.is_relative_to(destination):
            raise ValueError("combine: the corpus output must not contain or sit inside a dataset build")


def _prior_corpus(destination: Path, corpus_version: str):
    """None when absent; else the prior corpus build's summary bytes (it is replaced only if recognised)."""
    if not destination.exists() and not destination.is_symlink():
        return None
    if destination.is_symlink() or not destination.is_dir():
        raise ValueError("combine: output path exists and is not a corpus build directory")
    names = {path.name for path in destination.iterdir()}
    if not names:
        return b""
    try:
        payload = _read_regular(destination / "summary.json")
        summary = _json(payload, "corpus summary")
    except ValueError as exc:
        raise ValueError("combine: output directory holds something other than a corpus build") from exc
    if (not isinstance(summary, dict) or summary.get("schema") != _SUMMARY_SCHEMA
            or summary.get("corpus_version") != str(corpus_version) or not names <= set(CORPUS_FILES)):
        raise ValueError("combine: output directory is not a recognised build of this corpus version")
    return payload


def _crosswalk_inputs(crosswalks, identity):
    if isinstance(crosswalks, (str, Path)) or not isinstance(crosswalks, Sequence):
        raise ValueError("combine: crosswalks must be a sequence of CrosswalkRow / CrosswalkProposal")
    published, proposals, seen = [], [], []
    for item in crosswalks:
        if item in seen:
            continue                   # the same input twice is one assertion
        seen.append(item)
        if isinstance(item, identity.CrosswalkRow):
            published.append(item)
        elif isinstance(item, CrosswalkProposal):
            if not isinstance(item.run, AgentRun):
                raise ValueError("combine: a crosswalk proposal names the AgentRun that made it")
            proposals.append(item)
        else:
            raise ValueError(f"combine: unsupported crosswalk input {type(item).__name__}")
    order = lambda r: (r.mapping_set, str(r.subject), str(r.predicate), str(r.object))
    return sorted(published, key=lambda r: (*order(r), r.published_source, str(r.source_version))), \
        sorted(proposals, key=lambda r: (*order(r), r.run.run_id))


def _identity_inputs(sources, identity):
    if isinstance(sources, (str, Path)) or not isinstance(sources, Sequence):
        raise ValueError("combine: identity_sources must be a sequence of parsed identity sources")
    out = []
    for data in sources:
        if not isinstance(data, identity.DfoSmuCuDu):
            raise ValueError("combine: an identity source must be parsed by identity.read_dfo_smu_cu_du")
        if data not in out:
            out.append(data)
    return sorted(out, key=lambda d: (d.source_iri, d.source_version, d.sha256))


def _load_builds(store, roots, cfg):
    """Verify and load every build; {dataset IRI: (root, manifest)}."""
    expected = {"base": cfg.base, "profile_base": cfg.profile_base, "sdpv": cfg.sdpv}
    loaded, slugs = {}, {}
    for root in roots:
        try:
            early = _json(_read_regular(root / "manifest.json"), "manifest")
        except ValueError:
            early = None
        if not isinstance(early, dict) or early.get("schema") not in _FORMATS:
            raise ValueError("combine: not a salmongraph-build/1 or salmongraph-build/2 dataset build; a legacy export needs its "
                             "explicit adapter before it can join a corpus")
        if early.get("configuration") != expected:
            raise ValueError("combine: a dataset build records another IRI configuration than the corpus; "
                             "rebuild it under the corpus base rather than mixing layouts")
        known = loaded.get(early.get("dataset_iri"))
        if known is not None:
            if known[1] != early:
                raise ValueError("combine: two different builds claim one dataset release")
            continue
        if early.get("slug") in slugs:
            raise ValueError(f"combine: a corpus holds one release per dataset; {early.get('slug')!r} "
                             "is given in two versions")
        manifest = load_dataset_build(store, root)
        if manifest != early:
            raise ValueError("combine: dataset build changed while it was loaded")
        loaded[manifest["dataset_iri"]] = (root, manifest)
        slugs[manifest["slug"]] = manifest["dataset_iri"]
    return loaded


def _walk_iris(term, out):
    if isinstance(term, ox.NamedNode):
        out.add(term.value)
    elif isinstance(term, ox.Triple):
        _walk_iris(term.subject, out), _walk_iris(term.predicate, out), _walk_iris(term.object, out)
    elif isinstance(term, ox.Literal):
        out.add(term.datatype.value)


def _declared_at_pins(store, vocab):
    found = set()
    for q in store:
        for term in (q.subject, q.predicate, q.object):
            _walk_iris(term, found)
    guarded = sorted(i for i in found if vocab.is_guarded(i))
    bad = vocab.check(guarded)
    if bad:
        from .vocab import UndeclaredIRIError
        raise UndeclaredIRIError(bad)


def _gate_context(store, cfg):
    """The loaded quads the identity gate must see; nothing else is copied into Python.

    Reifiers and statement parts, review marks under any profile base,
    ``dcterms:source``, and every triple between two identity nodes: the only
    statements a crosswalk or membership write can clash with.
    """
    rdf = config.STATIC_NS["rdf"]
    keep = {rdf + "reifies", rdf + "subject", rdf + "predicate", rdf + "object",
            config.STATIC_NS["dcterms"] + "source"}
    nodes = cfg.base + "id/"
    out = []
    for q in store:
        p = q.predicate.value
        if (p in keep or p.endswith(("/reviewStatus", "#reviewStatus"))
                or (isinstance(q.subject, ox.NamedNode) and q.subject.value.startswith(nodes)
                    and isinstance(q.object, ox.NamedNode) and q.object.value.startswith(nodes))):
            out.append(q)
    return out


def _write_proposals(builder, proposals, graph, identity, cfg):
    runs = {}
    for proposal in proposals:
        known = runs.setdefault(proposal.run.run_id, proposal.run)
        if known != proposal.run:
            raise ValueError(f"combine: agent run {proposal.run.run_id!r} is given with two models or dates")
    nodes = {}
    for run_id, run in sorted(runs.items()):
        agent = provenance.ai_agent(builder, run.model, graph=graph)
        activity = provenance.activity_node(builder, iri.activity("agent-run", run_id, cfg=cfg), graph=graph,
                                            label=f"agent run {run_id}", date=run.date, associated_with=[agent])
        nodes[run_id] = (agent, activity)
    for p in proposals:
        agent, activity = nodes[p.run.run_id]
        identity.add_crosswalk(builder, p.subject, p.predicate, p.object, mapping_set=p.mapping_set, graph=graph,
                               justification=identity.AGENT_JUSTIFICATION, evidence=p.evidence,
                               confidence_score=p.confidence_score, agent=agent, activity=activity,
                               confidence=p.confidence, date=p.run.date)


def _no_vocabulary_subjects(quads):
    namespaces = tuple(config.VOCAB_NAMESPACES.values())
    def subjects(term):
        if isinstance(term, ox.Triple):
            yield from subjects(term.object)
            if isinstance(term.subject, ox.NamedNode):
                yield term.subject.value
    bad = set()
    for q in quads:
        names = [q.subject.value] if isinstance(q.subject, ox.NamedNode) else []
        names.extend(subjects(q.object))
        bad.update(n for n in names if n.startswith(namespaces))
    if bad:
        raise ValueError(f"combine: refusing triples whose subject is an smn, gcdfo or PSC IRI: {sorted(bad)}")


# --------------------------------------------------------------------------
# Cross-source check inputs
# --------------------------------------------------------------------------

def _check_inputs(store, dirs, manifests, cfg):
    import pyarrow as pa
    import pyarrow.parquet as pq
    expected = {"base": cfg.base, "profile_base": cfg.profile_base, "sdpv": cfg.sdpv}
    inputs = {}
    for directory in dirs:
        root = _build_root(directory)
        manifest = _json(_read_regular(root / "manifest.json"), "manifest")
        _, graphs = _manifest(manifest)
        if manifest["configuration"] != expected:
            raise ValueError("combine: a check input records another IRI configuration than the corpus")
        dataset = manifest["dataset_iri"]
        if manifests is not None and manifests.get(dataset) != manifest:
            raise ValueError("combine: a check input's manifest differs from the one that was loaded")
        records = {item["path"]: item for item in manifest["files"] if isinstance(item, dict)}
        payload = _read_regular(root / "observations.parquet")
        sha = hashlib.sha256(payload).hexdigest()
        if "observations.parquet" not in records or records["observations.parquet"]["sha256"] != sha:
            raise ValueError("combine: observations.parquet differs from its manifest")
        trig = records.get("dataset.trig", {}).get("sha256")
        if dataset in inputs:
            if inputs[dataset]["manifest"] != manifest:
                raise ValueError("combine: two check inputs claim one dataset release with different content")
            continue
        for graph, count in manifest["quad_counts"].items():
            if sum(1 for _ in store.quads_for_pattern(None, None, None, ox.NamedNode(graph))) != count:
                raise ValueError("combine: the store does not hold this dataset release as its manifest counts it")
        try:
            table = pq.read_table(pa.BufferReader(payload))
            _parquet_schema(table.schema, pa)
        except (ValueError, OSError, pa.ArrowException) as exc:
            raise ValueError("combine: invalid observation Parquet") from exc
        inputs[dataset] = {"iri": dataset, "slug": manifest["slug"], "version": manifest["version"],
                           "manifest": manifest, "table": table, "parquet_sha256": sha, "trig_sha256": trig,
                           "cube": graphs["cube"]}
    return inputs


def _declared_checks(source):
    validation = source["manifest"].get("validation", {})
    declared = validation.get("cross_source", {}).get("expectations", []) if isinstance(validation, dict) else []
    if not isinstance(declared, list):
        raise ValueError("combine: malformed cross-source expectations in a manifest")
    checks, ids = [], set()
    for check in declared:
        if (not isinstance(check, dict) or set(check) != set(_CHECK_KEYS)
                or not all(isinstance(check[k], str) and check[k].strip() for k in _CHECK_KEYS if k != "tolerance")
                or isinstance(check["tolerance"], bool) or not isinstance(check["tolerance"], (int, float))
                or not math.isfinite(check["tolerance"]) or check["tolerance"] < 0):
            raise ValueError("combine: malformed cross-source check in a manifest")
        if check["id"] in ids:
            raise ValueError(f"combine: check id {check['id']!r} is declared twice in one spec")
        ids.add(check["id"])
        checks.append({k: check[k] for k in _CHECK_KEYS})
    return sorted(checks, key=lambda c: c["id"])


def _duckdb():
    import duckdb
    return duckdb.connect(":memory:", config={
        "enable_external_access": False, "autoload_known_extensions": False,
        "autoinstall_known_extensions": False, "threads": 1, "lock_configuration": True})


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


class _Invalid(Exception):
    """A check that cannot run as declared; its reason is reported, not raised."""


def _side(con, store, data, measure, kind, cfg, label):
    """(column IRI, join dimension, rows) of one dataset's measure; rows are tuples
    (obs, node, year, value, unit, year basis, review status), one per observation IRI."""
    import pyarrow as pa
    observed = N("sosa:observedProperty")
    columns = set()
    for q in store.quads_for_pattern(None, observed, None, ox.NamedNode(data["cube"])):
        if isinstance(q.object, ox.NamedNode):
            columns.add(q.object.value)
    named = sorted(c for c in columns if (p := iri.parse(c, cfg=cfg)) is not None and p.kind == "column"
                   and p.parts.get("column") == measure)
    if not named:
        raise _Invalid(f"{label} measure {measure!r} has no observations in {data['slug']}")
    if len(named) > 1:
        raise _Invalid(f"{label} measure {measure!r} names more than one column in {data['slug']}")
    column = named[0]
    obs = sorted({q.subject.value for q in store.quads_for_pattern(None, observed, ox.NamedNode(column),
                                                                  ox.NamedNode(data["cube"]))
                  if isinstance(q.subject, ox.NamedNode)})
    table = data["table"]
    prefix = cfg.base + "id/" + iri.segment(kind) + "/"
    view = "rows_" + iri.stable_key(data["iri"], measure, kind)
    con.register(view + "_all", table)
    con.register(view + "_obs", pa.table({"obs_iri": pa.array(obs, pa.string())}))
    candidates = []
    for name in table.schema.names:
        if name in _PARQUET_FIXED or not name.endswith("_iri"):
            continue
        hits = con.execute(
            f"SELECT count(*) FILTER (WHERE starts_with({_quote(name)}, ?)), "
            f"count(*) FILTER (WHERE {_quote(name)} IS NOT NULL AND NOT starts_with({_quote(name)}, ?)) "
            f"FROM {view}_all WHERE obs_iri IN (SELECT obs_iri FROM {view}_obs)", [prefix, prefix]).fetchone()
        if hits[0]:
            if hits[1]:
                raise _Invalid(f"{label} dimension {name[:-4]!r} mixes {kind!r} nodes with other values")
            candidates.append(name)
    if not candidates:
        raise _Invalid(f"{label} measure {measure!r} has no identity dimension of kind {kind!r}")
    if len(candidates) > 1:
        raise _Invalid(f"{label} measure {measure!r} has more than one identity dimension of kind {kind!r}")
    dimension = candidates[0]
    rows = con.execute(
        f"SELECT DISTINCT obs_iri, {_quote(dimension)}, year, value, unit_iri, year_basis_iri, review_status "
        f"FROM {view}_all WHERE obs_iri IN (SELECT obs_iri FROM {view}_obs) AND {_quote(dimension)} IS NOT NULL "
        f"ORDER BY obs_iri").fetchall()
    if len({row[0] for row in rows}) != len(rows):
        raise ValueError("combine: one observation IRI carries two different rows")
    con.register(view, pa.table({name: pa.array([row[i] for row in rows], dtype) for i, (name, dtype) in enumerate((
        ("obs_iri", pa.string()), ("node", pa.string()), ("year", pa.int32()), ("value", pa.float64()),
        ("unit_iri", pa.string()), ("year_basis_iri", pa.string()), ("review_status", pa.string())))}))
    return column, dimension, rows, view


# --------------------------------------------------------------------------
# Joins through the shared crosswalk graph
# --------------------------------------------------------------------------

def _crosswalk_links(store, graph, cfg):
    """Reified links of the shared crosswalk graph, with their state.

    ``live``: the reified triple is asserted there (published, or reviewed);
    ``awaitingReview``: a statement-only proposal; ``rejected`` and
    ``unasserted`` (reified, neither live nor pending) never join. A live
    triple there without a reifier is ``unreified`` and never joins either.
    """
    terms = provenance.terms(cfg)
    tokens = {terms.values[t]: t for t in provenance.REVIEW_STATUSES}
    quads = list(store.quads_for_pattern(None, None, None, ox.NamedNode(graph)))
    live = {(q.subject, q.predicate, q.object) for q in quads}
    reified, statuses, justified = {}, {}, {}
    for q in quads:
        if q.predicate == _RDF_REIFIES and isinstance(q.object, ox.Triple):
            reified.setdefault(q.subject, set()).add(q.object)
        elif q.predicate.value == terms.review_status:
            statuses.setdefault(q.subject, set()).add(q.object.value if isinstance(q.object, ox.NamedNode) else "")
        elif q.predicate == N("sssom:mapping_justification") and isinstance(q.object, ox.NamedNode):
            justified.setdefault(q.subject, set()).add(q.object.value)
    links, covered = [], set()
    predicates = set(_EQUIVALENCE) | set(_AGGREGATE) | {_SKOS + "relatedMatch"}
    for reifier, triples in reified.items():
        if len(triples) != 1:
            raise ValueError("combine: a crosswalk reifier states more than one statement")
        triple = next(iter(triples))
        if triple.predicate.value not in predicates:
            continue
        spo = (triple.subject, triple.predicate, triple.object)
        status = statuses.get(reifier, set())
        if len(status) > 1 or not status <= set(tokens):
            raise ValueError("combine: a crosswalk reifier has an invalid or conflicting review status")
        token = tokens[next(iter(status))] if status else None
        if token == "awaitingReview":
            if spo in live:
                raise ValueError("combine: a crosswalk statement awaiting review is live")
            state = "awaitingReview"
        elif token == "rejected":
            state = "rejected"
        elif spo in live:
            state = "live"
            covered.add(spo)
        else:
            state = "unasserted"
        parsed = iri.parse(reifier.value, cfg=cfg) if isinstance(reifier, ox.NamedNode) else None
        mapping_set = parsed.parts.get("set") if parsed is not None and parsed.kind == "xwalk" else None
        links.append({"reifier": reifier.value if isinstance(reifier, ox.NamedNode) else str(reifier),
                      "subject": triple.subject.value, "predicate": triple.predicate.value,
                      "object": triple.object.value if isinstance(triple.object, ox.NamedNode) else None,
                      "state": state, "review_status": token, "mapping_set": mapping_set,
                      "justification": sorted(justified.get(reifier, ())),
                      "assertion_key": assertion_key(triple.subject, triple.predicate, triple.object, mapping_set)
                      if mapping_set and isinstance(triple.object, ox.NamedNode) else None})
    unreified = sorted({(s.value, p.value, o.value) for s, p, o in live
                        if p.value in predicates and (s, p, o) not in covered
                        and isinstance(s, ox.NamedNode) and isinstance(o, ox.NamedNode)})
    links.sort(key=lambda link: link["reifier"])
    return {"links": links, "unreified": unreified}


def _candidates(node, reference_nodes, links):
    """Join candidates of one source node: (reference node, kind, link, direction)."""
    out = []
    if node in reference_nodes:
        out.append((node, "identity", None, None))
    for link in links:
        if link["state"] not in ("live", "awaitingReview") or link["object"] is None:
            continue
        p = link["predicate"]
        for here, there, direction in ((link["subject"], link["object"], "forward"),
                                       (link["object"], link["subject"], "inverse")):
            if here != node or there not in reference_nodes:
                continue
            if p in _EQUIVALENCE:
                out.append((there, "equivalence", link, direction))
            elif p in _AGGREGATE:
                out.append((there, "aggregate", link, direction))
    return out


def _select(node, candidates):
    """One reference node, or None with the reason (unmatched / ambiguous)."""
    for kinds in (("identity", "equivalence"), ("aggregate",)):
        tier = [c for c in candidates if c[1] in kinds]
        targets = sorted({c[0] for c in tier})
        if len(targets) > 1:
            return None, "ambiguous", tier
        if targets:
            order = {"identity": 0, "live": 1, "awaitingReview": 2}
            best = min(tier, key=lambda c: (order["identity"] if c[2] is None else order[c[2]["state"]],
                                            "" if c[2] is None else c[2]["predicate"],
                                            "" if c[2] is None else c[2]["reifier"]))
            return best, None, tier
    return None, "unmatched", []


def _link_record(link, direction):
    if link is None:
        return None
    return {"reifier": link["reifier"], "predicate": link["predicate"], "state": link["state"],
            "review_status": link["review_status"], "mapping_set": link["mapping_set"],
            "assertion_key": link["assertion_key"], "direction": direction}


def _empty_unit(source, check):
    unit = {key: None for key in _UNIT_KEYS}
    unit.update(source=source, check=check, status="run", pairs=[], unmatched=[], ambiguous=[],
                not_unique=[], conflicting_references=[])
    return unit


def _plan(con, store, inputs, source_iri, check, links, cfg):
    source = inputs[source_iri]
    unit = _empty_unit(source_iri, check)
    plan = {"unit": unit, "source": source, "reference": None, "pairs": []}
    references = [d for d in inputs.values() if d["slug"] == check["other"]]
    if check["other"] == source["slug"]:
        unit.update(status="invalid", reason="a cross-source check compares two different datasets")
        return plan
    if not references:
        unit.update(status="not_run", reason=f"reference dataset {check['other']!r} is not among this corpus's inputs")
        return plan
    reference = plan["reference"] = references[0]
    unit["reference"] = reference["iri"]
    try:
        s_col, _, s_rows, s_view = _side(con, store, source, check["measure"], check["join"], cfg, "source")
        r_col, _, r_rows, r_view = _side(con, store, reference, check["other_measure"], check["join"], cfg, "reference")
        unit.update(source_column=s_col, reference_column=r_col)
        units = {row[4] for row in s_rows} | {row[4] for row in r_rows}
        bases = {row[5] for row in s_rows} | {row[5] for row in r_rows}
        if len(units) > 1:
            raise _Invalid(f"units differ ({', '.join(sorted(units))}); no conversion is inferred")
        if len(bases) > 1:
            raise _Invalid(f"year bases differ ({', '.join(sorted(bases))}); no calendar is converted")
    except _Invalid as exc:
        unit.update(status="invalid", reason=str(exc))
        return plan
    unit.update(unit_iri=next(iter(units), None), year_basis_iri=next(iter(bases), None))
    reference_nodes = {row[1] for row in r_rows}
    for node in sorted({row[1] for row in s_rows}):
        candidates = _candidates(node, reference_nodes, links["links"])
        best, problem, tier = _select(node, candidates)
        if problem == "unmatched":
            unit["unmatched"].append(node)
        elif problem == "ambiguous":
            unit["ambiguous"].append({"source_node": node, "candidates": sorted(
                ({"reference_node": c[0], "kind": c[1], "link": _link_record(c[2], c[3])} for c in tier),
                key=lambda c: (c["reference_node"], c["kind"], c["link"]["reifier"] if c["link"] else ""))})
        else:
            plan["pairs"].append({"source_node": node, "reference_node": best[0], "kind": best[1],
                                  "link": _link_record(best[2], best[3])})
    plan.update(s_view=s_view, r_view=r_view)
    return plan


def _one_reference_per_stock(plans):
    """A source node is compared with one reference dataset; a node two references claim is left out."""
    claims = {}
    for plan in plans:
        if plan["unit"]["status"] == "run":
            for pair in plan["pairs"]:
                claims.setdefault((plan["source"]["iri"], pair["source_node"]), set()).add(plan["reference"]["iri"])
    for plan in plans:
        if plan["unit"]["status"] != "run":
            continue
        keep = []
        for pair in plan["pairs"]:
            claimed = claims[(plan["source"]["iri"], pair["source_node"])]
            if len(claimed) > 1:
                plan["unit"]["conflicting_references"].append(
                    {"source_node": pair["source_node"], "references": sorted(claimed)})
            else:
                keep.append(pair)
        plan["pairs"] = keep


def _fingerprint(plan, inputs):
    source, reference = plan["source"], plan["reference"]
    content = {"algorithm": CHECK_ALGORITHM, "check": plan["unit"]["check"],
               "source": [source["iri"], source["parquet_sha256"], source["trig_sha256"]],
               "reference": [reference["iri"], reference["parquet_sha256"], reference["trig_sha256"]],
               "pairs": plan["pairs"], "unmatched": plan["unit"]["unmatched"],
               "ambiguous": plan["unit"]["ambiguous"],
               "conflicting_references": plan["unit"]["conflicting_references"]}
    return hashlib.sha256(_det_json(content)).hexdigest()


def _det_json(value) -> bytes:
    from .io import det
    return det.json_bytes(value)


def _relative(source, reference):
    if reference == 0:
        return 0.0 if source == 0 else None
    return abs(source - reference) / abs(reference)


def _compare(con, plan, fingerprint):
    import pyarrow as pa
    unit = dict(plan["unit"], fingerprint=fingerprint, pairs=[], not_unique=[])
    tolerance = float(unit["check"]["tolerance"])
    key = fingerprint[:16]
    con.register(f"pairs_{key}", pa.table({
        "source_node": pa.array([p["source_node"] for p in plan["pairs"]], pa.string()),
        "reference_node": pa.array([p["reference_node"] for p in plan["pairs"]], pa.string())}))
    s, r, pairs = plan["s_view"], plan["r_view"], f"pairs_{key}"
    for side, view, column in (("source", s, "source_node"), ("reference", r, "reference_node")):
        for node, year, count in con.execute(
                f"SELECT v.node, v.year, count(*) FROM {view} v WHERE v.node IN (SELECT {column} FROM {pairs}) "
                f"GROUP BY v.node, v.year HAVING count(*) > 1 ORDER BY v.node, v.year").fetchall():
            unit["not_unique"].append({"side": side, "node": node, "year": year, "rows": count})
    rows = con.execute(
        f"WITH s AS (SELECT *, count(*) OVER (PARTITION BY node, year) AS n FROM {s}), "
        f"r AS (SELECT *, count(*) OVER (PARTITION BY node, year) AS n FROM {r}) "
        f"SELECT p.source_node, s.year, s.obs_iri, s.value, s.review_status, r.obs_iri, r.value, r.review_status "
        f"FROM {pairs} p JOIN s ON s.node = p.source_node AND s.n = 1 "
        f"JOIN r ON r.node = p.reference_node AND r.year = s.year AND r.n = 1 "
        f"ORDER BY p.source_node, s.year").fetchall()
    years = {}
    for view, column in ((s, "source"), (r, "reference")):
        for node, year in con.execute(f"SELECT DISTINCT node, year FROM {view}").fetchall():
            years.setdefault((column, node), set()).add(year)
    by_node = {}
    for node, year, s_obs, s_value, s_status, r_obs, r_value, r_status in rows:
        by_node.setdefault(node, []).append((year, s_obs, s_value, s_status, r_obs, r_value, r_status))
    for pair in plan["pairs"]:
        found = by_node.get(pair["source_node"], [])
        comparisons, statuses = [], {"source": set(), "reference": set()}
        for year, s_obs, s_value, s_status, r_obs, r_value, r_status in found:
            rel = _relative(s_value, r_value)
            comparisons.append({"year": year, "source_obs": s_obs, "source_value": s_value,
                                "reference_obs": r_obs, "reference_value": r_value,
                                "relative_difference": rel,
                                "within_tolerance": rel is not None and rel <= tolerance})
            statuses["source"].add(s_status or "source-stated")
            statuses["reference"].add(r_status or "source-stated")
        within = sum(c["within_tolerance"] for c in comparisons)
        known = [c["relative_difference"] for c in comparisons if c["relative_difference"] is not None]
        s_years = years.get(("source", pair["source_node"]), set())
        r_years = years.get(("reference", pair["reference_node"]), set())
        provisional = (pair["link"] is not None and pair["link"]["state"] != "live") or \
            "awaitingReview" in statuses["source"] | statuses["reference"]
        unit["pairs"].append({**pair, "years": len(comparisons), "within": within,
                              "share_within": within / len(comparisons) if comparisons else None,
                              "max_relative_difference": max(known) if known else None,
                              "source_only_years": len(s_years - r_years), "reference_only_years": len(r_years - s_years),
                              "review_status": {k: sorted(v) for k, v in statuses.items()},
                              "provisional": provisional, "comparisons": comparisons})
    return unit


def _previous_checks(previous):
    if previous is None:
        return {}, None
    if isinstance(previous, Mapping):
        data = previous
    else:
        root = _build_root(previous)
        data = _json(_read_regular(root / "checks.json"), "previous checks")
    if not isinstance(data, Mapping) or data.get("schema") != _CHECKS_SCHEMA or not isinstance(data.get("checks"), list):
        raise ValueError("combine: previous is not a corpus checks.json")
    version = data.get("corpus_version")
    if data.get("algorithm") != CHECK_ALGORITHM:
        return {}, version            # other rules: recompute everything
    reusable = {}
    for unit in data["checks"]:
        if (isinstance(unit, dict) and set(unit) == set(_UNIT_KEYS) and unit.get("status") == "run"
                and isinstance(unit.get("fingerprint"), str) and re.fullmatch(r"[0-9a-f]{64}", unit["fingerprint"])
                and isinstance(unit.get("pairs"), list)):
            reusable[unit["fingerprint"]] = unit
    return reusable, version


# --------------------------------------------------------------------------
# Discrepancies and the quality graph
# --------------------------------------------------------------------------

def _discrepancies(units, inputs, cfg):
    """Comparisons beyond tolerance through a live join, explained, keyed by content."""
    index = {}
    for unit in units:
        if unit["status"] != "run":
            continue
        for pair in unit["pairs"]:
            for c in pair["comparisons"]:
                index.setdefault((unit["source"], unit["source_column"], unit["reference"], c["source_obs"],
                                  pair["reference_node"]), []).append((unit, c))
    out = []
    for unit in units:
        if unit["status"] != "run":
            continue
        check = unit["check"]
        check_key = hashlib.sha256(_det_json(check)).hexdigest()
        slug = inputs[unit["source"]]["slug"]
        for pair in unit["pairs"]:
            if pair["provisional"]:
                continue        # a pending link or pending semantics: evidence for review, not an annotation
            for c in pair["comparisons"]:
                if c["within_tolerance"]:
                    continue
                matched = None
                if pair["kind"] == "aggregate":
                    explanation = "aggregate-membership"
                else:
                    others = sorted(((u["check"]["id"], u, other) for u, other in index.get(
                        (unit["source"], unit["source_column"], unit["reference"], c["source_obs"],
                         pair["reference_node"]), ()) if u is not unit and u["reference_column"] != unit["reference_column"]
                        and other["within_tolerance"]), key=lambda item: item[0])
                    if others:
                        _, u, other = others[0]
                        explanation = "measure-differs"
                        matched = {"check": u["check"]["id"], "reference_column": u["reference_column"],
                                   "reference_obs": other["reference_obs"],
                                   "reference_value": other["reference_value"],
                                   "relative_difference": other["relative_difference"],
                                   "tolerance": u["check"]["tolerance"]}
                    else:
                        explanation = "unexplained"
                link = pair["link"]["reifier"] if pair["link"] else None
                pair_key = iri.stable_key(c["source_obs"], c["reference_obs"])
                out.append({
                    "annotation": iri.quality(slug, check["id"], iri.stable_key(
                        check_key, c["source_obs"], c["reference_obs"], link or "identity", explanation), cfg=cfg),
                    "measurement": None if c["relative_difference"] is None else
                    iri.quality(slug, check["id"], pair_key, "relative-difference", cfg=cfg),
                    "check": check["id"], "source": unit["source"], "reference": unit["reference"],
                    "source_column": unit["source_column"], "reference_column": unit["reference_column"],
                    "source_obs": c["source_obs"], "reference_obs": c["reference_obs"], "year": c["year"],
                    "source_value": c["source_value"], "reference_value": c["reference_value"],
                    "relative_difference": c["relative_difference"], "tolerance": check["tolerance"],
                    "kind": pair["kind"], "link": link, "explanation": explanation, "matched": matched})
    return sorted(out, key=lambda d: d["annotation"])


def _column_name(column, cfg):
    parsed = iri.parse(column, cfg=cfg)
    return parsed.parts.get("column", column) if parsed is not None else column


def _number(value):
    return format(value, ".12g")


def _quality_quads(checks, graph, software, activity, cfg):
    from .graph import GraphBuilder
    b = GraphBuilder(cfg=cfg)
    found = checks["discrepancies"]
    if not found:
        return []
    root = iri.check_mintable(cfg.profile_base, cfg=cfg)
    scheme = iri.profile_scheme("discrepancy-explanations", cfg=cfg)
    metric = iri.profile_concept("quality-metrics", "relative-difference", cfg=cfg)
    note = ox.Literal("Provisional corpus profile term (salmongraph). DQV defines the annotation, dimension and "
                      "metric classes but no catalogue of cross-source discrepancy causes or a relative-difference "
                      "metric. salmongraph/INTERFACES.md 6.4.", language="en")
    b.type(scheme, "skos:ConceptScheme", graph)
    b.label(scheme, "Cross-source discrepancy explanations", graph, predicate="skos:prefLabel")
    b.add(scheme, "rdfs:isDefinedBy", root, graph)
    b.add(scheme, "skos:editorialNote", note, graph)
    for token in sorted({d["explanation"] for d in found}):
        label, definition = EXPLANATIONS[token]
        concept = iri.profile_concept("discrepancy-explanations", token, cfg=cfg)
        b.type(concept, "skos:Concept", graph)
        b.type(concept, "dqv:Dimension", graph)
        b.add(concept, "skos:inScheme", scheme, graph)
        b.add(scheme, "skos:hasTopConcept", concept, graph)
        b.label(concept, label, graph, predicate="skos:prefLabel")
        b.add(concept, "skos:notation", L(token), graph)
        b.add(concept, "skos:definition", ox.Literal(definition, language="en"), graph)
        b.add(concept, "rdfs:isDefinedBy", root, graph)
    b.type(metric, "dqv:Metric", graph)
    b.label(metric, "Relative difference from the reference value", graph)
    b.add(metric, "skos:definition", ox.Literal(
        "|source value - reference value| / |reference value| for one source observation and the "
        "reference observation its check compares it with.", language="en"), graph)
    b.add(metric, "dqv:expectedDataType", "xsd:double", graph)
    b.add(metric, "rdfs:isDefinedBy", root, graph)
    b.add(metric, "skos:editorialNote", note, graph)
    for d in found:
        annotation, measurement = d["annotation"], d["measurement"]
        if d["relative_difference"] is not None:    # undefined against a reference value of 0
            b.type(measurement, "dqv:QualityMeasurement", graph)
            b.add(measurement, "dqv:computedOn", d["source_obs"], graph)
            b.add(measurement, "dqv:isMeasurementOf", metric, graph)
            b.add(measurement, "dqv:value", L(float(d["relative_difference"])), graph)
            b.add(measurement, "prov:wasDerivedFrom", d["reference_obs"], graph)
            b.add(measurement, "prov:wasGeneratedBy", activity, graph)
            b.add(annotation, "prov:wasDerivedFrom", measurement, graph)
        b.type(annotation, "dqv:QualityAnnotation", graph)
        b.add(annotation, "oa:motivatedBy", "dqv:qualityAssessment", graph)
        b.add(annotation, "oa:hasTarget", d["source_obs"], graph)
        b.add(annotation, "oa:hasTarget", d["reference_obs"], graph)
        b.add(annotation, "dqv:inDimension", iri.profile_concept("discrepancy-explanations", d["explanation"], cfg=cfg), graph)
        if d["link"]:
            b.add(annotation, "prov:wasDerivedFrom", d["link"], graph)
        b.add(annotation, "prov:wasGeneratedBy", activity, graph)
        b.add(annotation, "prov:wasAttributedTo", software, graph)
        source_name = _column_name(d["source_column"], cfg)
        reference_name = _column_name(d["reference_column"], cfg)
        difference = ("undefined (reference value 0)" if d["relative_difference"] is None
                      else _number(d["relative_difference"]))
        text = (f"{d['year']}: source {source_name} {_number(d['source_value'])} vs reference {reference_name} "
                f"{_number(d['reference_value'])}; relative difference {difference} exceeds the check "
                f"{d['check']} tolerance {_number(float(d['tolerance']))}.")
        if d["matched"]:
            m = d["matched"]
            b.add(annotation, "prov:wasDerivedFrom", m["reference_obs"], graph)
            text += (f" The same source value agrees within {_number(float(m['tolerance']))} with reference "
                     f"{_column_name(m['reference_column'], cfg)} {_number(m['reference_value'])} (check {m['check']}).")
        if d["kind"] == "aggregate":
            text += " The two units are joined by an aggregate (broadMatch/narrowMatch) link."
        b.add(annotation, "oa:bodyValue", L(text), graph)
    return b.quads


# --------------------------------------------------------------------------
# Summary and outputs
# --------------------------------------------------------------------------

def _curie(value, cfg):
    for prefix, namespace in sorted(cfg.prefixes.items(), key=lambda item: -len(item[1])):
        if value.startswith(namespace) and len(value) > len(namespace):
            return f"{prefix}:{value[len(namespace):]}"
    return value


def _summary(store, cfg, corpus_version, build_date, datasets, checks, graphs, vocab, vocab_graphs,
             sources, identity):
    vocab_names = {ox.NamedNode(g) for g in vocab_graphs.values()}
    per_graph = Counter(q.graph_name.value for q in store)
    corpus_quads = [q for q in store if q.graph_name not in vocab_names]
    mentions = set()
    for q in corpus_quads:
        for term in (q.subject, q.object):
            _walk_iris(term, mentions)
    nodes = {}
    for value in sorted(mentions):
        if value.startswith(cfg.base + "id/"):
            parsed = iri.parse(value, cfg=cfg)
            if parsed is not None and parsed.kind == "id":
                kinds = nodes.setdefault(parsed.parts["authority"], Counter())
                kinds[parsed.parts["kind"]] += 1
    links = _crosswalk_links(store, graphs["crosswalk"], cfg)
    by_state = {"live": Counter(), "awaitingReview": Counter(), "rejected": Counter(), "unasserted": Counter()}
    for link in links["links"]:
        by_state[link["state"]][_curie(link["predicate"], cfg)] += 1
    membership = _membership_links(store, graphs["membership"], cfg)
    restated = identity.identity_restatements(corpus_quads, identity_graph=graphs["identity"], cfg=cfg)
    pins = {key: {k: v for k, v in pin.items() if k != "path"} for key, pin in vocab.pins_dict().items()}
    status = Counter(unit["status"] for unit in checks["checks"])
    status.update(computed=len(checks["evaluation"]["computed"]), reused=len(checks["evaluation"]["reused"]))
    return {
        "schema": _SUMMARY_SCHEMA, "corpus_version": str(corpus_version), "build_date": build_date,
        "configuration": {"base": cfg.base, "profile_base": cfg.profile_base, "sdpv": cfg.sdpv},
        "graphs": dict(sorted(graphs.items())), "vocabulary_graphs": dict(sorted(vocab_graphs.items())),
        "datasets": [{"dataset": d, "slug": m["slug"], "version": m["version"], "build_date": m["build_date"],
                      "observations": m["observations"], "quads": sum(m["quad_counts"].values()),
                      "publication_ready": m["publication_ready"],
                      "vocabulary_pins": {k: ("same" if m["vocabularies"].get(k, {}).get("sha256") == pin["sha256"]
                                              else "differs") for k, pin in sorted(pins.items())}}
                     for d, (_, m) in sorted(datasets.items())],
        "identity_sources": [{"source_iri": s.source_iri, "source_version": s.source_version, "sha256": s.sha256,
                              "counts": dict(sorted(s.counts.items()))} for s in sources],
        "quads": {"total": len(store), "per_graph": dict(sorted(per_graph.items()))},
        "identity_nodes": {a: dict(sorted(k.items())) for a, k in sorted(nodes.items())},
        "identity_restatements": {"count": len(restated),
                                  "by_graph": dict(sorted(Counter(g for _, _, g in restated).items()))},
        "crosswalk_links": {state: dict(sorted(c.items())) for state, c in by_state.items()},
        "crosswalk_unreified": len(links["unreified"]),
        "membership_links": membership,
        "checks": dict(sorted(status.items())),
        "discrepancies": dict(sorted(Counter(d["explanation"] for d in checks["discrepancies"]).items())),
        "review_counts": review.status_counts(corpus_quads),
        "term_gaps": {"status": "not_available",
                      "reason": "dataset builds do not carry their specs' term_requests; nothing is inferred"},
        "vocabularies": pins,
        "publication_ready": False,
        "scientific_review": "not performed; cross-source checks compare declared measures and approve nothing",
    }


def _membership_links(store, graph, cfg):
    from .identity import MEMBERSHIP_PREDICATES
    terms = provenance.terms(cfg)
    pending = ox.NamedNode(terms.values["awaitingReview"])
    quads = list(store.quads_for_pattern(None, None, None, ox.NamedNode(graph)))
    live = {(q.subject, q.predicate, q.object) for q in quads}
    status = {q.subject for q in quads if q.predicate.value == terms.review_status and q.object == pending}
    predicates = {N(p, cfg=cfg).value for p in MEMBERSHIP_PREDICATES}
    out = {"live": Counter(), "awaitingReview": Counter()}
    for q in quads:
        if q.predicate == _RDF_REIFIES and isinstance(q.object, ox.Triple) and q.object.predicate.value in predicates:
            t = q.object
            if q.subject in status:
                out["awaitingReview"][_curie(t.predicate.value, cfg)] += 1
            elif (t.subject, t.predicate, t.object) in live:
                out["live"][_curie(t.predicate.value, cfg)] += 1
    return {state: dict(sorted(c.items())) for state, c in out.items()}


def _sssom_bytes(store, graph, cfg, corpus_version):
    """The live crosswalk links as canonical SSSOM/TSV, written by metasalmonpy."""
    import tempfile
    import pandas as pd
    from metasalmonpy import sssom
    links = [link for link in _crosswalk_links(store, graph, cfg)["links"] if link["state"] == "live"]
    quads = list(store.quads_for_pattern(None, None, None, ox.NamedNode(graph)))
    def values(reifier, predicate):
        return sorted(q.object.value for q in quads if q.subject == ox.NamedNode(reifier)
                      and q.predicate == N(predicate, cfg=cfg))
    identity_graph = iri.corpus_graph("identity", corpus_version, cfg=cfg)
    rows = []
    for link in links:
        justification = values(link["reifier"], "sssom:mapping_justification")
        if len(justification) != 1:
            raise ValueError("combine: a live crosswalk link needs exactly one mapping justification")
        confidence = values(link["reifier"], "sssom:confidence")
        sources = values(link["reifier"], "dcterms:source")
        notes = values(link["reifier"], "dcterms:description")
        rows.append({"record_id": link["reifier"], "subject_id": link["subject"],
                     "predicate_id": _curie(link["predicate"], cfg), "object_id": link["object"],
                     "mapping_justification": _curie(justification[0], cfg),
                     "confidence": confidence[0] if confidence else None,
                     "mapping_source": sources[0] if len(sources) == 1 else None,
                     "comment": " | ".join(notes) if notes else None})
    columns = ["record_id", "subject_id", "predicate_id", "object_id", "mapping_justification",
               "confidence", "mapping_source", "comment"]
    frame = pd.DataFrame(rows, columns=columns, dtype=object)
    frame = frame[[c for c in columns if c in ("record_id", "subject_id", "predicate_id", "object_id",
                                                "mapping_justification") or frame[c].notna().any()]]
    metadata = {"sssom_version": sssom.SSSOM_VERSION, "curie_map": {},
                "mapping_set_id": graph, "mapping_set_version": str(corpus_version),
                "mapping_set_title": f"Live crosswalk links of corpus {corpus_version}",
                "mapping_set_description": "Published and reviewed links of the shared crosswalk graph. "
                                           "Agent proposals awaiting review are not mappings yet and are left out.",
                "license": _SSSOM_UNSPECIFIED_LICENSE,
                "subject_source": identity_graph, "subject_source_version": str(corpus_version),
                "object_source": identity_graph, "object_source_version": str(corpus_version)}
    with tempfile.TemporaryDirectory(prefix=".salmongraph-sssom-") as temporary:
        root = Path(temporary)
        path = sssom.write_sdp_sssom(root, [{"metadata": metadata, "mappings": frame,
                                              "path": "crosswalk.sssom.tsv"}])
        entries = json.loads(Path(path).read_text(encoding="utf-8")).get("mapping_sets")
        if not isinstance(entries, list) or len(entries) != 1:
            raise ValueError("combine: metasalmonpy wrote an unexpected SSSOM file set")
        written = [root / entries[0]["path"]]
        if not written[0].is_file() or written[0].name != "crosswalk.sssom.tsv":
            raise ValueError("combine: metasalmonpy wrote an unexpected SSSOM file set")
        return written[0].read_bytes()


def _write_corpus(destination, prior, store, shared, checks, summary, cfg, corpus_version):
    import shutil
    import tempfile
    from .io import det
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".salmongraph-corpus-", dir=destination.parent))
    try:
        det.write_bytes(stage / "shared.trig", det.trig_bytes(shared, cfg.prefixes))
        det.write_bytes(stage / "crosswalk.sssom.tsv",
                        _sssom_bytes(store, iri.corpus_graph("crosswalk", corpus_version, cfg=cfg), cfg, corpus_version))
        det.write_json(stage / "checks.json", checks)
        summary = dict(summary, files=[{"path": name, "bytes": (stage / name).stat().st_size,
                                        "sha256": det.sha256_file(stage / name)}
                                       for name in ("checks.json", "crosswalk.sssom.tsv", "shared.trig")])
        det.write_json(stage / "summary.json", summary)
        disk = ox.Store(str(stage / "store"))
        disk.bulk_extend(store)
        disk.flush()
        del disk
        current = _prior_corpus(destination, corpus_version)
        if current != prior:
            raise ValueError("combine: the output directory changed during the build")
        if prior is None:
            os.replace(stage, destination)
        else:
            backup = Path(tempfile.mkdtemp(prefix=".salmongraph-corpus-prior-", dir=destination.parent))
            backup.rmdir()
            os.replace(destination, backup)
            try:
                os.replace(stage, destination)
            except BaseException:
                os.replace(backup, destination)
                raise
            shutil.rmtree(backup)
    except BaseException:
        if stage.exists():
            shutil.rmtree(stage)
        raise
    files = {name: destination / name for name in CORPUS_FILES}
    return CombineResult(corpus_version=str(corpus_version), out_dir=destination, store_dir=destination / "store",
                         files=files)
