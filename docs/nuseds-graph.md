# The committed NuSEDS graph

`graph/psf-nuseds-cleaned.trig` is the RDF output of the legacy [NuSEDS pipeline](../pipelines/psf-nuseds-cleaned.py). It is the only data graph committed here; the views of the cohort releases stay local ([release-rdf-view.md](release-rdf-view.md)).

It has five named graphs under `https://w3id.org/salmon-demo-corpus/graph/psf-nuseds-cleaned/`. Query their union.

| Named graph | Contains |
|---|---|
| `cube` | Yearly sums of the stream-level `MAX_ESTIMATE` per Conservation Unit and estimate classification, as `qb:Observation` |
| `identity` | Conservation Units, populations, survey sites and streams |
| `mappings` | NuSEDS codes and their matches to gcdfo concepts |
| `metadata` | Tables, columns, I-ADOPT variables and the terms that are still missing |
| `provenance` | The build: its source, software and ontology files |

**A yearly value is the largest NuSEDS estimate (spawners or total return), not spawner abundance.** `def:largestEstimate` is the sum of `MAX_ESTIMATE` over the stream sites of a Conservation Unit. The Pacific Salmon Foundation (PSF) defines `MAX_ESTIMATE` as the largest of eight NuSEDS fields: three for spawners, three for broodstock removals, one for other removals and one for the total return to the river. A few values equal none of the eight fields, so the source does not say what they count. In 111,286 of the 156,392 source records behind the cube, the spawner fields are empty and the value is the total return. Older copies of the graph call the property `def:spawnerAbundance`, the column `spawner_abundance`, the table `cu_year_spawners` and the cube `cu-year-spawners`.

**DFO does not say whether a return from before 2001 is the whole return to the river or a part of it.** This applies to 111,205 of the 111,286 records. DFO's [NuSEDS data dictionary](https://api-proxy.edh-cde.dfo-mpo.gc.ca/catalogue/records/c48669a3-045b-400d-b730-48aafe8c5ee6/attachments/Data_Dictionary_NuSEDS_EN.csv), a file of the [NuSEDS record](https://open.canada.ca/data/en/dataset/c48669a3-045b-400d-b730-48aafe8c5ee6), says of `TOTAL_RETURN_TO_RIVER`: "Historic estimates prior to 2001 were labeled Unspecified Returns. It is unknown whether this estimate includes only adults or both adults and jacks, or whether it refers to the total return to the river or just a portion of it."

**A column description says who wrote it.** PSF describes some columns, and the graph uses that text without a mark. The three columns that the pipeline computes (`primary_enumeration_method`, `largest_estimate` and `n_sites`) have the pipeline's own text. For 41 more columns the text starts with "DFO NuSEDS data dictionary:" (35) or "DFO NuSEDS census-site definitions:" (6) and quotes DFO's definition word for word; a sentence after "In this file:" is a note of the pipeline about the values here. "[agent]" marks a text that an agent wrote from the column name and the values, because PSF calculated the column and neither PSF's file nor DFO's two files define it. The definitions of DFO are in [`nuseds-data-dictionary-en.csv`](../pipelines/nuseds-data-dictionary-en.csv) and [`nuseds-census-site-definitions-en.csv`](../pipelines/nuseds-census-site-definitions-en.csv), copies of 2026-12-25 of two files of the NuSEDS record that contain information licensed under the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada). In them, "SEN" is DFO's summary document for one estimate.

**A 0 does not always mean "no fish".** It is the number in the source for one estimate classification: in 291 of the 375 yearly values of 0, the same Conservation Unit has a number above 0 in that year under another classification. In 59 of the 375, the source also says (`ADULT_PRESENCE`) that fish were present in at least one of the streams that the value adds, and in 9 that at least one of these streams was not inspected. A year without an observation is not a zero: in 2,020 pairs of a Conservation Unit and a year, the source gives no number but says that fish were present in at least one stream, and in 1,655 it gives no number and says "none observed" for at least one stream.

