# Model/glossary → annotation → package preparation

**Status:** Local specification draft for Brett's review, 2 November 2026.
The connected workflow is approved; this draft records its delivery contract and
the remaining handoffs. It does not authorize implementation, deployment,
scientific acceptance or publication. No issue or label is created.

This is a supporting stage of the primary
[voice context → reviewed package → KNB journey](voice-context-to-reviewed-knb-package.md).
Researchers need not complete a model or glossary editor before starting that
conversation; these tools support the documentation and meaning review.

## Problem Statement

A researcher can define a question, edit a project model and glossary, describe
columns and prepare a Salmon Data Package. The steps must form a clear workflow:
the researcher needs to know which source, model and annotations a package uses,
which decisions remain unresolved, and what can be resumed after reopening.

Most underlying components already exist. The remaining problem is their
connection and the explanation of their different lifetimes, rather than the
absence of another editor or package writer.

The current application has two annotation paths. The Column annotations view
saves a project annotation draft used by the small-file preparation form. Hosted
Prepare uses separately saved retained-source semantics. Those records are not
automatically synchronized. Retained files also do not automatically become the
source-metadata records used by the project model's column picker. The interface
must make the active source and annotation path explicit and provide the bounded
handoff where required. It must never suggest that a saved interpretation has
already reached the package when it has not.

## Solution

Provide one understandable journey:

**Saved project and question → explicit source selection → shared model/glossary
→ exact-column annotations → saved draft or scoped depositor confirmation →
genuine MetaSalmonPy preparation → inspected draft package → reopen/resume.**

The diagram and glossary edit one private project domain model. A model is the
team's account of the entities, properties and relationships relevant to its
question; it may contain uncertainty. Annotation is a separate, explicit choice
about a source column's meaning. A project concept supplies context and evidence,
not an automatically accepted ontology term.

The workbench identifies whether preparation uses a locally reselected file or a
complete retained source. It shows the exact current basis and uses the existing
contract for that mode. A structurally sound package can be downloaded as a
clearly labelled draft while strict metadata or semantic gaps remain visible.
Hard failures never produce a successful package. Reopening restores the saved
work and explains the next required source or consent action.

Authors with existing project write access may save, validate and export their
own drafts. Peer feedback, technical validation, scientific judgment, formal SDO
admission and publication remain distinct decisions. Formal shared SDO
contribution is optional for local research.

## User Stories

1. As a researcher, I want to start from my saved question and selected sources, so that modelling remains tied to the investigation.
2. As a researcher, I want to choose the source and exact native columns to inspect, so that no source values are scanned or copied without my choice.
3. As a researcher, I want a model starter based only on my selected columns, so that I can begin modelling without treating suggestions as established meanings.
4. As a researcher, I want to edit concepts, definitions, evidence, uncertainty and alternatives in ordinary language, so that I do not need Semantic Web expertise.
5. As a researcher, I want the diagram and glossary to edit the same model, so that their definitions cannot diverge.
6. As a researcher, I want stable project-local concept identifiers, so that renaming a concept does not silently replace its references.
7. As a researcher, I want undoable model edits and explicit deletion of dependent relationships and bindings, so that I can revise the model without leaving dangling references.
8. As a researcher, I want to distinguish layout movement from a change in meaning, so that I understand both semantic changes and any conservative project-revision checks.
9. As a researcher, I want each model-to-column binding to identify its source, column and available hash, so that I can inspect its evidence and detect a changed source.
10. As a researcher, I want the active preparation mode and source version to be clear, so that I know which annotations will be used.
11. As a researcher, I want an explicit handoff from a selected model binding to the matching source-column annotation context, so that I do not repeat source selection or accidentally annotate another file.
12. As a researcher, I want to choose supported existing terms by role and inspect their definitions and origins, so that a unit, property or entity is not chosen from a label match alone.
13. As a researcher, I want unknown or unsupported meanings to remain unresolved, so that the interface never invents vocabulary or biological equivalence.
14. As an author with project write access, I want to save and reopen my annotation draft, so that peer feedback is not a prerequisite for preserving useful work.
15. As a depositor using a retained source, I want saving a draft and confirming my dataset-specific interpretation to be separate actions, so that a draft is not mistaken for confirmation.
16. As a researcher, I want stale decisions and their history retained but clearly marked, so that earlier work is neither lost nor silently treated as current.
17. As a researcher, I want to review the exact source, selected annotations, metadata, lexical defaults and provenance before processing, so that consent applies to the inputs I can see.
18. As a researcher, I want changes, navigation and uncertain save outcomes to retire dependent consent and results, so that an earlier request cannot replace my current work.
19. As a researcher, I want the actual MetaSalmonPy writer and validation findings, so that a preview or application receipt is not substituted for a genuine package.
20. As a researcher, I want the native dictionary and complete source grid checked, so that selected annotations are delivered and my original values are preserved.
21. As a researcher, I want a structurally sound but incomplete package identified as a draft, so that I can continue working without a false publication-readiness claim.
22. As a researcher, I want hard failures and unsupported choices explained without successful output, so that no coercion, truncation or fallback hides a problem.
23. As a researcher, I want to download only the intended native files and disclosed provenance, so that private model evidence, account identifiers and execution history do not leak into the package.
24. As a researcher, I want to reopen the project and package and resume from their actual saved state, so that I do not repeat completed processing or rely on expired consent.
25. As a project owner, I want contribution policy and release decisions to retain their existing controls, so that draft preparation does not change sharing or fulfil a commitment automatically.
26. As a researcher, I want an optional brief to include only explicitly selected and previewed fields, so that it does not silently disclose my model, hypotheses, annotations or notes.

