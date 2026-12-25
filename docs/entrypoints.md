# Entrypoints

One line per feature: the command to run and the document to read. Add a feature as a new line here, with its details in its own document.

| Feature | Run | Read |
|---|---|---|
| Question package: one question in, one traced Salmon Data Package or a refusal out (local) | `python -m question_package check WORKSPACE [QUESTION] --trusted-holds-sha256 DIGEST`; `python -m question_package build WORKSPACE QUESTION NEW_PACKAGE --trusted-holds-sha256 DIGEST` | [question-packages.md](question-packages.md) |
| Competency question register (invented fixtures) | `python -m pytest -q competency` | [competency.md](competency.md) |
| Check a local release view against the competency register | `python -m competency.door VIEW.nq NEW_OUTPUT_DIR` | [Competency door](competency.md#competency-door) |
| Score an active split or selected case IDs; seal confirmation keys | `python -m heldout.score --help`; `python -m heldout.seal --help` | [Public slot kinds, private keys and reports](heldout.md) |
| Cohort store (D1 → Parquet, DuckDB, generated RDF) | `python -m cohort.slice build EXPORT NEW_STORE --dataset ID` | [cohort.md](cohort.md) |
| SDP observations into the cohort store | `python -m cohort.slice sdp PACKAGE NEW_OUTPUT --table T --structure S` | [cohort.md](cohort.md#direct-sdp-input) |
| PSC population D1 and policy evidence | `python -m cohort.recipe RECIPE.toml INTAKE NEW_OUTPUT` | [recipes.md](recipes.md) |
| Independent cell inventory and recipe scoring | `python -m cohort.oracle {build,score} --help` | [recipes.md](recipes.md#score-one-stock) |
| Private source diagnostics | `python scripts/private_run.py --logs DIR -- python -m cohort.private_tools --help` | [recipes.md](recipes.md#build-and-check-locally) |
| Round ledger validation and trends | `python scripts/round_ledger.py ROUNDS.csv` | [recipes.md](recipes.md#build-and-check-locally) |
| Chilko five-file RC2 input (optional inclusive range) | `python -m cohort.chilko --intake INTAKE --output NEW_OUTPUT [--years FIRST-LAST]` | [Chilko pilot](../cohort/README.md), [recipes.md](recipes.md) |
| Native brood-year survival (local, exact arithmetic; output rounded to 12 decimal places, ties to even) | `python -m cohort.survival RC2 NATIVE.csv` | [release.md](release.md) |
| Guarded Chilko request and receipt (local descriptive pilot) | `python -m cohort.chilko_guard RC2 --trusted-manifest-sha256 DIGEST < REQUEST.json` | [release.md](release.md#guarded-chilko-pilot) |
| Extract Akenhead Table 1 text layer (requires Poppler `pdftotext`); compare its components and derived intervals (local only) | `python -I cohort/akenhead_extract.py BULLETIN.pdf NEW_EXTRACT.csv`; `python -m cohort.akenhead_compare RC2 EXTRACT.csv OUTPUT_DIR` | [release.md](release.md) |
| Bristol Bay D1 export (local inputs) | `python -m cohort.bristol_bay RAW_REPORT_FOLDERS NEW_EXPORT` | [cohort.md](cohort.md#bristol-bay-d1) |
| Sockeye age calendar | `from cohort.calendar import Age` | [calendar.py](../cohort/calendar.py) |
| D2 stage-window exposures (including the Kvichak tributary proxy) | `python -m cohort.exposure build RAW_DIR NEW_OUTPUT --usgs-raw USGS_RAW_DIR` | [exposure.md](exposure.md) (fetch, offline build, independent re-fetch) |
| Local cohort release and evidence-guarded D1 join | `python -m cohort.release build INTAKE NEW_OUTPUT`; `python -m cohort.d1_join TABLE RECIPE_EXPORT` | [release.md](release.md) |
| Query a pinned local cohort release as RDF. **Frozen:** repeats an existing release only ([ADR-0004](adr/0004-question-packages-first.md)) | `python -m cohort.rdf_view RELEASE NEW_VIEW.nq` | [release-rdf-view.md](release-rdf-view.md) |
| See and search a graph view in a browser (local, read-only, values hidden by default) | `python -m cohort.visualizer VIEW.nq [MORE.nq ...]` | [visualizer.md](visualizer.md) |
| Local scored-recipe release (RC3). **Frozen:** repeats an existing release only ([ADR-0004](adr/0004-question-packages-first.md)) | `python -m cohort.release rc3 VIEW PLAN NEW_OUTPUT`; `python -m cohort.release check OUTPUT [REPEAT]` | [release.md](release.md#scored-recipe-release-rc3) |
| Extend basin-index windows over admitted full ages (RC4, offline). **Frozen:** repeats an existing release only ([ADR-0004](adr/0004-question-packages-first.md)) | `python -m cohort.release rc4 --help` | [exposure.md](exposure.md#extending-monthly-index-windows) |
| Add Chilko first-summer ERSST v5 to pinned RC5 (RC6, offline). **Frozen:** repeats an existing release only ([ADR-0004](adr/0004-question-packages-first.md)) | `python -m cohort.release rc6 --help` | [exposure.md](exposure.md#chilko-coastal-sst-rc6) |
| Derive a release from a named recipe measure and scoped inferences (offline). **Frozen:** repeats an existing release only ([ADR-0004](adr/0004-question-packages-first.md)) | `python -m cohort.release derive-mappings --help` | [release.md](release.md#mapping-only-derivation) |
| Model-input bundle for a model runner (SDP plus model contract, local only) | `python -m cohort.bundle export RELEASE SPEC.toml NEW_BUNDLE`; `python -m cohort.bundle check BUNDLE [--release RELEASE]` | [release.md](release.md#model-input-bundle) |
| Computed result as a graph statement with its pins (local only) | `python -m cohort.computed_result RECORD.json RESULT_FILE NEW_STATEMENT.nq` | [computed-result.md](computed-result.md) |
| Source intake replay (36 datasets) | `python specs/source-intake/replay.py --batch N --intake-dir DIR --store DB --build-date YYYY-MM-DD` (executor commit `b11d3bc`) | [source-intake/README.md](../specs/source-intake/README.md) |
| Darwin Core survey recipe | `python -m cohort.dwc_recipe RECIPE.toml INTAKE NEW_OUTPUT` (intake includes the profile’s pinned rule packet) | [Darwin Core recipes](recipes.md#darwin-core-survey-recipes) |
| Intake provenance contract | — | [intake-provenance.md](intake-provenance.md) |
| Source-integration ontology review | — | [ontology-integration.md](ontology-integration.md) |
| Declared DataCite relations | `salmongraph.datacite.read_record`, `add_record` | [python/README.md](../python/README.md#declared-datacite-relations-local-source-intake) |
| Identifiers a package declares | `python -m pipelines.used_identifiers PACKAGE` | [used_identifiers.py](../pipelines/used_identifiers.py) |
| Read-only connected discovery | installed wheel from `python/` | [python/README.md](../python/README.md) |
| Page-quote check | `python3 scripts/check_page_quote.py < request.json` | [verification.md](verification.md) |
| PDF table locator for extraction targets | `python3 scripts/pdf_table_scan.py PDF CAPTION_REGEX [ROW_REGEX]` | [verification.md](verification.md#locate-target-tables) |
| Spec lint (CI; field consistency only) | `python -m pytest -q tests/test_spec_lint.py` | [CODING_STANDARDS.md](../CODING_STANDARDS.md) |
| Compare the committed NuSEDS graph with its saved query results (needs the network) | `python -m pytest -q competency/test_published_graph.py` | [nuseds-graph.md](nuseds-graph.md) |
| NuSEDS corpus pipeline (legacy) | `.venv/bin/python -I pipelines/psf-nuseds-cleaned.py` | [psf-nuseds-cleaned.py](../pipelines/psf-nuseds-cleaned.py), [nuseds-graph.md](nuseds-graph.md) |
