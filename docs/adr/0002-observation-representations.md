# ADR-0002: Explicit observation representations for new builds

- **Status:** accepted for the bounded local source implementation; verification
  and publication remain separate.
- **Date:** 2026-10-27
- **Basis:** the existing two-engine architecture and Brett's request to enforce
  its storage boundary before the workbench depends on this engine.

## Context

The architecture assigns meaning and discovery to RDF and numerical work to
SQL over Parquet. It also permits selected aggregate observations in RDF.
These statements describe different representations; they do not require every
source row to become an RDF observation.

The previous compiler always emitted the normalized observation projection in
both Parquet and RDF. Its build/1 admission contract required matching
observation identities in both. There was no actual optional-RDF switch. The
existing NuSEDS aggregate RDF is consistent with that earlier design and is
distinct from its larger source table. Frozen builds and their receipts must
retain their original bytes and interpretation.

## Decision

New builds use an explicit representation choice. The default keeps numerical
observation instances in the normalized Parquet projection while retaining RDF
dataset, table, column, variable, structure, identity, mapping and provenance
descriptions. A strict `observation_rdf=True` option additionally projects the
observations declared by the source specification into RDF. This option does
not aggregate, normalize or infer the observational grain.

The new build/2 contract records the representation and actual RDF observation
count separately from the normalized Parquet observation count. Admission
checks the declared representation against the captured files before modifying
the caller's store. A Parquet-only declaration cannot admit numerical RDF
observation instances. An RDF projection must preserve the established
Parquet/RDF identity agreement. Pending critical interpretations remain
unasserted under either choice.

Existing build/1 and explicitly pinned legacy builds retain their previous
admission rules. They are not relabelled, migrated or rebuilt by this change.

## Consequences

Callers that intentionally require aggregate RDF must opt in. Reports and table
bindings must distinguish the actual representations rather than describing
the normalized projection as a full source table.

The normalized `observations.parquet` is not full-table Parquet materialization.
Originals and SDP resource CSV files remain distinct source artifacts; adding
full-table Parquet and its exact inventory/binding contract is separate work.
This change supplies neither an app contribution service nor a populated hosted
graph. It grants no rights, scientific acceptance or publication authority.

## Alternatives

Silently loosening build/1 would make its old identity/count promise ambiguous.
A blanket ban on aggregate RDF would contradict the documented graph model.
An explicit new representation contract preserves both the prior artifacts and
the intended use of RDF for source discovery.
