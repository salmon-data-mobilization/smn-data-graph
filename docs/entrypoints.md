# Cohort evidence slice

Run from the repository root. Use a fresh output directory under ignored `.cache/`. The example contains only invented numbers and check results. It returns one trend candidate: a reported zero.

```sh
uv venv --python 3.13 .cache/cohort-env
uv pip install --python .cache/cohort-env/bin/python 'duckdb==2.0.0' './python[test]'
.cache/cohort-env/bin/python -m cohort.slice build tests/fixtures/cohort .cache/cohort-example --dataset fictional-d1 --receipt tests/fixtures/cohort/receipt.json
.cache/cohort-env/bin/python -m cohort.slice candidates .cache/cohort-example --use trend
.cache/cohort-env/bin/python -m pytest -q tests
```

[The adapter](../cohort/slice.py) consumes the existing D1 `observations.csv` and `manifest.json`. For a local Chilko integration, set `COHORT_D1_FIXTURE` to the existing export directory and run the tests. No private input path, raw table, receipt or generated output belongs in Git. The adapter verifies the export hash against its manifest; it does not re-extract raw sources, compute calendar conversions, or establish the trustworthiness of a manifest. For SDPs with declared observation structures the projection belongs to `metasalmonpy.extract_sdp_observations`; direct SDP input is **not implemented** here.

| Output | Grain and use |
|---|---|
| `cohort.parquet` | One source cell, including missing cells. Stock, brood and event years, age basis, stage, estimand, unit, version, exact decimal and source precision remain available. No inferred stock equivalence, age total or uncertainty. |
| `evidence_use.parquet` | One cell × blind-loop use (`trend`, `stock_recruit` for the spawner S, `regional_sum`). Joins to the first table by `obs_iri`. Checks retain reference hashes, locators and outcomes. |
| `discovery.nq` | Read back both Parquets; emit the same cell identifiers, source links and scoped evidence states in a named graph. No numbers, equivalence or review decisions are asserted. |
| `manifest.json` | Local diagnostic scope, input manifest and optional receipt digests, row count and output hashes. Not a signature or permission to publish. |

**Input evidence.** The optional [fictional receipt](../tests/fixtures/cohort/receipt.json) shows the interface. Its producer must be trusted to verify the cited check and scope it to that use and exact source cell. The adapter validates bindings, not scientific truth. It does not rerun the blind loop or turn an aggregate comparison into evidence about a contributing cell. Conflicts yield `contested`; an open question blocks positive status; missing values, unresolved checks or absent support yield `unsupported`. Otherwise G2 reproduction, G5 stability and G4 citation resolution yield `reproduced`, `stable` and `quote-verified`, in that order. Raw check outcomes remain visible.

**Selection.** `candidates` requires one explicit use and takes only reproduced, nonmissing cells with no holds or unassessed inputs. It checks the Parquet hashes before reading. The `holds` map carries known hold IDs per digest: `[]` means explicitly assessed with no recorded holds; an absent entry means unassessed. In the absence of finer dependency records every cell inherits all D1 manifest inputs, plus the check references for its use. A missing receipt selects nothing. This is a local evidence filter, not an access-control system, model-input builder or public exporter.

**Existing paths.** `python/src/salmongraph` supplies the IRI layout, graph builder, deterministic output and separate D6 review contract ([library entrypoint](../python/README.md)). The older dataset executor on `sg/integration-codex` writes reviewed-semantics observation Parquet for dataset specs; it omits missing values and is not this cohort table. The blind-loop branch owns check execution and calendar arithmetic. Neither branch is merged or copied here. The legacy NuSEDS pipeline is unchanged.