"""Private corpus release packaging and local integrity checks.

Every release is versioned and immutable (architecture.md 14). Release
outputs::

    dist/corpus-<version>/              (git-ignored; private local output)
      corpus.trig.gz                    every named graph in the release, sorted, gzip mtime 0
      void.ttl                          the catalog graph (catalog.py)
      observations/<slug>/<dataset-version>.parquet
      schemaorg/<slug>/<dataset-version>.jsonld
      sdp/<slug>/<dataset-version>/     each SDP as built (also published to KNB on its own)
      review-queue.csv                  corpus-wide (review.REVIEW_QUEUE_COLUMNS)
      ledger.csv                        the ledger rows of the included datasets
      ATTRIBUTION.md                    each dataset's licence and attribution, verbatim
      manifest.json                     see below
      SHA256SUMS                        sha256sum format, sorted by path

    releases/<version>/manifest.json    the same local manifest.json, byte for byte

``manifest.json`` (canonical JSON, ``io.det.write_json``)::

    {"corpus_version", "build_date", "base", "profile_base", "public": bool,
     "files": [{"path", "bytes", "sha256", "content_sha256"?}],   # content_sha256: of the
                                                                  # uncompressed bytes of a .gz
     "datasets": [{"slug", "version", "iri", "licence", "redistribution", "build_manifest_sha256"}],
     "excluded": [{"slug", "version", "reason"}],                  # e.g. redistribution unconfirmed
     "vocab_pins": VocabIndex.pins_dict(),
     "tool_versions": {"salmongraph", "metasalmonpy", "pyoxigraph", "pyshacl", "pyarrow", "duckdb", "python"},
     "review_status_counts": review.status_counts(...),
     "graphs": {graph IRI: quad count}}

This implementation supports only ``public=False``. It records supplied rights
and attribution without clearing them or assigning aggregate terms. Public
assembly is refused; the local bundle is never uploaded by this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import TYPE_CHECKING, Sequence
import zlib

from .config import ROOT
from . import iri

if TYPE_CHECKING:  # pragma: no cover
    from .combine import CombineResult

__all__ = ["DIST_DIR", "RELEASES_DIR", "ReleaseResult", "dist_dir", "build_release",
           "verify_release"]

#: ``dist/`` at the repository root (git-ignored).
DIST_DIR = ROOT / "dist"
#: ``releases/`` at the repository root (manifests are committed).
RELEASES_DIR = ROOT / "releases"


@dataclass
class ReleaseResult:
    """What :func:`build_release` wrote."""

    corpus_version: str
    dist_dir: Path
    manifest_path: Path            # releases/<version>/manifest.json
    public: bool
    files: list[dict] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)


def dist_dir(corpus_version: str) -> Path:
    """``dist/corpus-<segment(corpus_version)>/``."""
    return DIST_DIR / ("corpus-" + iri.segment(corpus_version))


def build_release(combined: "CombineResult", *, build_dirs: Sequence[Path], build_date: str,
                  public: bool = True, out_dir: Path | None = None,
                  record_dir: Path | None = None, decisions_path: Path | None = None,
                  ledger_path: Path | None = None) -> ReleaseResult:
    """Assemble a private local bundle from verified builds and a combined snapshot.

    Public mode is deliberately unsupported. Source SDP/Parquet and retained
    build/corpus evidence are copied byte for byte; RDF is serialized through
    ``io.det``. Original quads are retained, with structural catalog additions
    only. Decisions are snapshotted as *unapplied* provenance. Nothing here
    rebuilds sources, applies decisions, clears rights or approves science.

    Explicit out_dir/record_dir and decisions_path/ledger_path can isolate a
    temporary run; omitted arguments retain the original project defaults.
    Both output directories must be absent. Complete sibling stages are
    installed with exclusive renames, rolling back the first if the second
    fails. This is exception rollback, not a crash transaction across two
    directories. The POSIX no-replace primitive must be available. Keep input
    trees stable during assembly; detected edits/replacements refuse the build.
    """
    import datetime
    import tempfile

    import pyoxigraph as ox

    from . import catalog, config, combine, ledger, review
    from .graph import GraphBuilder
    from .io import det
    from .publish import schemaorg

    if public is not False:
        raise ValueError("release: public release assembly is unsupported; pass public=False")
    if not isinstance(combined, combine.CombineResult):
        raise ValueError("release: combined must be a CombineResult")
    if not isinstance(build_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", build_date):
        raise ValueError("release: build_date must be an explicit YYYY-MM-DD")
    datetime.date.fromisoformat(build_date)
    if (isinstance(build_dirs, (str, bytes, Path)) or not isinstance(build_dirs, Sequence)
            or not build_dirs):
        raise ValueError("release: build_dirs must be a nonempty sequence")

    corpus_root = _release_path(combined.out_dir)
    roots = [_release_path(path) for path in build_dirs]
    destination = _release_path(out_dir if out_dir is not None else dist_dir(combined.corpus_version))
    record_dir = _release_path(record_dir if record_dir is not None else RELEASES_DIR / iri.segment(combined.corpus_version))
    decisions_source = _release_path(decisions_path if decisions_path is not None else review.DECISIONS_PATH)
    ledger_source = _release_path(ledger_path if ledger_path is not None else ledger.LEDGER_PATH)
    for output in (destination, record_dir):
        for source in [corpus_root, *roots, decisions_source, ledger_source]:
            if output.is_relative_to(source) or source.is_relative_to(output):
                raise ValueError("release: output and inputs must not overlap")
    if destination.is_relative_to(record_dir) or record_dir.is_relative_to(destination):
        raise ValueError("release: output directories must not overlap")
    _release_absent(destination)
    _release_absent(record_dir)
    corpus_files, corpus_stamp = _release_snapshot(corpus_root, store=True)
    if any(name != "store" and not name.startswith("store/") for name in corpus_stamp["directories"]):
        raise ValueError("release: unrecorded corpus directory")
    expected_files = {name: corpus_root / name for name in combine.CORPUS_FILES}
    if combined.files != expected_files or _release_path(combined.store_dir) != corpus_root / "store":
        raise ValueError("release: CombineResult file/store paths disagree with its output directory")
    summary = _release_json(corpus_files.get("summary.json", b""))
    _release_summary_files(summary, corpus_files)
    try:
        cfg = config.Config(**summary["configuration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("release: invalid recorded corpus configuration") from exc
    if (summary.get("schema") != "salmongraph-corpus-summary/1"
            or summary.get("corpus_version") != combined.corpus_version
            or summary.get("graphs") != combined.graphs):
        raise ValueError("release: CombineResult disagrees with the recorded corpus summary")

    with config.override(cfg):
        store, store_bytes = _release_store(combined.store_dir)
        counts = catalog.graph_triple_counts(store)
        if (type(combined.quads) is not int or combined.quads != len(store)
                or summary.get("quads") != {"total": len(store), "per_graph": counts}):
            raise ValueError("release: combined store counts disagree with its summary/result")
        if any(count == 0 for count in counts.values()):
            raise ValueError("release: explicitly empty named graphs are unsupported by the current RDF serialization contract")
        for name, graph in combined.graphs.items():
            if graph != iri.corpus_graph(name, combined.corpus_version, cfg=cfg):
                raise ValueError("release: combined shared graph identity disagrees with its configuration")
        try:
            shared = set(ox.parse(corpus_files["shared.trig"], format=ox.RdfFormat.TRIG, rename_blank_nodes=False))
        except (ValueError, SyntaxError) as exc:
            raise ValueError("release: malformed combined shared TriG") from exc
        if shared != {quad for quad in store if quad.graph_name.value in combined.graphs.values()}:
            raise ValueError("release: combined store shared graphs differ from recorded shared TriG")
        vocab = _ReleaseVocabulary(store, summary, counts, cfg)
        guarded = GraphBuilder(vocab, cfg=cfg)
        guarded.extend(q for q in store if q.graph_name.value not in summary["vocabulary_graphs"].values())
        guarded.assert_vocab()
        # Stages contain private data and never become source build locations.
        for parent in (destination.parent, record_dir.parent):
            descriptor = _release_directory(parent, create=True)
            os.close(descriptor)
        with tempfile.TemporaryDirectory(prefix=".salmongraph-release-", dir=destination.parent) as temporary:
            work = Path(temporary)
            bundle = work / "bundle"
            bundle.mkdir(mode=0o700)
            loaded = ox.Store()
            datasets, snapshots, slugs = {}, [], set()
            for index, root in enumerate(roots):
                payloads, stamp = _release_snapshot(root)
                expected_dirs = {parent.as_posix() for name in payloads for parent in Path(name).parents if parent != Path(".")}
                if set(stamp["directories"]) != expected_dirs:
                    raise ValueError("release: empty or unrecorded dataset directory")
                snapshots.append((root, stamp))
                captured = work / "verified" / str(index)
                for name, data in payloads.items():
                    det.write_bytes(captured / name, data, gzip=False)
                manifest = combine.load_dataset_build(loaded, captured)
                dataset = manifest["dataset_iri"]
                if dataset in datasets:
                    if datasets[dataset][0] != payloads:
                        raise ValueError("release: different builds claim one dataset release")
                    continue
                if manifest["slug"] in slugs:
                    raise ValueError("release: a corpus holds one release per dataset slug")
                slugs.add(manifest["slug"])
                if manifest["configuration"] != summary["configuration"]:
                    raise ValueError("release: dataset and corpus configurations differ")
                datasets[dataset] = (payloads, manifest)
            if (not isinstance(combined.datasets, list) or len(set(combined.datasets)) != len(combined.datasets)
                    or set(combined.datasets) != set(datasets)):
                raise ValueError("release: supplied dataset set differs from CombineResult")
            expected_datasets = []
            for dataset, (_, manifest) in sorted(datasets.items()):
                expected_datasets.append((dataset, manifest["slug"], manifest["version"], manifest["build_date"],
                                          manifest["observations"], sum(manifest["quad_counts"].values())))
                for graph in iri.dataset_graphs(manifest["slug"], manifest["version"], cfg=cfg).values():
                    node = ox.NamedNode(graph)
                    if set(store.quads_for_pattern(None, None, None, node)) != set(loaded.quads_for_pattern(None, None, None, node)):
                        raise ValueError("release: combined dataset graph differs from verified build")
            try:
                actual_datasets = [(item["dataset"], item["slug"], item["version"], item["build_date"],
                                    item["observations"], item["quads"]) for item in summary["datasets"]]
            except (KeyError, TypeError) as exc:
                raise ValueError("release: malformed corpus dataset inventory") from exc
            if sorted(actual_datasets) != expected_datasets:
                raise ValueError("release: corpus summary dataset inventory differs from verified builds")
            permitted = set(combined.graphs.values()) | set(summary["vocabulary_graphs"].values())
            permitted.update(q.graph_name.value for q in loaded)
            if set(counts) - permitted:
                raise ValueError("release: store has an unrecorded named graph")

            catalog_graph = iri.corpus_graph("catalog", combined.corpus_version, cfg=cfg)
            builder = GraphBuilder(vocab, cfg=cfg)
            builder.extend(store.quads_for_pattern(None, None, None, ox.NamedNode(catalog_graph)))
            for dataset, (_, manifest) in sorted(datasets.items()):
                catalog.describe_dataset_release(builder, slug=manifest["slug"], version=manifest["version"],
                    graphs={part: graph for part, graph in iri.dataset_graphs(manifest["slug"], manifest["version"], cfg=cfg).items()
                            if graph in counts}, counts=counts, graph=catalog_graph)
            catalog.describe_corpus_release(builder, corpus_version=combined.corpus_version, build_date=build_date,
                datasets=sorted(datasets), shared_graphs={name: graph for name, graph in combined.graphs.items()
                                                        if graph in counts and graph != catalog_graph},
                vocab=vocab, counts={graph: count for graph, count in counts.items() if graph != catalog_graph},
                graph=catalog_graph)
            builder.assert_vocab()
            store.extend(builder.quads)
            # JSON-LD deliberately uses R7b's reviewed-view-only projection.
            dataset_records, attribution = [], ["# Attribution\n\nPrivate local bundle. Rights below are recorded source statements.\n"]
            for dataset, (payloads, manifest) in sorted(datasets.items()):
                slug, version = manifest["slug"], manifest["version"]
                suffix = slug + "/" + iri.segment(version)
                for name, data in payloads.items():
                    if name.startswith("sdp/"):
                        target = "sdp/" + suffix + "/" + name[4:]
                    elif name == "observations.parquet":
                        target = "observations/" + suffix + ".parquet"
                    else:
                        target = "provenance/builds/" + suffix + "/" + name
                    det.write_bytes(bundle / target, data, gzip=False)
                schemaorg.write_dataset_jsonld(store, dataset, bundle / "schemaorg" / (suffix + ".jsonld"))
                rights = _release_rights(loaded, manifest, cfg)
                dataset_records.append({"slug": slug, "version": version, "iri": dataset, **rights,
                    "build_manifest_sha256": det.sha256_bytes(payloads["manifest.json"])})
                attribution.append(f"\n## {slug} — {version}\n\nLicence: {rights['licence'] or 'Not stated.'}\n\n")
                attribution.append(rights["attribution"] + "\n")
            for name, data in corpus_files.items():
                det.write_bytes(bundle / "provenance/combined" / name, data, gzip=False)
            det.write_text(bundle / "ATTRIBUTION.md", "".join(attribution))
            review.write_review_queue(review.review_queue(store), bundle / "review-queue.csv")
            decisions, decisions_stamp = _release_optional(decisions_source)
            decisions = decisions if decisions is not None else det.csv_bytes(review.DECISION_COLUMNS, [])
            det.write_bytes(bundle / "decisions.csv", decisions, gzip=False)
            parsed_decisions = review.load_decisions(bundle / "decisions.csv")
            decision_record = {"path": "decisions.csv", "present": decisions_stamp is not None,
                "sha256": det.sha256_bytes(decisions), "bytes": len(decisions), "rows": len(parsed_decisions),
                "effective": len(review.effective_decisions(parsed_decisions)), "key_scheme": review.KEY_SCHEME,
                "applied": False, "status": "snapshot only; not applied by release"}
            ledger_inputs = _release_ledger(bundle, datasets, ledger_source)
            trig = det.trig_bytes(store, cfg.prefixes)
            det.write_bytes(bundle / "corpus.trig.gz", trig)
            # Turtle uses the same canonical serializer on default-graph triples.
            turtle = [ox.Quad(q.subject, q.predicate, q.object) for q in builder.quads]
            det.write_bytes(bundle / "void.ttl", det.trig_bytes(turtle, cfg.prefixes), gzip=False)
            files = _release_records(bundle)
            det.write_text(bundle / "SHA256SUMS", "".join(f"{item['sha256']}  {item['path']}\n" for item in files))
            files = _release_records(bundle)
            manifest = {"corpus_version": combined.corpus_version, "build_date": build_date,
                "base": cfg.base, "profile_base": cfg.profile_base, "public": False,
                "files": files, "datasets": dataset_records, "excluded": [], "vocab_pins": vocab.pins_dict(),
                "tool_versions": _release_tools(), "review_status_counts": review.status_counts(store),
                "graphs": catalog.graph_triple_counts(store), "review_decisions": decision_record,
                "manifest_hash": "excluded: manifest.json cannot hash itself",
                "checksums": {"path": "SHA256SUMS", "excluded": ["SHA256SUMS", "manifest.json"]},
                "vocabulary_verification": "recorded pins matched to store graph identities, counts and provenance; original vocabulary bytes not supplied or rehashed",
                "publication_ready": False, "scientific_review": "not performed", "graph_view": "full supplied snapshot plus structural catalog; no decisions applied"}
            det.write_json(bundle / "manifest.json", manifest)
            problems = verify_release(bundle)
            if problems:
                raise ValueError("release: staged bundle failed verification: " + "; ".join(problems))
            for root, stamp in snapshots:
                if _release_snapshot(root, capture=False)[1] != stamp:
                    raise ValueError("release: dataset input changed during assembly")
            if (_release_snapshot(corpus_root, store=True, capture=False)[1] != corpus_stamp
                    or _release_store(combined.store_dir)[1] != store_bytes):
                raise ValueError("release: combined input changed during assembly")
            if _release_optional(decisions_source)[1] != decisions_stamp:
                raise ValueError("release: decision ledger changed during assembly")
            for path, stamp in ledger_inputs:
                if _release_optional(path)[1] != stamp:
                    raise ValueError("release: run ledger input changed during assembly")
            with tempfile.TemporaryDirectory(prefix=".salmongraph-release-record-", dir=record_dir.parent) as record_temp:
                staged_record = Path(record_temp) / "record"
                staged_record.mkdir(mode=0o700)
                det.write_bytes(staged_record / "manifest.json", (bundle / "manifest.json").read_bytes(), gzip=False)
                _release_install(bundle, destination, staged_record, record_dir)
    return ReleaseResult(combined.corpus_version, destination, record_dir / "manifest.json", False,
                         files=files, excluded=[])


def _release_path(value) -> Path:
    path = Path(value).absolute()
    if ".." in path.parts:
        raise ValueError("release: parent traversal is unsupported")
    return path


def _release_directory(path: Path, *, create: bool = False) -> int:
    """Anchor the absolute directory chain without traversing a symlink."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _release_absent(path: Path) -> None:
    try:
        parent = _release_directory(path.parent)
    except FileNotFoundError:
        return
    try:
        try:
            os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
        raise FileExistsError(f"release: destination already exists: {path}")
    finally:
        os.close(parent)


