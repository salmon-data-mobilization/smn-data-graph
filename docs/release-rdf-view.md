# Query a cohort release as RDF

From the repository root, with DuckDB and `./python` installed, run `python -m cohort.rdf_view RELEASE NEW_VIEW.nq`. Use a new path outside the input release, on a local filesystem. The view can contain all the restrictions and sensitive values of the original. Do not upload it. Query the union of its named graphs with the prefixes and SELECTs in `competency/`.

The command verifies each consumed Parquet file against `manifest.json:outputs`. It projects `observations` and `exposures`; if the manifest lists `native_only`, those rows contribute **only** their source, lineage and assessments. They have no projected measurement, year, age or stage. Builds do not edit the release or overwrite a previous view. Keys use `salmongraph.iri`, including the table and `row_id` within the release profile (manifest digest when there is no profile). Sorted, deduplicated N-Quads use named nodes, no blank nodes, and UTF-8. No reasoner or lookup supplies missing terms.

## Mappings

`dct:` is Dublin Core Terms. Source-native code IRIs are instance data, not new shared vocabulary terms. Release identifiers are not cross-release identity assertions.

| Release field | RDF representation | Register consumer |
|---|---|---|
| Table, `row_id` | `dct:isPartOf` table; admitted rows are `sosa:Observation`. The generated view `prov:wasDerivedFrom` each included row. | `inherited-hold` |
| Observation `estimand`, `stage`, `unit` | `sosa:observedProperty` → variable → `iadopt:hasProperty` source-scoped estimand. Count estimands defined by the cohort builders, in fish or thousands of fish, have `rdf:type smn:Abundance`. Other properties stay native. | `abundance-error`, `smolt-abundance`; also the property paths in `catch-effort`, `stage-survival`, `stock-assignment`, `climate-index` |
| Observation `stage`, `population` | `dwc:lifeStage` and `iadopt:hasConstraint` (the stated smolt stage uses NERC S1173); `sosa:hasFeatureOfInterest` is the printed system identifier. A district is not reidentified as a river. | `smolt-abundance`; other feature-selecting questions |
| `value`, `unit` | `sosa:hasSimpleResult` with the input numeric type; variable `qudt:hasUnit` is a reversible source-unit code, without conversion. Missing is no result triple, and zero remains numeric. | Value-selecting analysis questions |
| `brood_year`, observation `event_year`, `event_year_basis` | `smn:broodYear` and `dct:temporal` (`xsd:gYear`), with the event-year basis as a `dct:type` code. | `ocean-entry` distinguishes these from the entry-year dimension |
| `age`, observation `age_basis` | Age field `dct:isPartOf` its row, with `rdf:value` the age token. A basis assignment `dct:subject` that field has `rdf:value` the named notation or native basis. No rule is inferred from the notation. | `age-basis` |
| Exposure `variable`, `statistic`, `stage`, `region`, `population`, `window_start`, `window_end` | A window-specific variable and `dct:type` statistic code; row `dct:type` window-stage code, `sosa:hasFeatureOfInterest` region, `dct:subject` system. `sosa:phenomenonTime` and `dct:temporal` point to an interval with the supplied ends (`time:hasBeginning`, `time:hasEnd`, `time:inXSDDate`). Never a monthly observation, even if the interval fits in one month. | `climate-index` excludes these; the interval is not survival evidence for `stage-survival` |
| `authority`, `source`, `source_version` | `dct:source` and `prov:wasDerivedFrom` the edition-specific product; `dct:identifier` and (if supplied) `dcat:version`. | `single-read`, `inherited-hold`, `climate-index` |
| `source_record`, `source_column`, `recipe_evidence.records` | `prov:hadPrimarySource` each located printed record/cell for the transcription. It is `dct:isPartOf` its product; the record identifier and available column locator are preserved. Absent slots do not acquire fictitious records. | `inherited-hold` |
| Explicit lineage (optional absolute-IRI fields) | `derived_from_iri`, `primary_source_iri` add the corresponding PROV entity edges. `generation_activity_iri` gives `prov:wasGeneratedBy`; only this activity may `prov:wasInformedBy` an `informed_by_activity_iri`. These columns are not required or present in the current release schema. | `inherited-hold`, `single-read`, `inference-ruling` |
| Manifest `use`, `evidence_status` | A row/use assessment has `dct:subject` the row and `dct:type` for its intended use and recorded evidence status. | `single-read` |
| `holds`, `rights`, manifest `rights` | Each semicolon-delimited hold token stays on its assessment as `dct:accessRights`. `dct:rights` links the rights identifier and any supplied statement. Rights do not propagate backwards to all rows of a source. | `inherited-hold`; the rights text provides context, not clearance |

## Where a question needs more

- `age-basis` and `inference-ruling` need a field-specific generating activity, its inference basis and its qualified plan. A free-text assumption or a normalized age does not establish this. `inherited-hold` cannot recover an unrecorded chain of upstream activities.
- `ocean-entry` needs an explicitly attributed cohort coordinate with an ocean-entry year dimension and its derivation. An outmigration, brood or return year alone is not that assertion. The projector does not run the calendar model.
- `smolt-abundance` needs the **estimation procedure**. `method_detail` can be an extraction locator, estimate flags, or a source ID. Treating it as the procedure would return false positives. `abundance-error` needs a distinct estimator SE, its value, scale, unit and method; an uncertainty note is not one.
- `climate-index` needs a monthly index observation and its product edition; `stage-survival` needs a survival proportion, cohort, stage endpoints and accounting method. A summary window supplies neither type of measurement.
- `stock-assignment` needs an individual, reporting group, baseline, method and probability. `catch-effort` needs taxon, effort, hourly rate and disposition, plus a plan for an inferred zero. `related-releases` needs declared relationship targets and roles; a predecessor hash or citation does not establish a DataCite relationship.

Run `python -m pytest -q tests/test_rdf_view.py` for the invented release checks and `python tests/rdf_view_mutants.py` to reproduce the mutation evidence. Query non-matches are not validation or release approval.