# Dataset intake: declared provenance

For **every dataset**, record its publisher/custodian, native identifier and
version, consulted metadata locator, retrieval time and evidence digest. Inspect
and preserve publisher-native typed relationships when offered. Carry the source
record, native direction, relationship type, target scheme/value, and target
type if supplied. Distinguish an explicit empty field from not supplied, not
yet checked, a failed lookup, and a target that has not been resolved. None
establishes independence. Transport errors and access restrictions stay visible.

For a DOI, identify the registration agency. For DataCite REST metadata, use
[`salmongraph.datacite.read_record` and `add_record`](../python/README.md#declared-datacite-relations-local-source-intake)
with the pinned response; replay it with the same retrieval timestamp. This
compiles source evidence only; ordinary graph admission/review stays separate.
For Crossref, consult the native works `relation` map and preserve `asserted-by`
and the original vocabulary. Do not treat the reference bibliography as that
map. When there is no DOI, inspect the catalogue's own relation fields under
its package ID/accession, not a neighbouring record's DOI. If no adapter exists,
record the native source/pointer, state and next check in the intake manifest.
This wheel currently automates **DataCite only**; it does not scan or normalize
Crossref, CKAN, DataONE or arbitrary provider records automatically.

Alternate identifiers, download or related-resource URLs, version labels,
shared source keys and analyst-inferred lineage belong in separate evidence
lanes. Do not synthesize reverse relations or count mirrors as corroboration.