## Implementation Decisions

1. **Reuse the current owners.** The application owns editing, project revisions,
   source selection, permissions, consent, result lifetime and download controls.
   MetaSalmonPy owns the canonical Salmon Data Package writer and validation
   semantics. The graph engine and plugin retain their existing separate roles.
   No demonstrated gap requires a new generic package API or a second writer.

2. **Keep one private conceptual model.** Diagram, glossary and forms operate on
   the existing project model and immutable edit history. Model identifiers stay
   local application identifiers. Definitions, evidence, uncertainty,
   alternatives and conceptual relationships are not formal ontology axioms or
   accepted shared relationships. A starter creates no inferred relationship or
   accepted interpretation.

3. **Use existing project persistence.** Save the model and project annotation
   draft through the existing authenticated project transaction and revision
   checks. Preserve older projects that omit these optional records. Do not
   introduce another glossary, model history or review authority. Retained
   semantic decisions remain in their existing source-bound history and source
   workspace lifetime.

4. **Make the handoff explicit.** Name the active source mode and annotation
   record before editing or preparation. When a model binding refers to a source
   metadata record, resolve an exact source/column/hash association using the
   existing binding and source contracts. A retained source does not silently
   become a project catalogue entry. Missing or ambiguous association requires
   explicit selection or a clear blocked state, not a match inferred from a
   filename, column label, diagram position or biological label.

5. **Do not merge annotation authorities implicitly.** A project annotation
   draft and a retained-source semantic history are distinct records. Opening
   Column annotations must not imply that its draft is already active in hosted
   Prepare. Any offered handoff must show its exact source basis and require the
   existing save and confirmation actions for the destination mode. Do not copy
   a confirmation flag, manufacture a review event or create a parallel
   confirmation system.

6. **Bind explicit choices to their evidence.** Preserve source identity and
   digest, native column ordinal/header, the relevant project model meaning,
   vocabulary identity and revision basis. Retained preparation also keeps its
   current project, workspace generation, selection, documentation and semantic
   revision checks. A source of unknown digest remains unpinned. Model concepts
   provide context; only separately selected, supported vocabulary terms enter
   native semantic fields. Unknown terms and meanings stay unresolved.

7. **Preserve draft versus confirmation policy.** Authors with existing write
   access may save and prepare their own supported project annotation drafts.
   The retained semantic path still requires a separate current depositor
   confirmation for confirmed semantic projection. Clean unconfirmed retained
   input may use the existing explicit prose-only route. Unsaved or unverified
   semantic changes must not silently fall back to that route. Confirmation is
   dataset-scoped and does not admit a shared graph relationship.

8. **Keep meaning and request lifetime distinct.** Layout is excluded from
   canonical model meaning. That does not exempt it from project dirty-state,
   revision, access or current-request checks: saving a layout change can still
   require renewed confirmation or consent under the existing retained contract.
   Explain the reason. Editing and then restoring a semantic value does not
   resurrect an earlier confirmation or processing consent. An unknown save
   outcome requires explicit reload before dependent processing.

9. **Use one canonical preparation boundary.** Route the current explicit
   projection to the pinned MetaSalmonPy writer already used by the selected
   mode. Preserve current versioned request/result compatibility and all input,
   history, job and output limits. The server resolves saved retained state;
   client digests or selectors are not authority. This slice changes no package,
   vocabulary or graph pin and creates no new generic endpoint.

