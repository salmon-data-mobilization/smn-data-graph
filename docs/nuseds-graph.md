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

**A yearly value is the largest NuSEDS estimate (spawners or total return), not spawner abundance.** `def:largestEstimate` is the sum of `MAX_ESTIMATE` over the stream sites of a Conservation Unit. PSF defines `MAX_ESTIMATE` as the largest of eight NuSEDS fields: three for spawners, three for broodstock removals, one for other removals and one for the total return to the river. A few values equal none of the eight fields, so the source does not say what they count. In 111,286 of the 156,392 source records behind the cube, the spawner fields are empty and the value is the total return. Older copies of the graph call the property `def:spawnerAbundance`, the column `spawner_abundance`, the table `cu_year_spawners` and the cube `cu-year-spawners`.

**Load smn and gcdfo beside it.** The pipeline's own store loads both ontologies, and the saved queries in [`queries/psf-nuseds-cleaned/`](../queries/psf-nuseds-cleaned/) expect them. The `provenance` graph records the exact files after "Ontology files used":

- gcdfo: <https://raw.githubusercontent.com/dfo-pacific-science/dfo-salmon-ontology/45627c158fa835363fe88292d92588b5f508a4ba/ontology/dfo-salmon.ttl>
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

**Its addresses are provisional.** IRIs under `https://w3id.org/salmon-demo-corpus/` identify things in the graph. They do not open in a browser.

**It is not a cohort release view.** Its counts have no `sosa:observedProperty`, so the [competency questions](competency.md) about observations return no row from it. The question `group-abundance` is about variables and does find the abundance variables in the file alone, because they name `smn:Abundance` and `smn:SalmonGroup` themselves. Use the [saved queries](../queries/psf-nuseds-cleaned/).
