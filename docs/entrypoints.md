# Entrypoints

One line per feature: the command to run and the document to read. Add a feature as a new line here, with its details in its own document.

| Feature | Run | Read |
|---|---|---|
| Cohort store (D1 → Parquet, DuckDB, generated RDF) | `python -m cohort.slice build EXPORT NEW_STORE --dataset ID` | [cohort.md](cohort.md) |
| SDP observations into the cohort store | `python -m cohort.slice sdp PACKAGE NEW_OUTPUT --table T --structure S` | [cohort.md](cohort.md#direct-sdp-input) |
| Chilko D1 export (local inputs) | `python3 -I cohort/chilko.py` | [cohort/README.md](../cohort/README.md) |
| Bristol Bay D1 export (local inputs) | `python -m cohort.bristol_bay RAW_REPORT_FOLDERS NEW_EXPORT` | [cohort.md](cohort.md#bristol-bay-d1) |
| Sockeye age calendar | `from cohort.calendar import Age` | [calendar.py](../cohort/calendar.py) |
| Source intake replay (36 datasets) | `specs/source-intake/replay.py` | [source-intake/README.md](../specs/source-intake/README.md) |
| Intake provenance contract | — | [intake-provenance.md](intake-provenance.md) |
| Declared DataCite relations | `salmongraph.datacite.read_record`, `add_record` | [python/README.md](../python/README.md#declared-datacite-relations-local-source-intake) |
| Identifiers a package declares | `python -m pipelines.used_identifiers PACKAGE` | [used_identifiers.py](../pipelines/used_identifiers.py) |
| Read-only connected discovery | installed wheel from `python/` | [python/README.md](../python/README.md) |
| Page-quote check | `python3 scripts/check_page_quote.py < request.json` | [verification.md](verification.md) |
| PDF table locator for extraction targets | `python3 scripts/pdf_table_scan.py PDF CAPTION_REGEX ROW_REGEX` | [verification.md](verification.md#locate-target-tables) |
| Spec lint (CI) | `python -m pytest -q tests/test_spec_lint.py` | [CODING_STANDARDS.md](../CODING_STANDARDS.md) |
| NuSEDS corpus pipeline (legacy) | `.venv/bin/python -I pipelines/psf-nuseds-cleaned.py` | [README.md](../README.md#setup) |
