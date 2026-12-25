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

**A cube value is not always a spawner count,** although its property is named `def:spawnerAbundance`. `MAX_ESTIMATE` is the largest of eight NuSEDS fields: three for spawners, three for broodstock removals, one for other removals and one for the total return to the river. In 111,286 of the 156,392 source records behind the cube, the spawner fields are empty and the value is the total return.

**Load smn and gcdfo beside it.** The file has no `rdfs:subClassOf` statement, so a query that follows the class hierarchy finds nothing in the file alone. The pipeline's own store loads both ontologies, and its `provenance` graph names the files. This query returns no unit without them, and every Conservation Unit in the cube with them:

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

**It is not a cohort release view.** Its counts have no `sosa:observedProperty`, so the [competency questions](competency.md) about observations return no row from it. The question `group-abundance` is about variables and does find the abundance variables in the file alone, because they name `smn:Abundance` and `smn:SalmonGroup` themselves. Use the queries in [`queries/psf-nuseds-cleaned/`](../queries/psf-nuseds-cleaned/).
