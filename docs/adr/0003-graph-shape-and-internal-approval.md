# ADR-0003: Graph shape, internal-use approval and candidate terms

- **Status:** accepted 2026-12-04. It records Brett Johnson's rulings of that date. Details marked *implementation* are the drafter's and may change in review.
- **Builds on:** [ADR-0002](0002-cohort-evidence-and-graph-home.md). The consequences below say how it changes ADR-0001 D6 and `architecture.md` §11.

## Context

This repository is the data layer of a harness that integrates salmon data safely, rigorously, accurately, comprehensively and autonomously. The design is neurosymbolic: language models read sources and propose recipes, mappings and tests; pinned vocabularies, ontology reasoning, validators and deterministic builders check and execute them.

ADR-0001 D6 admits a critical graph assertion to the reviewed view only after a person accepts it. With no human answer key and many sources, that gate would admit almost nothing. The [guarded Chilko pilot](../release.md) showed that deterministic checks can refuse an invalid comparison before a model sees any value.

## Decisions

1. **Trace every result.** An agent can trace any result from its versioned estimand, through its derivation, to the exact source rows and to an assessment for a named use.
2. **One numeric authority.** Deterministic code over Parquet, the cohort Python and DuckDB, computes every value. SPARQL does no arithmetic, and no model types a number.
3. **RDF carries meaning.** RDF generated from the same tables and definitions records meaning, identity, provenance and discovery: what is defined, asserted or disputed. A shared type helps find candidates; it does not establish identity, comparability, independence or permission.
4. **Test the ontology with questions.** Each meaning used in integration has a competency question with a positive case and a near-miss that must not pass, under declared reasoning rules. *Implementation:* the tests run in CI.
5. **Guard requests.** A language model turns a question into a typed request. Tools decide what can be computed. The host decides what a recipient may see, and enforces holds before any value is retrieved.
6. **Approve mappings for internal use by test and accepting review.** A mapping or semantic join is approved for internal use when its competency test passes and a model from a family other than its author's accepts it on review. The assertion records the test, the reviewer, the verdict and the date. A rejected or unreviewed mapping stays pending and enters no release. Internal approval is not publication approval: Brett approves each public release.
7. **Candidate terms live on branches.** Agents may add candidate terms to `salmon-domain-ontology` on branches, never on `main` (*implementation:* named `candidate/<slug>`). A mapping to a candidate term, kept with the package or graph, pins the branch and commit and is labelled candidate; public releases use released terms only. When an agent reuses a candidate term for a second, independently governed agency, it opens a pull request to `main` with both agencies' evidence. Before merge, the pull request needs review by the Research Data Alliance (RDA) salmon interest group and Brett's approval of the new shared term. Agents do not merge it.
8. **Cited claims are statements with evidence.** "A paper reports X", "a release computes X" and "a check reproduces X" are distinct graph statements, each with its passage or selector and its evidence; `reports`, `supports`, `contradicts` and `reproduces` stay apart.

## Consequences

- Decision 6 replaces ADR-0001 D6's person gate only for internal use of mappings and semantic joins. Other D6 assertions, such as rights, licence or access claims, keep their existing gate. D6's ledger, criticality floor and pending statements remain.
- For a public release, Brett's approval is the person gate of ADR-0001 D6 and `architecture.md` §11. The release lists the mappings it uses, with their tests and reviews.
- New shared vocabulary reaches `main` only through decision 7.
- Arithmetic stays in the cohort code; the RDF view must not become a second calculator.
