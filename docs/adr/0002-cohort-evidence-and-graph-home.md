# Estimate evidence is scoped to a use; graph code has one home

Accepted, 2026-12-01. These are strategy decisions **#3 and #4**, not a renumbering of ADR-0001.

**#3.** For a stated estimate, ask what the evidence supports for a named use, not whether a person accepted a graph assertion. Store the source cell, vintage, estimand and value in Parquet; query it with DuckDB. Record the checks, citations and status at `(estimate, use)` grain. Generate discovery RDF from the stored tables. Missing is not zero, agreement is not fitness for every use, and a reproduction can repeat a source error. No evidence for a use means no selection. Access, CARE and redistribution holds are independent of evidence. This decision does not authorize local modelling or public release of held data.

ADR-0001 D6 still applies to graph **assertions**. Its ledger, criticality floor, pending statements and reviewed/full views remain in force. Source contribution consent, SDK verification, shared graph review, scientific fitness and publication are separate decisions. No cohort evidence status confers any of them.

**#4.** `smn-data-graph` owns the Python graph code. This supersedes the ADR-0001 D3 plan to move it into the SDKs. Stop the proposed `salmon-semantic` code repository; do not make a parallel R graph implementation. The Salmon Data Package and SDKs retain their exchange, projection and validation contracts. The domain ontology, DFO profile, PSC vocabulary and Knowledge Commons keep their own homes and authority. No namespace migration is implied.

The [runnable slice](../entrypoints.md) is local and diagnostic. It does not replace legacy graph builds, merge feature branches, or make a model-input or public data release. Update (2026-12-16): a separate command exports a [model-input bundle](../release.md#model-input-bundle) from a local release. The model runs in another program, and the bundle authorizes no public release.