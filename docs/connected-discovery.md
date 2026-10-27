# Local connected-discovery entrypoint

`salmongraph.discovery.discover` is the first graph-owned D04 query slice. It
reads an existing, admitted, access-appropriate local Oxigraph store through
`serve.sparql_server.query(..., view="reviewed")`; it never admits, rewrites or
publishes data. The caller must enforce current permissions and bind the current
project's dataset IRIs before calling it. There is no HTTP endpoint or app binding.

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
IRIs, not interpreted as SPARQL, labels, CURIEs or remote endpoints. The generated
query is fixed and local; the existing parser refuses network-capable SPARQL.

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

Each path connects a supplied project dataset to an **other** dataset. It returns
the shared IRI and family, both endpoint assertions, a structural membership
witness, actual named graphs and reifiers, available evidence, source/version,
unit and scope facts. Membership is a deterministic witness, not an exhaustive
enumeration of every route. Missing versions or evidence remain empty.

The existing review module determines effective pending status. Authority is
reported separately as `source_stated`, `human_accepted`, `agent_accepted`,
`awaiting_review` or `unmarked`, based on actual marks/reifiers. An unmarked live
assertion is not called human-approved or source-stated merely because it appears
in the reviewed view. Recorded `agentAccepted` remains visible when the existing
criticality floor makes it pending in effect. Pending reifiers are visible only
with `include_pending=True`, with `path_state="awaiting_review"` and unasserted
endpoint flags. This function never changes their triples or review decisions.

`has_more` uses one extra result beyond `limit`. The response also names the fixed
50,000-quad scan cap, count and `scan_truncated` state. A truncated evidence scan
returns no semantic paths and `has_more=True`; it is not an empty-match claim.
Unknown store/review errors propagate without a full-view or catalogue fallback.
Every result means exact-IRI discovery only, not scientific compatibility,
interchangeability, measured exposure, survival evidence or publication approval.

This does **not** complete D04: interactive graph/list controls, server permission
bindings, reviewed scoped-mapping paths, broader performance work and app wiring
remain separate. It changes no existing graph representation, legacy admission,
review writer, held candidate or ontology policy. The focused test seam is
`tests/test_discovery_local.py`: an actual disposable on-disk store, fictional
source data, existing review application/view rules and the real local query
engine, with network-denial checks and source-byte/mtime preservation.
