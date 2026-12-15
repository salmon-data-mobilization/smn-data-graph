# Active graph and workbench entrypoints

`smn-data-graph` is the project documentation hub and graph engine. The
[roadmap](WORKBENCH-ROADMAP.md) is the one task table; the
[repository map](CONNECTED-REPOSITORIES.md) records code locations and boundaries.
Both are local candidate documentation until a separately approved remote write.
Use the [shared glossary](../GLOSSARY.md) for domain terms and the
[existing ADR](adr/0001-corpus-architecture.md) for decision history.

Before designing, splitting, implementing or reviewing a workbench change, read
[the project engineering flow](agents/engineering-flow.md). Include it in worker
assignments and the Standards review input.

## What to edit

| Responsibility | Owning path | Boundary |
| --- | --- | --- |
| Workbench priorities, task ownership and release evidence | `docs/WORKBENCH-ROADMAP.md` | Root coordinates execution; Brett owns priorities and material decisions. |
| Repository responsibilities, local/remote state and dependencies | `docs/CONNECTED-REPOSITORIES.md` | Snapshot; inspect live state before editing or releasing. |
| Python API status and contracts | `salmongraph/INTERFACES.md` | Partial/stub status is explicit; documentation is not a completed service. |
| Dataset specification and build | `salmongraph/spec.py`, `executor.py` | Existing source/rights/review constraints apply; do not rebuild completed frozen sources for status checks. |
| Reviewed graph admission and combination | `salmongraph/combine.py` | Explicitly pinned legacy/current admission is distinct from full current-format `combine()`. |
| Human decisions and graph views | `salmongraph/review.py` | Existing decision ledger and reviewed views; mapping acceptance does not grant every analytical operation. |
| Structural graph catalogue | `salmongraph/catalog.py` | Counts and structural dataset/corpus descriptions; supplied provenance is explicit, not original-source verification. |
| Release integrity | `salmongraph/release.py` | Private current-format assembly, source-preserving exports and supplied-manifest checks; public mode is refused. |
| Serving/publication | `salmongraph/serve/`, `salmongraph/publish/` | Local SELECT/ASK, MCP tools with stdio startup, stated metadata and private KNB review plans. HTTP startup, release-wide KNB and Zenodo remain unsupported. |
| Frontend and package bridge | `smn-data-gpt-app/docs/entrypoints.md` in the connected app repo | Next.js/Vercel, persistence/auth and pinned MetaSalmonPy; bounded local fictional package adapter, no hosted graph service. |
| Local research skills | `smn-sci-plgn/docs/entrypoints.md` in the connected plugin repo | Local project export inspection and package adapters; plugin adapters remain separate from the local app tracer. |

## Local commands

Use this graph checkout’s isolated `.venv/bin/python` with `-m salmongraph verify-release PATH`
or `-m salmongraph query STORE --query-file FILE --view reviewed`. These delegate
the existing local functions; they start no network service.

## Bounded verification

From this graph checkout, using the existing locked Python runtime:

```sh
SALMONGRAPH_OFFLINE=1 /Users/brettjohnson/code/smn-data-graph/.cache/coordination-runtimes/0112ecd-sdk943/bin/python -B -m pytest -q -p no:cacheprovider tests/test_catalog_local.py tests/test_release_integrity_local.py tests/test_foundation.py::test_stub_functions_raise_not_implemented tests/test_foundation.py::test_interfaces_md_lists_every_public_name
```

The initial helper run passed **101 checks** (33 catalog, 60 release,
8 foundation/interface). That historical receipt verifies the initial helper delta. Later features have
separate integration receipts linked from the roadmap; overlapping counts are
not summed. These do not prove a full platform, source rebuild or scientific result. Preserve that evidence;
rerun only for a relevant change or unresolved failure. Exact hashes and JUnit
are in the graph primary checkout's local
`runs/20261024T0300Z-codex-coordination/structural-integrity-integration-20261024.json`.

The earlier [baseline audit](../scripts/README.md) is a separate regression aid
for a frozen legacy artifact. It is not the current workbench startup command.
Source packaging uses genuine MetaSalmonPy through its existing callers; this
repository does not introduce a competing package engine.

## MCP stdio startup

With the same pinned runtime, run
`python -m salmongraph.serve.mcp_server STORE_DIR PARQUET_DIR` for the existing
four read-only tools over stdio. The SDK owns protocol framing and lifecycle;
there is no HTTP listener. `PARQUET_DIR` is a required compatibility argument
but remains unused. Help/usage/diagnostics use stderr. Store format and review
errors remain tool-time checks; a directory check is not dataset validation.

## Current local SDK adoption

The current local branch uses exact SDK `3f5320abcc9cba653cee4bd78bae4c580d3b8477`
from the local Git source recorded in `pyproject.toml` and `uv.lock`. The existing
943 runtime above is historical verification evidence; it is not this branch's
KNB runtime. Use `.venv/bin/python` from this graph checkout. The retained local
SDK repository is required for source verification. Setup reproduction is
`uv sync --locked --link-mode copy`; this remains a machine-local dependency,
not an upstream release. Full graph acceptance and bounded omissions are recorded
in roadmap R11c and `knb-local-adoption-20261025/graph-combined.xml`.

## Local same-package tracer

`scripts/workbench_tracer.py` is the fixed isolated process launcher used by the
app. `salmongraph/workbench.py` owns the bounded fictional request/result contract;
`executor.build_dataset_from_package` shares normal artifact assembly while
reading the exact supplied SDP files without rewriting them. The saved recipe is
`recipes/synthetic-ocean-tracer-v1.yaml` under `salmongraph/`.

The process uses genuine installed SDK3f, cached reviewed vocabularies, an empty
per-run review ledger, native graph admission, reviewed queries and private
release integrity verification. It returns one bounded JSON result and ZIP.
The app owns cancellation/deadline handling and final temporary-envelope cleanup.
No durable store, arbitrary user query, biological observation, identity bridge
or public release is added. Package creation remains owned by the app's genuine
SDK943 path. Browser acceptance and the full graph suite are recorded in R13.