def _release_identity(value) -> tuple[int, ...]:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _release_snapshot(root: Path, *, store: bool = False, capture: bool = True):
    """Hash/capture regular inputs, retaining identities for the final recheck.

    Oxigraph's runtime database is checked for unsafe entries and replacements;
    its content is read through Store.read_only, not presented as stable bytes.
    """
    records, identities, directories, payloads = {}, {}, set(), {}

    def walk(descriptor, prefix=""):
        before = _release_identity(os.fstat(descriptor))
        identities[prefix or "/"] = before
        for name in sorted(os.listdir(descriptor)):
            relative = prefix + name
            if not _safe_path(relative):
                raise ValueError("release: unsafe input inventory path")
            entry = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if stat.S_ISDIR(entry.st_mode):
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                try:
                    if _release_identity(os.fstat(child)) != _release_identity(entry):
                        raise ValueError("release: input directory changed while reading")
                    directories.add(relative)
                    walk(child, relative + "/")
                finally:
                    os.close(child)
            elif stat.S_ISREG(entry.st_mode):
                with _open_file(descriptor, (name,)) as handle:
                    first = _release_identity(os.fstat(handle.fileno()))
                    if first != _release_identity(entry):
                        raise ValueError("release: input file changed while reading")
                    identities[relative] = first
                    if not (store and relative.startswith("store/")):
                        digest, chunks = hashlib.sha256(), []
                        for chunk in iter(lambda: handle.read(1 << 20), b""):
                            digest.update(chunk)
                            if capture:
                                chunks.append(chunk)
                        records[relative] = (entry.st_size, digest.hexdigest())
                        if capture:
                            payloads[relative] = b"".join(chunks)
                    if first != _release_identity(os.fstat(handle.fileno())):
                        raise ValueError("release: input file changed while reading")
            else:
                raise ValueError("release: symlink or special input entry is unsupported")
        if before != _release_identity(os.fstat(descriptor)):
            raise ValueError("release: input directory changed while reading")

    try:
        descriptor = _release_directory(root)
        try:
            walk(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise ValueError("release: unsafe or unreadable input directory") from exc
    return payloads, {"files": records, "identities": identities, "directories": sorted(directories)}


def _release_json(data: bytes) -> dict:
    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields,
                            parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("release: malformed input JSON") from exc
    if not isinstance(result, dict):
        raise ValueError("release: input JSON must be an object")
    return result


def _release_summary_files(summary, files):
    from .io import det
    names = {"checks.json", "crosswalk.sssom.tsv", "shared.trig"}
    expected = [{"path": name, "bytes": len(files[name]), "sha256": det.sha256_bytes(files[name])}
                for name in sorted(names) if name in files]
    if (set(files) != names | {"summary.json"} or len(expected) != len(names)
            or summary.get("files") != expected):
        raise ValueError("release: corpus artifact inventory/hash differs from summary")


def _release_store(path):
    import pyoxigraph as ox
    from .io import det
    try:
        source = ox.Store.read_only(str(path))
        snapshot = ox.Store()
        for graph in source.named_graphs():
            if not isinstance(graph, ox.NamedNode):
                raise ValueError("release: blank named graphs are unsupported")
            snapshot.add_graph(graph)
        for quad in source:
            if not isinstance(quad.graph_name, ox.NamedNode):
                raise ValueError("release: only IRI-named source graphs are supported")
            snapshot.add(quad)
        del source
    except (OSError, RuntimeError) as exc:
        raise ValueError("release: cannot read combined store read-only") from exc
    return snapshot, det.nquads_bytes(snapshot)


class _ReleaseVocabulary:
    """Recorded vocabulary facts, never a reconstruction of original raw bytes.

    The established VocabIndex guard and provenance generator are reused;
    no default constructor, source lookup, download or no-op guard is used.
    """

    def __init__(self, store, summary, counts, cfg):
        import copy
        from dataclasses import fields
        from types import SimpleNamespace

        import pyoxigraph as ox

        from . import config
        from .vocab import PSC_DOCUMENT_PATTERNS, VocabIndex, VocabPin

        self.cfg = cfg
        pins, graphs = summary.get("vocabularies"), summary.get("vocabulary_graphs")
        if (not isinstance(pins, dict) or set(pins) != set(config.VOCAB_NAMESPACES)
                or not isinstance(graphs, dict) or set(graphs) != set(pins)):
            raise ValueError("release: complete recorded smn/gcdfo/PSC vocabulary pins are required")
        self._records = copy.deepcopy(pins)
        self.pins, self._declared = {}, {}
        self._owners = sorted(((ns, key) for key, ns in config.VOCAB_NAMESPACES.items()), key=lambda x: (-len(x[0]), x[1]))
        self._excluded = cfg.excluded_subtrees
        self._non_term = {key: tuple(re.compile(p) for p in PSC_DOCUMENT_PATTERNS) if key == "psc" else () for key in pins}
        pin_fields = {field.name for field in fields(VocabPin)} - {"path"}
        provenance_graph = iri.corpus_graph("vocab-pins", summary["corpus_version"], cfg=cfg)
        self._provenance = []
        for key, pin in sorted(pins.items()):
            if (not isinstance(pin, dict) or set(pin) != pin_fields or pin.get("key") != key
                    or pin.get("namespace") != config.VOCAB_NAMESPACES[key]
                    or not _hash(pin.get("sha256")) or type(pin.get("triples")) is not int or pin["triples"] <= 0
                    or any(not isinstance(pin.get(field), str) or not pin[field] for field in ("title", "version_kind"))
                    or any(pin.get(field) is not None and not isinstance(pin[field], str)
                           for field in ("ontology_iri", "url", "version", "version_info", "repository", "version_note"))):
                raise ValueError("release: malformed recorded vocabulary pin")
            graph = iri.vocab_graph(key, pin["sha256"], cfg=cfg)
            if graphs[key] != graph or counts.get(graph) != pin["triples"]:
                raise ValueError("release: vocabulary graph identity/count disagrees with recorded pin")
            self.pins[key] = SimpleNamespace(**pin)
            declared = set()
            for quad in store.quads_for_pattern(None, None, None, ox.NamedNode(graph)):
                if not isinstance(quad.subject, ox.NamedNode):
                    continue
                if (quad.predicate.value == cfg.ns["rdf"] + "type"
                        and quad.subject.value.startswith(pin["namespace"])):
                    declared.add(quad.subject.value)
                elif (quad.predicate.value in (cfg.ns["owl"] + "versionIRI", cfg.ns["owl"] + "priorVersion")
                        and isinstance(quad.object, ox.NamedNode) and quad.object.value.startswith(pin["namespace"])):
                    declared.add(quad.object.value)
            self._declared[key] = frozenset(declared)
            self._provenance.extend(store.quads_for_pattern(ox.NamedNode(graph), None, None, ox.NamedNode(provenance_graph)))
        expected = set(VocabIndex.provenance(self, provenance_graph))
        if set(self._provenance) != expected:
            raise ValueError("release: vocabulary provenance disagrees with recorded summary pins")

    def pins_dict(self):
        import copy
        return copy.deepcopy(self._records)

    def graph_iri(self, key):
        return iri.vocab_graph(key, self._records[key]["sha256"], cfg=self.cfg)

    def provenance(self, graph, *, include_paths=False):
        import pyoxigraph as ox
        if include_paths:
            raise ValueError("release: original vocabulary source paths were not supplied")
        return [ox.Quad(q.subject, q.predicate, q.object, ox.NamedNode(graph)) for q in self._provenance]

    def owner(self, value):
        from .vocab import VocabIndex
        return VocabIndex.owner(self, value)

    def exists(self, value):
        from .vocab import VocabIndex
        return VocabIndex.exists(self, value)

    def is_guarded(self, value):
        from .vocab import VocabIndex
        return VocabIndex.is_guarded(self, value)

    def check(self, values):
        from .vocab import VocabIndex
        return VocabIndex.check(self, values)


def _release_rights(store, manifest, cfg):
    import pyoxigraph as ox
    dataset = ox.NamedNode(manifest["dataset_iri"])
    graph = ox.NamedNode(iri.named_graph(manifest["slug"], manifest["version"], "metadata", cfg=cfg))

    def values(predicate):
        return {q.object for q in store.quads_for_pattern(dataset, ox.NamedNode(cfg.ns["dcterms"] + predicate), None, graph)}

    licences, rights, access = values("license"), values("rights"), values("accessRights")
    if (len(licences) > 1 or any(not isinstance(term, ox.NamedNode) for term in licences)
            or len(rights) != 1 or any(not isinstance(term, ox.Literal) or not term.value for term in rights)
            or len(access) != 1 or any(not isinstance(term, ox.Literal) or term.value not in
                                     ("redistribution confirmed", "redistribution unconfirmed") for term in access)):
        raise ValueError("release: ambiguous or unsupported stated licence/attribution/redistribution")
    return {"licence": next(iter(licences)).value if licences else None,
            "attribution": next(iter(rights)).value,
            "redistribution": next(iter(access)).value.removeprefix("redistribution ")}


def _release_optional(path):
    try:
        parent = _release_directory(path.parent)
    except FileNotFoundError:
        return None, None
    try:
        try:
            with _open_file(parent, (path.name,)) as handle:
                first = _release_identity(os.fstat(handle.fileno()))
                payload = handle.read()
                if first != _release_identity(os.fstat(handle.fileno())):
                    raise ValueError("release: ledger changed while reading")
        except FileNotFoundError:
            return None, None
        except OSError as exc:
            raise ValueError("release: unsafe or unreadable ledger") from exc
    finally:
        os.close(parent)
    return payload, (first, hashlib.sha256(payload).hexdigest())


def _release_ledger(bundle, datasets, ledger_source=None):
    """Select stated run rows, requiring their authoritative per-run records."""
    import csv
    import io
    from . import ledger
    from .io import det

    path = _release_path(ledger_source if ledger_source is not None else ledger.LEDGER_PATH)
    payload, stamp = _release_optional(path)
    inputs = [(path, stamp)]
    chosen = []
    if payload is not None:
        snapshot = bundle.parent / "ledger-source.csv"
        det.write_bytes(snapshot, payload, gzip=False)
        rows = ledger.read_ledger(snapshot)
        cells = list(csv.reader(io.StringIO(payload.decode("utf-8"), newline=""), strict=True))[1:]
        included = {(manifest["slug"], manifest["version"]) for _, manifest in datasets.values()}
        chosen = sorted([(row, values) for row, values in zip(rows, cells)
                         if (row.dataset, row.dataset_version) in included], key=lambda item: (item[0].run_id, item[0].dataset))
    for row, _ in chosen:
        source = ledger.record_path(row.run_id, row.dataset, path.parent)
        data, source_stamp = _release_optional(source)
        if data is None:
            raise ValueError("release: selected run ledger row has no authoritative record")
        inputs.append((source, source_stamp))
        det.write_bytes(bundle / "provenance/runs" / row.run_id / source.name, data, gzip=False)
    if ledger.read_run_records(bundle / "provenance/runs") != [row for row, _ in chosen]:
        raise ValueError("release: selected run ledger rows disagree with authoritative records")
    det.write_csv(bundle / "ledger.csv", ledger.LEDGER_COLUMNS, [values for _, values in chosen])
    return inputs


def _release_records(root):
    from .io import det
    records = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        record = det.file_record(path, root=root)
        if path.suffix == ".gz":
            try:
                with path.open("rb") as handle:
                    if handle.read(2) != b"\x1f\x8b":
                        raise gzip.BadGzipFile("missing gzip header")
                with gzip.open(path, "rb") as handle:
                    record["content_sha256"] = _digest(handle)[0]
            except (OSError, EOFError, zlib.error) as exc:
                raise ValueError("release: copied .gz file has invalid content") from exc
        records.append(record)
    return records


def _release_tools():
    import importlib.metadata
    import sys
    from . import __version__
    return {"salmongraph": __version__, "python": sys.version.split()[0],
            **{name: importlib.metadata.version(name) for name in ("metasalmonpy", "pyoxigraph", "pyshacl", "pyarrow", "duckdb")},
            "zlib": zlib.ZLIB_RUNTIME_VERSION}


def _release_move(source, destination):
    """An atomic directory rename that never replaces even an empty target."""
    import ctypes
    import sys
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        operation, flag = getattr(library, "renameatx_np", None), 4  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        operation, flag = getattr(library, "renameat2", None), 1  # RENAME_NOREPLACE
    else:
        operation, flag = None, 0
    if operation is None:
        raise ValueError("release: atomic no-replace directory rename is unavailable on this platform")
    operation.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    operation.restype = ctypes.c_int
    source_fd = _release_directory(source.parent)
    try:
        destination_fd = _release_directory(destination.parent)
        try:
            if operation(source_fd, os.fsencode(source.name), destination_fd, os.fsencode(destination.name), flag):
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code), str(destination))
        finally:
            os.close(destination_fd)
    finally:
        os.close(source_fd)