**One longitude is wrong.** The source gives the stream `GFE_ID` 719256264 (North Thompson coho, `POP_ID` 46582) the longitude 119.810014 without its minus sign; the graph copies the value and flags the stream with a `skos:editorialNote`. PSF [corrected its code](https://github.com/salmonwatersheds/population-indicators/commit/64df13ebec4011dda87644b41de15b908f93b963) on 2026-11-13, but the file on Zenodo is older and keeps the value.

**Two properties link to a Conservation Unit.** `smn:populationOf` links a population to its units, and `def:siteConservationUnit` links a survey site to its unit. Older copies of the graph use `gcdfo:hasConservationUnit` for both, but DFO defines that property for a Stock Management Unit, and the graph has none.

**Load smn and gcdfo beside it.** The pipeline's own store loads both ontologies, and the saved queries in [`queries/psf-nuseds-cleaned/`](../queries/psf-nuseds-cleaned/) expect them. The `provenance` graph records the exact files after "Ontology files used":

- gcdfo: <https://raw.githubusercontent.com/dfo-pacific-science/dfo-salmon-ontology/9c05ffab76e89102b155fc48ab00ff8f34338ef1/ontology/dfo-salmon.ttl>
- smn: <https://raw.githubusercontent.com/salmon-data-mobilization/salmon-domain-ontology/df2ff25246f8f18b90f1c975f063e5aace570faa/salmon-domain-ontology.ttl>

Without gcdfo, two saved queries give wrong rows and no error, because the file has no labels for gcdfo terms. `02-classification-by-decade.rq` gives 63 rows and not 61, and calls every mapped estimate type "unmapped". `07-mapping-evidence.rq` gives all its 59 rows, but the gcdfo label is empty in each of the 49 rows that have one.

The file also has no `rdfs:subClassOf` statement, so in the file alone a query matches only the classes and properties that the file itself names, and not their parent classes. This query returns no unit without the ontologies, and every Conservation Unit in the cube with them:

```sparql
PREFIX def: <https://w3id.org/salmon-demo-corpus/def/>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX smn: <https://w3id.org/smn/>
SELECT DISTINCT ?unit WHERE {
  ?observation def:conservationUnit ?unit .
  ?unit rdf:type/rdfs:subClassOf* smn:ReportingOrManagementStratum .
}
```

**A test compares the graph with the saved results.** `python -m pytest -q competency/test_published_graph.py` runs each saved query again and compares the rows with the saved CSV file. It loads the committed graph and the two ontology files above, which it downloads from the addresses in the graph and checks against the recorded SHA-256. It prints the number of queries and rows that it compared. The [Competency register workflow](../.github/workflows/competency.yml) runs it on every pull request; [competency.md](competency.md) gives the environment.

The test ignores the order of rows and of the parts that ` | ` joins in one cell, because SPARQL leaves the order of tied rows and of joined parts open. It checks only what the saved queries read. It finds a deleted observation and a changed yearly value (`08-largest-estimate-by-decade.rq` adds the yearly values of each decade), but not two changes in one decade that cancel each other. It does not find a changed species of an observation, because no saved query reads `def:species`, and it can miss an observation that points to the wrong Conservation Unit.

**Another test looks up the terms, without the network.** Each smn and gcdfo address in the graph must be declared, and not retired, in the two committed ontology files that [`class-hierarchy.json`](../competency/snapshots/class-hierarchy.json) names. The label of each mapped code in the [mapping files](../packages/psf-nuseds-cleaned/metadata/semantic/) must be the label in those files too, and each mapping file must have the checksum that `mapping-sets.json` gives it, so a target or a match that is changed by hand is found. The committed files can be older than the files of the build, so the test does not see a term that was retired between the two.

**A variable names its class with `dcterms:type`.** The four spawner variables name `gcdfo:SpawnerAbundance`, and the two mixed counts name `smn:ObservedRateOrAbundance`. A SKOS match, such as `skos:broadMatch`, says that both ends are [concepts](https://www.w3.org/TR/skos-reference/#mapping), entries of a list. The graph uses it for codes and Conservation Units, and not for a variable. A species code points to its class in the NCBI taxonomy with `rdfs:seeAlso`, for the same reason.

**A name does not make an exact match.** Where a NuSEDS code has the same name as its broader gcdfo term, apart from a plural s, the build only lists the pair in [`exact-match-candidates.csv`](../packages/psf-nuseds-cleaned/review/exact-match-candidates.csv); the mapping stays `skos:broadMatch` until a review accepts more.

**Its addresses are provisional.** IRIs under `https://w3id.org/salmon-demo-corpus/` identify things in the graph. They do not open in a browser.

**To cite the graph, give the address of the file at the commit that you used**, `https://github.com/salmon-data-mobilization/smn-data-graph/blob/<commit>/graph/psf-nuseds-cleaned.trig`, because the file has no version number and changes with each build.

**It is not a cohort release view.** Its counts have no `sosa:observedProperty`, so the [competency questions](competency.md) about observations return no row from it. The question `group-abundance` is about variables and does find the abundance variables in the file alone, because they name `smn:Abundance` and `smn:SalmonGroup` themselves. Use the [saved queries](../queries/psf-nuseds-cleaned/).
