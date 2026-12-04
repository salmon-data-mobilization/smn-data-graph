# ADR-0003: Graph shape, internal-use approval and candidate terms

Accepted 2026-12-04 by Brett Johnson. It builds on [ADR-0002](0002-cohort-evidence-and-graph-home.md). Where this record differs from ADR-0001 D6 or `architecture.md` §11, this record wins for internal use.

## Context

This repository is the data layer of a harness that integrates salmon data safely, rigorously, accurately, comprehensively and autonomously. The design is neurosymbolic: language models read sources and propose recipes, mappings and tests; pinned vocabularies, ontology reasoning, validators and deterministic builders check and execute them.

ADR-0001 D6 admits a critical graph assertion to the reviewed view only after a person accepts it. With no human answer key and many sources, that gate would admit almost nothing. The [guarded Chilko pilot](../release.md#guarded-chilko-pilot) showed that deterministic checks can refuse an invalid comparison before a model sees any value.

## Decisions

1. **Trace every result.** An agent can trace any result from its versioned estimand, through its derivation, to the exact source rows and to an assessment for a named use.
2. **One numeric authority.** Deterministic code over Parquet, the cohort Python and DuckDB, computes every value. SPARQL does no arithmetic, and no model types a number.
3. **RDF carries meaning.** RDF generated from the same tables and definitions records meaning, identity, provenance and discovery: what is defined, asserted or disputed. A shared type helps find candidates; it does not establish identity, comparability, independence or permission.
4. **Test the ontology with questions.** Each meaning used in integration has a competency question with a positive case and a near-miss that must not pass, under declared reasoning rules. The tests run in CI.
5. **Guard requests.** A language model turns a question into a typed request. Tools decide what can be computed. The host decides what a recipient may see, and enforces holds before any value is retrieved.
6. **Approve for internal use by test and review.** A mapping or semantic join is approved for internal use when its competency test passes and a model from a different family than its author has reviewed it. The assertion records the test, the reviewer and the date. A public release still needs Brett's approval.
7. **Candidate terms live on branches.** Agents may add candidate terms and mappings on `candidate/<slug>` branches of `salmon-domain-ontology`, never on `main`. A mapping to a candidate term pins the branch and commit and is labelled candidate; public releases use released terms only. When an agent reuses a candidate term for a second, independently governed agency or profile, it opens a pull request to `main` with the evidence from both. The Research Data Alliance (RDA) salmon interest group reviews it; agents do not merge it.
8. **Cited claims are statements with evidence.** "A paper reports X", "a release computes X" and "a check reproduces X" are distinct graph statements, each with its passage or selector and its evidence; `reports`, `supports`, `contradicts` and `reproduces` stay apart.

## Consequences

- For internal use, "reviewed" in ADR-0001 D6 now means decision 6. D6's ledger, criticality floor and pending statements remain. The requirement in `architecture.md` §11 that a person accept critical claims applies to public releases.
- An internal mapping without a recorded competency test and reviewer stays pending.
- New shared vocabulary reaches `main` only through decision 7, and no agent merges it.
- Arithmetic stays in the cohort code; the RDF view must not become a second calculator.
