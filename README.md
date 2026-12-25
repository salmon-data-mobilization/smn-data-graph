# smn-data-graph

This repository joins published Pacific salmon datasets and keeps the source, the unit, the evidence and the limits of every number. The aim is that people and agents can answer salmon science questions from integrated data and trace each answer back to its source.

**How data moves:**

1. **Sources to a release.** Recipes and deterministic builders turn published tables into one local release: observations and environmental exposures in Parquet, aligned by population, brood year and life stage. DuckDB reads the tables, and RDF is generated from them for meaning and discovery ([cohort evidence slice](docs/cohort.md), [recipes](docs/recipes.md), [releases](docs/release.md)).
2. **A release to a model-input bundle.** One command exports the columns that a model needs, as a Salmon Data Package with a model contract ([release.md](docs/release.md#model-input-bundle)).
3. **A model run, in another program.** This repository fits no models. A separate program reads the bundle and scores predictions on held-out years.
4. **The result back to the graph.** One command writes a statement of the computed result, with the hashes of its data and code ([computed-result.md](docs/computed-result.md)).

Releases, bundles and results stay local. The repository holds code, tests on invented data and documents; source data stay with their publishers. It also holds one data graph: the [NuSEDS graph](docs/nuseds-graph.md), with yearly numbers for Pacific salmon Conservation Units in Canada.

[docs/entrypoints.md](docs/entrypoints.md) lists every feature with its command and its document. The commands are deterministic and need no AI model or API key. Approving a mapping also needs a recorded review by a second AI family ([ADR-0003](docs/adr/0003-graph-shape-and-internal-approval.md), decision 6). The [architecture decisions](docs/adr/) say why it works this way: start with ADR-0003.

## Read-only connected discovery

For the standalone local query library, use [python/README.md](python/README.md).
It discovers connections in an already admitted graph and needs PyOxigraph only;
no Claude account, API key or private SDK is required.

For dataset intake, use the [declared-provenance contract](docs/intake-provenance.md).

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

## License

The code, the queries, the documents and the graph in this repository are licensed under the [Creative Commons Attribution 4.0 International License (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/). See [LICENSE](LICENSE) for the full text. Source data keep the licence of their publisher. The NuSEDS graph and package are made from the [cleaned NuSEDS data of the Pacific Salmon Foundation](https://doi.org/10.5281/zenodo.19959144) (CC BY 4.0), which come from [DFO's NuSEDS](https://open.canada.ca/data/en/dataset/c48669a3-045b-400d-b730-48aafe8c5ee6) ([Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada)). Two files of DFO in [pipelines](pipelines/), the data dictionary and the definitions of the census sites, keep that licence too. The ontology files in [competency/snapshots](competency/snapshots/) keep the licence that is next to them.
