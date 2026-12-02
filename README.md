# smn-data-graph

This repository packages Pacific salmon datasets and records the evidence for connections between them. It began as `salmon-demo-corpus`, the corpus for the PICES 2026 S12 demonstration of the salmon data integration toolkit.

The optional corpus-building workflow uses the Claude Agent SDK and requires a Console API key.

[docs/entrypoints.md](docs/entrypoints.md) lists every feature with its command and its document.

For the local [cohort evidence slice](docs/cohort.md), DuckDB reads the primary Parquet tables; RDF is generated from them for discovery. The synthetic example needs neither an SDK nor a key. [ADR-0002](docs/adr/0002-cohort-evidence-and-graph-home.md) records the ownership and evidence decisions.

## Read-only connected discovery

For the standalone local query library, use [python/README.md](python/README.md).
It discovers connections in an already admitted graph and needs PyOxigraph only;
no Claude account, API key or private SDK is required. The corpus-building setup
below is a separate workflow.

For dataset intake, use the [declared-provenance contract](docs/intake-provenance.md).

## Setup

1. Store the Console API key in the macOS Keychain (one time):

   ```bash
   security add-generic-password -a "$USER" -s anthropic-salmon-corpus -w
   ```

2. Install dependencies: `uv sync`

3. Check the connection: `uv run smoke_test.py` (spends at most about $0.50).
   Then confirm the run on the Console Usage page.

`corpus_auth.py` reads the key from the Keychain and clears any Claude session
variables inherited from the shell, so a run never uses a session's account.

## Local source intake

The three [Pacific salmon source intakes](specs/source-intake/README.md) cover 36 datasets and 62 tables. The [third batch](specs/source-intake/batch-3.md) adds Canadian monitoring and fisheries records, U.S. West Coast and Columbia Basin field studies, and Alaska and North Pacific archives. The table catalogue query returns each dataset’s publisher record and the path to each table in its local package.

## Starter catalogue evidence

[The prepared catalogue](specs/starter-corpus/catalogue-evidence.json) records
four source datasets and one collection: the NPAFC International Pacific Salmon
Data Legacy Database, SASAP, and three Alaska salmon records. It retains primary
metadata URLs and hashes, record-level rights, revision lineage, unknown release
versions and publisher coverage-quality flags. Project association does not
assert portal membership or biological equivalence.

This file is metadata preparation, not observation data, graph ingestion,
accepted semantic mappings or publication approval. Its snapshot filenames refer
to the preparation evidence; this repository does not contain those snapshots.

The standalone checks require Python 3.13 and pytest 9.1.1 and need no corpus API
key, graph runtime, source download or model call:

```sh
python -m pytest -q tests/test_starter_catalogue_evidence.py
```

The Catalogue evidence workflow runs these checks for relevant pull requests
and changes to main. It validates the prepared artifact; it does not fetch or
reconfirm the live publishers' records or certify their scientific content.
