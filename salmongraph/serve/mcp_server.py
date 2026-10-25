"""Local read-only MCP inspection over a corpus store (ADR-0001 D8).

``build_server`` constructs MCP 2.x tools but never starts a transport.
The registered tools are ``describe``, ``datasets``, ``review_queue`` and
``sparql``. Results label their actual reviewed/full view. Inspection
limits bound returned entries, not total processing or nested metadata size;
SPARQL delegates to the existing SELECT/ASK adapter without an added row cap.
No SQL tool, ledger application, credential use or inferred acceptance exists.
``main`` runs these tools through the installed SDK stdio lifecycle only.
HTTP transports and SQL remain unsupported.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

__all__ = ["TOOLS", "build_server", "main"]

TOOLS = ("sparql", "describe", "datasets", "review_queue")


def build_server(store_dir: Path, parquet_dir: Path, *, name: str = "salmon-corpus") -> Any:
    """Construct local inspection tools without starting a transport.

    Uses the installed MCP 2.x ``MCPServer`` (formerly FastMCP). Each call
    opens an existing, stable corpus store read-only; callers must not write
    that store concurrently. ``describe`` and ``datasets`` default to the
    existing reviewed view. ``review_queue`` inspects full pending records,
    and ``sparql`` delegates to the accepted offline SELECT/ASK adapter.
    No decisions are applied. SQL remains unsupported;
    ``parquet_dir`` is retained for signature compatibility and never read.

    Results are dictionaries with their actual ``view``. Inspection limits
    are nonnegative integers, at most 1000 (default 50). They count quads for
    describe, dataset entries for datasets, and pending rows for the queue;
    ``total``, ``returned`` and ``truncated`` describe that exact scope.
    RDF subject/predicate/object fields use lossless N-Triples term text;
    graphs and review targets use their stated IRIs. An empty ``review``
    list means no recorded mark, never an inferred acceptance.
    Async wrappers keep native Oxigraph work on the calling loop's thread
    instead of MCP's worker threads; they do not start a transport.
    """
    from dataclasses import asdict

    import pyoxigraph as ox
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations
    from pydantic import Field

    from .. import catalog, config, iri as corpus_iri, provenance, review
    from ..graph import RDF_REIFIES
    from ..io import det
    from .sparql_server import query as local_query

    try:
        path = Path(store_dir)
    except (TypeError, ValueError) as exc:
        raise ValueError("MCP: store_dir must be an existing store directory") from exc
    if not path.is_dir():
        raise ValueError("MCP: store_dir must be an existing store directory")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("MCP: name must be a nonempty string")

    server = MCPServer(name=name)
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                  idempotent_hint=True, open_world_hint=False)

    def inspect_view(view):
        if view not in review.VIEWS:
            raise ValueError(f"view must be one of {review.VIEWS}, got {view!r}")
        try:
            source = ox.Store.read_only(str(path))
        except (OSError, RuntimeError) as exc:
            raise ValueError("MCP: could not open an existing read-only Oxigraph store") from exc
        try:
            selected = review.view_store(source, view)
            # Preserve explicitly empty named graphs when counting this view.
            for graph in source.named_graphs():
                selected.add_graph(graph)
        finally:
            del source
        counts = catalog.graph_triple_counts(selected)
        quads = det.sorted_quads(selected)
        review.status_counts(quads)  # Refuse malformed/foreign marks in full too.
        status_predicate = provenance.terms().review_status
        statuses = {q.subject: provenance.token_of(q.object.value) for q in quads
                    if q.predicate.value == status_predicate}
        reifiers = {}
        for q in quads:
            if (q.predicate.value == RDF_REIFIES and isinstance(q.object, ox.Triple)
                    and q.subject in statuses):
                reifiers.setdefault(q.object, set()).add(q.subject)

        def row(q):
            targets = set(reifiers.get(ox.Triple(q.subject, q.predicate, q.object), ()))
            if q.subject in statuses:
                targets.add(q.subject)
            return {"subject": det.term_key(q.subject), "predicate": det.term_key(q.predicate),
                    "object": det.term_key(q.object), "graph": q.graph_name.value,
                    "review": [{"target": target.value, "status": statuses[target]}
                               for target in sorted(targets, key=lambda node: node.value)]}

        return quads, counts, row

    def bounded(view, key, rows, limit):
        # Also guard direct invocation; MCP validates strict integer inputs.
        if type(limit) is not int or not 0 <= limit <= 1000:
            raise ValueError("MCP: limit must be an integer between 0 and 1000")
        return {"view": view, "limit": limit, "total": len(rows),
                "returned": min(limit, len(rows)), "truncated": len(rows) > limit,
                key: rows[:limit]}

    def mentions(term, node):
        return term == node or (isinstance(term, ox.Triple)
                                and any(mentions(part, node) for part in term))

    @server.tool(annotations=annotations)
    async def describe(iri: str, view: str = "reviewed",
                       limit: int = Field(default=50, strict=True, ge=0, le=1000)) -> dict[str, Any]:
        """Inspect direct occurrences of an absolute IRI, including RDF triple terms.

        Includes subject, predicate, object and graph occurrences without
        following links or fetching the IRI. Pending content is filtered by
        the existing reviewed view; full is an explicit inspection option.
        """
        node = ox.NamedNode(iri)
        quads, _, row = inspect_view(view)
        rows = [row(q) for q in quads if any(mentions(term, node) for term in q)]
        parsed = corpus_iri.parse(iri)
        return {"iri": iri, "parsed": asdict(parsed) if parsed else None,
                **bounded(view, "quads", rows, limit)}

    @server.tool(annotations=annotations)
    async def datasets(view: str = "reviewed",
                       limit: int = Field(default=50, strict=True, ge=0, le=1000)) -> dict[str, Any]:
        """Inspect explicitly typed DCAT datasets and their stated VoID subsets.

        Direct metadata quads preserve versions, licences and other stated
        values without guessing missing fields. Corpus releases also appear
        if explicitly typed dcat:Dataset. A subset's ``triples`` is the actual
        count in the selected view, omitted if the graph is absent. Its
        ``quads`` preserve separately stated counts and other subset metadata.
        Subsets may be datasets or graphs; membership alone does not tell us.
        The limit counts datasets, not their metadata quads.
        """
        quads, counts, row = inspect_view(view)
        ns = config.current().ns
        rdf_type, dataset_type = ox.NamedNode(ns["rdf"] + "type"), ox.NamedNode(ns["dcat"] + "Dataset")
        subset = ox.NamedNode(ns["void"] + "subset")
        subjects = sorted({q.subject for q in quads
                           if q.predicate == rdf_type and q.object == dataset_type}, key=str)
        rows = []
        for subject in subjects:
            if not isinstance(subject, ox.NamedNode):
                raise ValueError("MCP: catalog datasets must have stated IRIs")
            metadata = [q for q in quads if q.subject == subject]
            members = {q.object for q in metadata if q.predicate == subset}
            if any(not isinstance(member, ox.NamedNode) for member in members):
                raise ValueError("MCP: catalog subsets must have stated IRIs")
            subsets = []
            for member in sorted(members, key=str):
                entry = {"iri": member.value,
                         "quads": [row(q) for q in quads if q.subject == member]}
                if member.value in counts:
                    entry["triples"] = counts[member.value]
                subsets.append(entry)
            parsed = corpus_iri.parse(subject.value)
            rows.append({"iri": subject.value, "parsed": asdict(parsed) if parsed else None,
                         "quads": [row(q) for q in metadata], "subsets": subsets})
        return bounded(view, "datasets", rows, limit)

    @server.tool(annotations=annotations)
    async def review_queue(limit: int = Field(default=50, strict=True, ge=0, le=1000)) -> dict[str, Any]:
        """Pending rows from the full store, in the canonical critical-first order.

        Delegates evidence, effective criticality and queue eligibility to
        review.review_queue; it never generates or applies a decision.
        """
        quads, _, _ = inspect_view("full")
        return bounded("full", "items", [asdict(item) for item in review.review_queue(quads)], limit)

    @server.tool(annotations=annotations)
    async def sparql(query: str, view: str = "reviewed") -> dict[str, Any]:
        """Run the existing offline SELECT/ASK adapter and label its actual view.

        Native SPARQL JSON is unchanged inside result; no row status is
        inferred. Query recorded review marks explicitly when needed.
        """
        return {"view": view, "result": local_query(path, query, view=view)}

    return server


def main(argv: list[str] | None = None) -> int:
    """Run the existing tools with the SDK's stdio lifecycle, without a listener.

    Usage: ``python -m salmongraph.serve.mcp_server STORE_DIR PARQUET_DIR``.
    STORE_DIR must be an existing stable store directory; tools retain their
    existing read-only/view checks. PARQUET_DIR is required for the existing
    interface but unused. Only the SDK writes protocol stdout. Help, usage
    and startup/runtime diagnostics use stderr. Returns 0 on normal EOF/help,
    2 for usage errors, 1 for failures, or 130 for KeyboardInterrupt.
    """
    import argparse
    from contextlib import redirect_stdout
    import sys

    parser = argparse.ArgumentParser(prog="python -m salmongraph.serve.mcp_server", allow_abbrev=False,
                                     description="Serve local read-only MCP tools over stdio only.")
    parser.add_argument("store_dir", type=Path, metavar="STORE_DIR",
                        help="Existing stable Oxigraph store; concurrent writers are unsupported.")
    parser.add_argument("parquet_dir", type=Path, metavar="PARQUET_DIR",
                        help="Required compatibility argument; not read while SQL is unsupported.")
    try:
        # Parse/build before the SDK claims stdout. Keep even help and any
        # construction diagnostics off the protocol stream; do not redirect
        # the SDK lifecycle, which owns the actual stdin/stdout descriptors.
        with redirect_stdout(sys.stderr):
            try:
                args = parser.parse_args(argv)
            except SystemExit as exc:
                return int(exc.code)
            server = build_server(args.store_dir, args.parquet_dir)
        server.run(transport="stdio")
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"{parser.prog}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