10. **Check the emitted artifact, not just the request.** Compare native
    descriptor/table/dictionary fields against the selected projection and
    compare every decoded source header, cell and row order against the selected
    complete grid. Keep source-byte identity separate from CSV serializer-byte
    equality. Refuse unsupported typing or output changes rather than coercing,
    normalizing, sampling or silently repairing source values. Resource paths
    must follow the pinned native contract and agree with the descriptor.

11. **Report outcomes truthfully.** Successful draft output requires the
    existing structural, source-preservation and annotation-delivery checks.
    Strict metadata/semantic gaps may remain visible on a valid draft. A hard
    native, structural, fidelity, binding or authorization failure returns no
    successful package. Parsing, confirmation, strict validation, rights,
    scientific acceptance and publication remain separate statuses.

12. **Keep processing and disclosure explicit.** Fresh consent is specific to
    the current saved inputs and selected processing mode. Storing a file is not
    consent to model processing; no live AI service is added. Native downloads
    exclude private model identifiers/evidence, actors, project/workspace/job
    identifiers and private decision histories. Separately selected public
    metadata and provenance remain inspectable. A field allowlist does not
    guarantee that authored free text is safe to disclose.

13. **Resume through the existing lifecycle.** Reopening restores saved project
    model/glossary and the appropriate annotation record. The transient path
    requires the same-hash file to be selected again. The retained path reads its
    original saved source and uses existing job recovery when eligible; it does
    not require another upload or start a worker merely to read a completed job.
    Reopening does not restore earlier processing consent, private in-memory
    bytes or an unverified successful result.

14. **Keep preparation separate from release.** The owner retains contribution
    commitment and review-date approval. Editors may propose within the existing
    contract. Review expiry never publishes. Brief export remains independently
    selected, fully previewed and consented. Package preparation is not a graph
    contribution, repository deposit or public release.

## Testing Decisions

Use the highest existing observable seam: **the actual workbench journey from
saved project/model and explicit source selection, through annotations and
reopen, to genuine preparation, downloaded native files and resume.** Reuse its
existing persistence and preparation boundaries. No new test-only public API is
proposed.

The necessary separate real boundary is MetaSalmonPy's emitted package. A mock
worker response can exercise browser lifetime controls; it cannot prove native
annotation delivery, data fidelity, source pin or package reopening. Keep that
limitation explicit.

| Observable case | Required evidence |
| --- | --- |
| Shared model/glossary | Editing a definition through either surface changes the same saved model; undo/reopen preserve stable references. Invalid or dangling models refuse without partial writes. |
| Explicit starter and bindings | Only deliberately selected source columns seed the draft. No raw values, inferred relationships, ontology IRIs or hidden columns are introduced. Missing/changed source and column references refuse or require reselection. |
| Meaning versus layout | Layout movement preserves canonical semantic meaning. Existing project revision and request controls still apply; a test must not assume that package consent survives a project save. |
| Visible active annotation route | The researcher can tell whether preparation uses the saved project draft or retained semantic history. No annotation or confirmation is silently copied between them. |
| Source/model/vocabulary change | A changed hash, column, model meaning, vocabulary or relevant saved basis retires dependent confirmation/results. Restoring a previous value does not revive old consent. |
| Draft and confirmation | Saving a project draft permits supported author-draft preparation. Saving retained semantics alone does not pretend to be depositor confirmation. Clean unconfirmed prose-only operation is explicit; dirty/unverified state does not fall back. |
| Native semantic delivery | A real pinned writer emits exactly the intended selected dictionary/metadata fields, including lexical defaults for unselected columns. Missing, altered or rehashed conflicting output is rejected. |
| Complete data fidelity | Preserve headers, row order, leading-zero identifiers, literal NA-like strings, blanks, quoted commas, multiline cells and zero. Distinguish faithful CSV reserialization from altered data. |
| Typed choices and failures | Supported typed annotations pass their actual native contract. Invalid typing, implicit value conversion, structural errors and misdelivered annotations produce no successful files. |
| Draft outcome | Structural and source checks pass while unresolved strict findings remain honestly visible. Download does not imply scientific, rights or publication approval. |
| Asynchronous lifetime | File/model/project/source changes, navigation, sign-out, denied access and unknown saves prevent an earlier completion from replacing current work or restoring consent. Failures retain useful edits and exact error boundaries. |
| Reopen and resume | Actual saved model/annotation state reopens. Transient mode asks for the same-hash file; retained mode reuses its current saved version and eligible job without regeneration. A downloaded package opens through the genuine package reader without changing its files. |
| Disclosure | The actual ZIP contains only its permitted native/provenance inventory, without private execution/model/history fields. Optional brief preview equals its download; changed selections revoke its confirmation. |

