# Cohort evidence slice

Run from the repository root. Use a fresh output directory under ignored `.cache/`. The example contains only invented numbers and check results. The tests expect one trend candidate from it: a reported zero.

**Known fault (2026-12-22):** the `build` line stops with `FileNotFoundError`, because the example has no `evidence.jsonl`. The tests in the last line pass: they run the same example with its hash allowed.

```sh
uv venv --python 3.13 .cache/cohort-env
uv pip install --python .cache/cohort-env/bin/python 'duckdb==2.0.0' './python[test]' 'netCDF4==1.7.5.1.post1' 'metasalmonpy @ https://github.com/salmon-data-mobilization/metasalmonpy/archive/fcc9a9ee13e72ae1fa73ebd9da6baff6f2710e34.tar.gz'
example=tests/fixtures/cohort
receipt_pin=4a1b394e7a9112b54aab5eeb3d973602740e5843982c8f7630bb607f54c66ddb
rights_pin=845d44cf2157433adac9e1dd0fa8b651b56c9e1536993de95650f01993a02028
.cache/cohort-env/bin/python -m cohort.slice build "$example" .cache/cohort-example --dataset fictional-d1 --receipt "$example/receipt.json" --receipt-pin "$receipt_pin" --rights "$example/rights.json" --rights-pin "$rights_pin"
manifest_pin=$(shasum -a 256 .cache/cohort-example/manifest.json | cut -d' ' -f1)
.cache/cohort-env/bin/python -m cohort.slice candidates .cache/cohort-example --use trend --receipt-pin "$receipt_pin" --rights-pin "$rights_pin" --manifest-pin "$manifest_pin"
.cache/cohort-env/bin/python -m pytest -q tests
```

The [Cohort slice workflow](../.github/workflows/cohort.yml) runs these tests on every pull request.

[The D1 adapter](../cohort/slice.py) consumes `observations.csv` and `manifest.json`. For a local Chilko integration, set `COHORT_D1_FIXTURE` to the existing export directory and run the tests. No private path, row, receipt or generated output belongs in Git. The adapter verifies the export hash against its manifest; it does not re-extract raw sources or compute calendar conversions.

| Output | Grain and use |
|---|---|
| `cohort.parquet` | One source cell, including missing cells. Stock, brood and event years, age basis, stage, estimand, unit, version, exact decimal and source precision remain available. No inferred stock equivalence, age total or uncertainty. |
| `evidence_use.parquet` | One cell × blind-loop use (`trend`, `stock_recruit` for the spawner S, `regional_sum`). Joins to the first table by `obs_iri`. Checks retain reference hashes, locators and outcomes. |
| `discovery.nq` | Read back both Parquets; emit the same cell identifiers, source links and scoped evidence states in a named graph. No numbers, equivalence or review decisions are asserted. |
| `manifest.json` | Local diagnostic scope, input manifest and optional receipt digests, row count and output hashes. Not a signature or permission to publish. |

**Input evidence.** The optional [fictional receipt](../tests/fixtures/cohort/receipt.json) shows the interface. Its producer must be trusted to verify the cited check and scope it to that use and exact source cell. The adapter validates bindings, not scientific truth. It does not rerun the blind loop or turn an aggregate comparison into evidence about a contributing cell. Conflicts yield `contested`; an open question blocks positive status; missing values, unresolved checks or absent support yield `unsupported`. Otherwise G2 reproduction, G5 stability and G4 citation resolution yield `reproduced`, `stable` and `quote-verified`, in that order. Raw check outcomes remain visible.

**Selection.** Only reproduced, nonmissing cells with a named use and no held or unassessed inputs qualify. Evidence cannot clear a hold. Supply a separately trusted rights decision with `holds` by input digest: `[]` means assessed with no recorded hold; absent means unassessed. Each cell inherits all D1 manifest inputs and the check references for its use. Pins for both documents are over canonical `salmongraph.io.det.json_bytes`. Obtain current pins from the respective authorities, not from the input bundle. Retain the output manifest digest at trusted build time. To read, supply all three pins; absent pins give no candidates, mismatches are refused. Rebuild if the rights decision changes. Hashes bind bytes; they do not authenticate the issuer, authorize a model, check revocation online, or permit public release. Use immutable, access-controlled local inputs/outputs. Version 1 bundles lack independent rights provenance and must be rebuilt.

**Existing paths.** `python/src/salmongraph` supplies the IRI layout, graph builder, deterministic output and separate D6 review contract ([library entrypoint](../python/README.md)). The source-intake executor used by [the intake replay](../specs/source-intake/README.md) lives at public commit `b11d3bc` (tag `archive/codex/ohlberger-pws-intake`), not on `main`; it writes package and graph outputs, not this cohort table. The blind-loop branch owns check execution. Neither branch is merged or copied here. The legacy NuSEDS pipeline is unchanged.

## Direct SDP input

With the official MetaSalmonPy 0.6.1 installed (the [CI workflow](../.github/workflows/cohort.yml) pins its commit), run `python -m cohort.slice sdp PACKAGE NEW_OUTPUT --table TABLE_ID --structure STRUCTURE_ID`. The [consumer](../cohort/sdp.py) calls `extract_sdp_observations` for one declared numeric measure. `logical.parquet` retains the SDK components, values and exact packaged tokens. The record numbers are verified against the packaged CSV by all declared components (1-based, header included); all coarser-grain duplicates are retained as witnesses. `gaps.parquet` lists actual blank packaged cells, not hypothetical missing rows or absences in an upstream original. The generated `discovery.nq` cites the resource hash and records. A package fingerprint includes relative member names and bytes. No use, rights or facet mappings are inferred: these source-native rows are not D1/model inputs and the `candidates` command does not accept them.

The supported slice requires a local canonical CSV package without symlinks, at most 16 MiB and 512 entries, and at most 20,000 records and 256 columns per data table. It accepts string, integer and number components, uses indexed matching, and refuses an unreconciled nonblank token, precision mismatch or unsupported type. This is not a streaming SDK or a general SDP validator. Run `python -m unittest discover -s tests -p sdk_cohort_acceptance.py` for the real-SDK synthetic acceptance; the warning about unbound fictional semantics is expected.

## Chilko D1

`python -m cohort.chilko --intake INTAKE --output NEW_OUTPUT` builds all Chilko brood years from pinned PSC and PSE files. Add `--years 2015-2019` for the pilot. Choose a new or empty output directory; see [the recipe guide](recipes.md).

## Bristol Bay D1

`python -m cohort.bristol_bay RAW_REPORT_FOLDERS NEW_PRIVATE_EXPORT` uses Poppler `pdftotext -layout` on nine pinned annual reports. `cells.csv` keeps the printed tokens, units, labels and PDF locators; `observations.csv` retains only brood-specific escapement and fully aged returns in scope. Missing or ambiguous tokens, pooled ocean ages and row totals remain in the cell ledger. A D1 `source_record` is the 1-based physical PDF page; `source_column` identifies the table, row and column on that page. Comma separators are removed only in D1 numeric values. Quantities in thousands stay in thousands; different editions remain separate observations, not addends. `coverage.csv` describes only the printed full-age classes, not all biologically possible ages. Egegik District rows have their own stock key, and `district_only_ages` lists ages they supply without counting them as Egegik River coverage. Use `python -m cohort.slice build NEW_PRIVATE_EXPORT NEW_STORE --dataset bristol-bay-d1` to load it. The [sockeye calendar](../cohort/calendar.py) defines the European/PSC age conversion and January winter convention.
