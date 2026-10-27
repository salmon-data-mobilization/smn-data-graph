# Local connected-discovery entrypoint

`salmongraph.discovery.discover` is the first graph-owned D04 query slice. It
opens an existing, admitted, access-appropriate Oxigraph store read-only. The
existing global review module validates and materializes a reviewed view, then
fixed indexed RDF patterns find connected datasets and load their proof context.
It never admits, rewrites or publishes data. The caller must enforce current
permissions and bind the project's dataset IRIs. There is no HTTP endpoint or app
binding.

```python
from salmongraph.discovery import discover

result = discover(
    store_dir,
    project_datasets=["https://example.test/fictional/project/dataset"],
    families=("measurement", "procedure", "population"),
    graphs=None,                 # Or an explicit sequence of named-graph IRIs.
    include_pending=False,       # Explicit opt-in adds separately labelled paths.
    limit=50,                    # Integer 1..100.
)
```

All IRIs in the example are fictional. Caller strings are validated as absolute
IRIs; they are never interpreted as query text, labels, CURIEs or remote
endpoints. No arbitrary SPARQL or network operation is accepted. The queries use
PyOxigraph's local `quads_for_pattern` indexes over one captured reviewed view;
they do not request or deserialize the whole store as SPARQL JSON.

The supported exact-IRI paths use existing graph slots:

- Measurement: a DCAT dataset's explicit `dcterms:hasPart` table, CSVW schema and
  column, then the column's `qb:concept` IRI.
- Procedure: that column or a QB observation belonging to the dataset or an
  explicit subdataset, then `sosa:usedProcedure`.
- Population identity: `sosa:hasFeatureOfInterest` or an explicitly typed QB
  dimension/attribute predicate on an observation, whose IRI target is explicitly
  typed as an existing SMN Population, Deme or Stock, or GCDFO ConservationUnit or
  StockManagementUnit. The exact recorded types are returned; these categories
  are not made equivalent. Labels, arbitrary IRI dimensions and inferred types
  do not qualify a target.

Discovery starts from the supplied project's actual dataset membership and
semantic facts, finds incoming exact-IRI matches, and follows inverse structural
membership to **other** datasets. It loads every returned endpoint's outgoing
context, all reifiers for the exact SPOs, their provenance/evidence resources and
the dataset source/version context. Membership is a deterministic witness, not
an exhaustive enumeration of every route. Missing versions or evidence remain
empty. A one-extra-path check implements `has_more`; proof-row expansion does not
consume that result limit or cut a reifier's marks in half.

The existing review module determines effective pending status from the complete
**original** store, before the reviewed view can strip a pending node's content.
Graph display filters cannot remove criticality-floor axioms, whole-node review
context or actual human review records from that determination. Graph filters
still constrain every structural and semantic assertion used for path
eligibility, including explicit population types; supporting review/provenance
context may come from other graphs. All original and reviewed reads share one
read-only source/view lifetime, with no ledger application or write.

Authority is reported separately as `source_stated`, `human_accepted`,
`agent_accepted`, `awaiting_review` or `unmarked`, based on actual marks/reifiers.
An unmarked live assertion is not called human-approved or source-stated merely
because it appears in the reviewed view. Recorded `agentAccepted` remains
visible when the existing criticality floor makes it pending in effect. Pending
reifiers are discoverable only with `include_pending=True`, separately labelled
`path_state="awaiting_review"` with unasserted endpoint flags. This function never
asserts their triples or changes review decisions.

## Resource contract

The previous 50,000-quad **whole-store** serialization barrier is removed. A
store larger than that can return real matches when its targeted discovery
work fits these separate bounds:

- `scan_limit` / `MAX_SCAN_QUADS`: at most 50,000 distinct quads visited by the
  targeted indexed reads, including hits later excluded by a graph filter.
- `read_pattern_limit` / `MAX_READ_PATTERNS`: at most 10,000 targeted index
  patterns. This also bounds repeated lookups that revisit the same quads.
- `limit`: 1..100 returned distinct paths; one further path checks `has_more`.

The response reports `scanned_quads`, `read_pattern_count`, `evidence_quads`,
`reviewed_quads`, `pending_targets` and `query_status`. If either targeted budget
is exhausted, `query_status="partial_evidence_refused"`, `scan_truncated=True`,
`has_more=True` and `partial_reason` identify the limit. No paths or partial proof
are returned; this is not an empty-match result. Unknown store/review errors
propagate without a full-view or catalogue fallback.

**Global review remains O(total store) time and memory.** Existing
`review.review_queue` and `review.view_store` still inspect/materialize the
complete source, and building the effective pending index is global work. The
targeted limits do not bound those allocations, PyOxigraph's native memory,
wall-clock time or concurrent caller count. The response explicitly states
`review_materialization="global_O(total_store)"`. This is a practical correction
to targeted result/evidence loading, not an indexed/lazy review implementation
or a production scale guarantee.

The focused synthetic measurement compares the same discovery facts in 127-quad
and 50,147-quad admitted stores (50,020 unrelated labels added). Both returned
nine paths with 88 targeted distinct quad reads, 85 proof quads and 255 indexed
patterns. The recorded whole-call Python allocation peak grew from about 0.4 MB
to 116 MB because global review remains; native memory was not measured. Timing
and exact receipts are retained in the local coordination run's
`destination-design/d04-query-scale/` artifacts. These numbers describe that
fixture/runtime only.

This does **not** complete D04: interactive graph/list controls, fresh server
permission bindings, reviewed scoped-mapping paths and app wiring remain
separate. Every result means exact-IRI discovery only, not scientific
compatibility, interchangeability, measured exposure, survival evidence or
publication approval. Existing graph representation, legacy admission, review
writer, held candidate and ontology policy are unchanged.

The focused test seam is `tests/test_discovery_local.py`: actual disposable
on-disk stores, fictional source data, existing review application/view rules,
real local indexes, network-denial checks and complete source-byte/mtime
preservation. It covers all three families, pending and human authority,
cross-graph criticality and review proof, exact names/identities, limit+1,
complete-evidence refusal, separate pattern limits and the larger admitted store.