Existing model, annotation, preparation-race, workspace-lifetime, native export,
retained semantic and package-transport tests supply prior art. Prefer behavior
and actual artifacts over private-helper call counts. Use synthetic fixtures and
disposable persistence for regression cases. Hosted acceptance is a distinct
layer and must name the tested deployment/source and any simulated boundaries.
No full live collaboration acceptance is required for this slice at present.

Review Specification and Standards separately. Specification checks the approved
behavior, failures and scope. Standards review also uses the engineering-flow
guide: keep related source/meaning knowledge together, keep callers simple and
avoid a second writer or duplicated authority. Passing checks alone do not close
either review.

## Out of Scope

- New SKOS/OWL authoring, ontology-term minting, mandatory shared SDO promotion,
  or acceptance of biological identities and bridges.
- Joining, pooling, normalization, transformation, inference, survival estimates
  or any other executable research operation approved merely by annotation.
- Shared/public graph admission, a populated public catalogue, general graph
  querying or plugin integration.
- New source-retention or AI-drafting products, new processing permissions,
  live model/provider calls or Tern experiments.
- Live KNB/Zenodo deposit, DOI creation, public sharing or publication approval.
- New collaboration roles, invitations or full hosted collaboration verification;
  existing access controls and relevant refusal regressions remain required.
- Dependency/pin changes, new databases, automatic schema migration, provider
  settings, credentials, origins, aliases or deployment.
- Issue creation/publication, triage labels, person review requests or contact.

## Further Notes

This is a synthesis of the approved author-draft workflow and existing contracts,
not a fresh interview, implementation plan or duplicate backlog. The existing
model, glossary, annotation and native writer components are baseline work to
reuse. Current-mode handoffs and clear user-visible state are the delivery
frontier; older bounded checks do not prove that every hosted connection exists.

The proposed test boundary reuses the settled workflow and interfaces. There is
no new seam requiring a design decision in this local draft. Brett can review the
draft before any decomposition or implementation. Do not publish it or apply
the skill's tracker label without a later explicit instruction.

Evidence anchors checked for this draft:

- [Project glossary](../../GLOSSARY.md) and [engineering-flow guide](../agents/engineering-flow.md).
- [Approved connected-annotation contract](/Users/brettjohnson/code/smn-data-graph/runs/20261024T0300Z-codex-coordination/connected-annotation-tickets-20261025/contract.md), including the settled policy that authors may save, validate and export their own drafts.
- [Private model and persistence contract](/Users/brettjohnson/code/smn-data-graph/runs/20261024T0300Z-codex-coordination/no-code-workshop-assessment-20261025/model-persistence-contract.md). Its earlier unresolved review authority is qualified by the later author-draft decision above; it does not create a new accepted-model state.
- [Retained column confirmation ADR](/Users/brettjohnson/code/hub-worktrees/workbench-ocean-preview/docs/adr/0013-retained-column-confirmation.md) and [procedure/population compatibility ADR](/Users/brettjohnson/code/hub-worktrees/workbench-ocean-preview/docs/adr/0014-retained-procedure-identifiers.md). Existing richer contracts are preserved, not expanded by this column-focused slice.
- [Active app entrypoints](/Users/brettjohnson/code/hub-worktrees/workbench-ocean-preview/docs/entrypoints.md), inspected at exact app source `62e3aa5e2f0179fc8108fc887b22761a1ab1ed55`; graph documentation checkout `4fc51b719cc69da167293f867009b171c278fb36` retains pre-existing local documentation changes.
- [Current app handoff audit](/Users/brettjohnson/code/smn-data-graph/runs/20261024T0300Z-codex-coordination/ocean-example-20261102/spec-preparation/model-annotation-package-current-readback.json) and [native/test-boundary audit](/Users/brettjohnson/code/smn-data-graph/runs/20261024T0300Z-codex-coordination/ocean-example-20261102/spec-preparation/annotation-package-test-seam-audit.json).

No implementation changes or new test execution were performed for this
specification. The broader package/ocean-preview goal remains active and is not
declared complete by this document.