def _release_install(bundle, destination, staged_record, record_dir):
    entries = [(bundle, destination), (staged_record, record_dir)]
    identities = {target: (stage.stat().st_dev, stage.stat().st_ino) for stage, target in entries}
    try:
        _release_move(bundle, destination)
        _release_move(staged_record, record_dir)
    except BaseException:
        # Check actual ownership rather than assuming a failed call did not
        # move anything. Never delete or roll back a concurrent writer's path.
        for stage, target in reversed(entries):
            try:
                current = target.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(current.st_mode) and (current.st_dev, current.st_ino) == identities[target]:
                try:
                    _release_move(target, stage)
                except BaseException as exc:
                    raise RuntimeError(f"release: rollback failed; recover the retained directory at {target}") from exc
        raise


def verify_release(path: Path) -> list[str]:
    """Return sorted byte/inventory problems against the supplied local manifest.

    Only the documented ``files`` records are checked, including optional
    uncompressed ``content_sha256`` for ``.gz`` files. This is not manifest
    authentication, RDF validation, rights review or publication approval.
    Symlinks and special files are never opened; unlisted files are problems.
    The caller must keep the directory stable during this offline check.
    """
    try:
        root = os.open(Path(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (OSError, TypeError, ValueError):
        return ["release directory: missing, unreadable or not a regular directory"]
    try:
        try:
            with _open_file(root, ("manifest.json",)) as handle:
                manifest = json.loads(handle.read().decode("utf-8"),
                                      object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
        except (OSError, UnicodeError, ValueError, RecursionError):
            return ["manifest.json: missing, unsafe, unreadable or malformed JSON"]
        if not isinstance(manifest, dict):
            return ["manifest.json: must be a JSON object"]
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            return ["manifest.json: files must be a nonempty list"]

        problems: list[str] = []
        declared: set[str] = set()
        records = []
        for index, item in enumerate(entries):
            if not isinstance(item, dict):
                problems.append(f"files[{index}]: must be an object")
                continue
            name = item.get("path")
            if not _safe_path(name) or name == "manifest.json":
                problems.append(f"files[{index}].path: unsafe, noncanonical or self-referencing path")
                continue
            if name in declared:
                problems.append(f"{name!r}: duplicate manifest path")
                continue
            declared.add(name)
            valid = True
            if type(item.get("bytes")) is not int or item["bytes"] < 0:
                problems.append(f"{name!r}: bytes must be a nonnegative integer")
                valid = False
            if not _hash(item.get("sha256")):
                problems.append(f"{name!r}: sha256 must be 64 lowercase hexadecimal characters")
                valid = False
            if "content_sha256" in item:
                if not _hash(item["content_sha256"]):
                    problems.append(f"{name!r}: content_sha256 must be 64 lowercase hexadecimal characters")
                    valid = False
                if not name.endswith(".gz"):
                    problems.append(f"{name!r}: content_sha256 is only defined for .gz files")
                    valid = False
            if valid:
                records.append(item)

        actual: set[str] = set()
        try:
            _inventory(root, (), actual, problems)
        except RecursionError:
            problems.append("release directory: inventory nesting is too deep")
        for name in sorted(actual - declared - {"manifest.json"}):
            problems.append(f"{name!r}: file is not listed in manifest")
        for item in sorted(records, key=lambda record: record["path"]):
            name = item["path"]
            try:
                with _open_file(root, tuple(name.split("/"))) as handle:
                    digest, size = _digest(handle)
                    if size != item["bytes"]:
                        problems.append(f"{name!r}: byte size mismatch (expected {item['bytes']}, found {size})")
                    if digest != item["sha256"]:
                        problems.append(f"{name!r}: sha256 mismatch")
                    if "content_sha256" in item:
                        handle.seek(0)
                        try:
                            # GzipFile accepts zero members as empty content;
                            # a .gz content claim requires an actual header.
                            if handle.read(2) != b"\x1f\x8b":
                                raise gzip.BadGzipFile("missing gzip header")
                            handle.seek(0)
                            with gzip.GzipFile(fileobj=handle, mode="rb") as content:
                                content_digest, _ = _digest(content)
                        except (OSError, EOFError, zlib.error):
                            problems.append(f"{name!r}: invalid or truncated gzip content")
                        else:
                            if content_digest != item["content_sha256"]:
                                problems.append(f"{name!r}: content_sha256 mismatch")
            except OSError:
                problems.append(f"{name!r}: missing, unreadable or not a safe regular file")
        return sorted(set(problems))
    finally:
        os.close(root)


def _safe_path(value: object) -> bool:
    """Portable, canonical relative paths, without normalizing unsafe input."""
    if not isinstance(value, str) or not value or re.search(r"[\x00-\x1f\x7f\\:]", value):
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return all(part not in ("", ".", "..") for part in value.split("/"))


def _hash(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonstandard JSON constant")


def _open_file(root: int, parts: tuple[str, ...]):
    """Walk directory descriptors without following any manifest path link."""
    parent = os.dup(root)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise OSError("not a regular file")
            return os.fdopen(descriptor, "rb")
        except BaseException:
            os.close(descriptor)
            raise
    finally:
        os.close(parent)


def _inventory(directory: int, prefix: tuple[str, ...], files: set[str], problems: list[str]) -> None:
    """Inspect the complete inventory without traversing symlink directories."""
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        problems.append(f"{'/'.join(prefix) or '.'!r}: directory is unreadable")
        return
    for name in names:
        relative = "/".join((*prefix, name))
        try:
            mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
            if stat.S_ISLNK(mode):
                problems.append(f"{relative!r}: symlink is not allowed")
            elif stat.S_ISDIR(mode):
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                try:
                    _inventory(child, (*prefix, name), files, problems)
                finally:
                    os.close(child)
            elif stat.S_ISREG(mode):
                files.add(relative)
            else:
                problems.append(f"{relative!r}: not a regular file")
        except OSError:
            problems.append(f"{relative!r}: inventory entry is unreadable or unsafe")


def _digest(handle) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size
