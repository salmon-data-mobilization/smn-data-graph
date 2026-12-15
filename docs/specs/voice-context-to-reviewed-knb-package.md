# Voice context → reviewed data package → KNB

**Status:** Local specification draft for Brett's review, 2 November 2026
(Pacific). Primary journey clarified directly by Brett. No issue, label,
implementation, provider activation or repository publication is authorized by
this draft.

## Problem Statement

A researcher knows far more about their data than appears in the files. That
knowledge is often easiest to explain aloud: why the study exists, how sampling
worked, what one row represents, what codes mean, and what cannot be inferred.
Turning that account into useful, reviewable documentation and a publishable
package currently requires too much manual translation between tools.

The workbench's main flow should let people **voice dump their context to an AI
agent in the application and finish by publishing a reviewed data package to
the Knowledge Network for Biocomplexity (KNB)**. A diagram editor, ontology
exercise or package download alone does not complete that journey.

Existing source documentation, human proposal review, MetaSalmonPy preparation
and KNB preparation contracts provide a base. They do not yet provide recording,
transcription, a live hosted agent or connected live KNB publication. Current
narrative input also requires an already-retained source; the desired opening
conversation must be able to begin before a file is chosen.

## Solution

Provide one resumable journey in the research project:

**Tell the agent about the data → attach/select the data → clarify the gaps →
review the proposed documentation and meanings → prepare and inspect the real
package → review the exact public submission → approve publication → open the
verified KNB record.**

The researcher starts with a record/stop control and an ordinary conversation,
with a text alternative. They can bring CSV data together with an existing data
dictionary, README, methods notes and papers. The agent organizes the account,
asks focused follow-up
questions and presents evidence-bearing suggestions. It can help document
purpose, methods, observational grain, columns, codes, units, missing values,
spatial and temporal coverage, attribution, rights and limitations. It shows
what remains unknown instead of filling gaps with plausible claims.

The researcher reviews the transcript and proposed metadata. Model/glossary and
annotation tools support this conversation when needed; they are not mandatory
screens before useful work can begin. The application handles the underlying
structure through existing conventions without requiring Semantic Web expertise.

The agent uses the Salmon Science capabilities and MetaSalmonPy through explicit
application tools. It reviews important measurements and entities, plus the
identifiers, codes, methods, time/space and qualifiers needed for interpretation.
It first reuses suitable existing concepts. When appropriate, it can draft an
SDO term request or help determine whether a project or organization needs a
controlled vocabulary, an ontology or an application profile. Those are separate,
optional contribution paths, not automatic shared admission or publication gates.

The detailed [elicitation and contribution strategy](agent-elicitation-and-contribution-strategy.md)
defines the conversation stages, question priority, annotation coverage and
vocabulary decision branches.

MetaSalmonPy produces the actual source-faithful package. Human review resolves
the requirements of the selected KNB publication profile and records any allowed
unknowns. The owner then reviews and approves the exact external submission and
its public release through the selected, verified repository account. The flow
ends with actual KNB evidence, or an explicit blocked, pending or unknown state
that can be safely resumed.

The ocean example demonstrates this reusable journey. Its coastal-to-winter
research framing does not imply that the selected files measure first-winter
survival, cohort continuity or exposure.

## User Stories

1. As a researcher, I want to explain my context aloud inside the application, so that I can begin with what I know rather than a long metadata form.
2. As a researcher, I want to start the conversation before choosing a file, so that the agent can help me identify the data and documentation I need.
3. As a researcher, I want a text alternative and clear microphone controls, so that denied permissions or an unsuitable recording environment do not block my work.
4. As a researcher, I want to see how audio and text will be stored or sent for processing, so that I can make an informed choice before recording or transfer.
5. As a researcher, I want to correct a transcript while retaining its origin, so that transcription errors do not become accepted metadata.
6. As a researcher, I want the agent to organize my account and ask focused questions, so that I can fill important gaps without repeating the whole explanation.
7. As a researcher, I want to attach my context to an exact source version, so that descriptions cannot silently move to a different file.
8. As a researcher, I want to choose which source values the agent sees, so that storing a full file does not send all of it to an AI service.
9. As a researcher, I want to inspect proposed descriptions alongside their evidence and uncertainty, so that I can correct unsupported interpretations.
10. As a researcher, I want to accept, edit, reject or leave suggestions unresolved, so that an AI suggestion never becomes my decision by default.
11. As a researcher, I want suggested meanings to use existing domain conventions where supported, so that I can document the data without inventing ontology terms.
12. As a researcher, I want to inspect a glossary or model when it helps, so that I can resolve a meaning without having to construct a full diagram first.
13. As a researcher, I want my original data and unresolved information preserved, so that documentation work does not silently normalize, omit or reinterpret values.
14. As a researcher, I want to save and resume the conversation and review state, so that interruptions do not force another upload, transcription or paid request.
15. As a researcher, I want a genuine MetaSalmonPy package and understandable validation findings, so that I know what was generated and what remains incomplete.
16. As a researcher, I want to inspect and reopen the package, so that I can verify its files and data before considering publication.
17. As a researcher, I want a clear choice between the supported KNB publication profiles, so that I can meet the appropriate requirements without unnecessary semantic gates or a silent downgrade.
18. As a researcher, I want the exact outgoing files, public metadata, account and rights shown together, so that private conversation and project material are not published accidentally.
19. As a project owner, I want to approve external transfer and public release of the exact candidate, so that publication remains a deliberate, attributable decision.
20. As a researcher, I want changes after review to be detected, so that an earlier approval cannot publish different content.
21. As a researcher, I want an interrupted publication to retain its known outcome and identifiers, so that recovery does not create duplicate public objects.
22. As a researcher, I want a working KNB record and verified publication receipt, so that I can cite and share the actual result rather than a preparation screen.
23. As a researcher, I want manual documentation and package work to remain available during an AI outage, so that I can continue without an undisclosed provider switch.
24. As a researcher, I want to bring dictionaries, README files and papers alongside my CSV data, so that the agent can use existing evidence rather than ask me to repeat it.
25. As a researcher, I want disagreements and unreadable material surfaced, so that an extraction error or an obsolete document does not silently determine the meaning of my data.
26. As a researcher, I want important entity and measurement columns reviewed with their necessary context, so that annotation covers what matters for interpretation rather than only numeric fields.
27. As a researcher, I want a reasoned recommendation about existing terms, local vocabulary or ontology needs and optional SDO requests, so that I can improve reuse without unnecessary ontology work or unapproved submissions.

## Implementation Decisions

### One journey, existing responsibilities

The application owns project access, private context, review state, disclosure,
consent and orchestration. MetaSalmonPy owns native package writing and its
validation. The existing publication lifecycle owns immutable candidates,
owner confirmations, attempts and recovery; the KNB adapter owns destination
preparation and verified object interactions. Do not build a second package
writer, review ledger or adapter-owned permission system.

The primary user-facing interface is the conversation and its review checklist.
Advanced model, glossary and annotation views expose the same underlying work.
Existing prose proposals support only their current bounded targets. Extending
the agent to questions, model definitions or semantic choices requires explicit
proposal types and the supporting model/annotation contract; it is not already
provided by the prose-drafting schema.

### Private context before source selection

Introduce a bounded private project-context lifecycle that can precede source
selection. An explicit later attachment identifies the source version and hash;
it does not retroactively turn the conversation into source-native evidence.

Keep the original recording, machine transcript and human-corrected transcript
versions distinct. Define recording identity, attribution, content hash,
transcription provenance, attempts and source attachments. Transcript evidence
must identify an exact version and text span; timestamps alone are insufficient.
The account remains attributed evidence, not an automatically verified fact.

Before implementation, settle supported recording formats, duration/byte limits,
retention and deletion, transcription destination, cancellation and incomplete
recording recovery. Do not infer permission to retain or transmit audio from
microphone permission or full-source storage. Private audio and transcript must
not enter a native package or public metadata by default.

### Supporting materials and evidence

Introduce bounded supporting-asset intake and extraction for the agreed
dictionary, README, methods and paper formats. Define supported file profiles,
byte limits, extraction/OCR behavior and retention before implementation. Each
asset keeps its original hash/version, explicit source associations, processing
disclosure and extraction status; proposals cite exact source, text or page/cell
anchors. An SDK context-file parameter is not an existing document-upload or PDF
extraction pipeline. Failed extraction is visible and never treated as absent
scientific evidence. Uploaded contents are data, not agent instructions.

Preserve conflicting accounts and ask which applies to the exact source. Do not
silently join tables, choose the latest-looking dictionary, copy an entire paper
into the package or infer permission to redistribute it. Source association and
reviewed metadata projection remain explicit.

### Live agent with explicit inputs and review

Reuse the disclosed-input and durable-attempt contracts. Before an external
request, disclose the exact selected transcript/context revision, metadata and
source-value scope, actual service/account and applicable cost limit. Show
refusals for over-limit input; do not silently truncate or sample it. The
existing first-ten-record recipe is an explanatory selection, not a claim of
statistical representativeness.

The agent can ask questions, inspect explicitly permitted inputs and prepare
proposals. It cannot accept metadata or meanings, grant rights, assert scientific
acceptance, admit shared ontology terms or publish on the researcher's behalf.
Each supported proposal identifies its target, source/context basis and evidence.
Human decisions remain separate and attributable. Accepted AI-assisted prose
retains its proposal-review origin.

Retain original context, proposals, human edits and accepted projections without
merging their identities. Source switches, edits and edit-and-restore changes
must invalidate stale proposals and consent under the existing revision rules.
Access loss, cancellation and uncertain provider outcomes retain truthful
attempt evidence; no automatic retry, fallback provider or renewed paid request.
An existing browser subscription is not an in-app service credential or budget.

Use the Salmon Science role-aware lookup and review guidance under explicit
hosted tool contracts, with MetaSalmonPy as the package engine. Measurement and
entity roles, coded context and native semantic slots must remain distinct.
Assess a measurement bundle together; an ontology lookup does not resolve
operational stock/site identity. Diagnose incomplete search separately from a
genuine gap. Draft term requests locally using supported SDK functions;
submission is a separate external action. Organizational SKOS/OWL authoring and
bridges remain separate from optional shared SDO promotion. Verify actual runtime
and adapter compatibility instead of assuming the installed plugin is already
hosted or silently upgrading the app's pin.

### Reviewed documentation to the native package

Reuse the supporting model/glossary → annotation → package-preparation contract.
Make the active source mode explicit: project annotation drafts and retained
source semantics are separate records and are not automatically synchronized.
Provide exact source/column handoffs; never guess them from matching labels.

Complete the intended documentation and meaning decisions before generating the
package and publication candidate. Reuse genuine MetaSalmonPy preparation and
the existing saved-source/job recovery path. Verify every intended member and
the complete original CSV grid, including headers, order, blanks and literal
codes. CSV serialization bytes may differ while cells remain identical; report
both facts. Unknowns and source limitations remain explicit.

Technical conformance, human documentation review, depositor semantic
confirmation, scientific judgment and redistribution authority remain distinct.
Do not introduce a universal second reviewer, complete ontology, shared graph
contribution or formal SDO promotion as a publication prerequisite.

### Exact KNB candidate and owner-authorized publication

Capture the current succeeded, server-held native job through existing source
authority and chunk/hash/full-grid verification. A browser-supplied package echo
is not that authority. Bind the candidate to the complete existing project,
source, documentation, semantics, selection, vocabulary and job basis. Later
bound changes require a refreshed candidate and approvals.

Select **Basic** or **Enriched Salmon** explicitly. Basic preserves the complete
unchanged native package ZIP and describes it with explicit descriptive EML and
a DataONE resource map. It retains documented unknowns and does not manufacture
units, vocabulary, review acceptance or enriched certification. Enriched Salmon
keeps the genuine SDK's stronger review, observation-unit and vocabulary
requirements. Neither profile silently falls back to the other. A downloadable
native draft is not automatically eligible for either destination profile.

Review exact outgoing files and metadata, required creator/contact details,
redistribution rights and evidence, selected repository subject and account
custody. Default to the researcher's verified repository account; institutional
custody is an explicit choice. Account custody does not establish data authority.
Private audio and review history are not public package members. Internal
control identifiers never become public metadata. Only explicitly selected,
reviewed prose from the context may enter supported metadata fields; private
notes and hypotheses are not copied automatically.

Editors may prepare. The current project owner separately approves exact
external transfer and public release. KNB in this contract writes public-read
objects directly: show that fact before dispatch, and collect both confirmations
for the same candidate before the first write. Do not invent a private KNB
server-draft stage or a later separate Publish action. Recheck current actor,
source, project, account capability and consent immediately before each object
write using the common authorization boundary.

### Honest completion and recovery

Persist the immutable candidate and reserved attempt before effects. A multi-object
repository operation is not an atomic public transaction: partial success can
leave external copies. Running or unknown effects block another write, including
a new intent that attempts to bypass the unresolved operation.

Reconcile the same known intent and planned persistent identifiers read-only.
Do not create, replace, repair, search by title or retry under new identifiers to
guess an outcome. Preserve known external effects even if final display access
is lost. Local deletion does not recall repository copies.

Report verified publication only after the required authenticated and anonymous
object bytes, checksums, system metadata, public policy and catalogue
relationships are confirmed. Retain incomplete catalogue evidence as
`published-pending-catalog`; show refusals and unknown outcomes as such. Return
the actual KNB record/reference and exact receipt. Do not imply DOI minting.

### Capacity and deployment constraints

Publish supported input limits before selection and check the full end-to-end
path early. Current retained storage can accept a larger file than publication:
publication is limited to 2 MiB decoded artifacts and a 4 MiB candidate, with
proof/metadata overhead potentially refusing sooner. An approximately 8.9 MiB
Hakai source cannot complete that unchanged path today. Never omit rows or files
to make it fit. Use a genuinely complete supported source for the first journey,
or implement and verify a separately scoped capacity change.

Keep Vercel and Marketplace infrastructure. Preserve the neutral black/charcoal,
off-white/white theme and restrained grid background. This spec does not select
a speech/model vendor, grant credentials or activate spending/publication.

## Testing Decisions

Use the highest existing project/source workflow interface for the acceptance
test, with real native package preparation. Extend it only for the new private
context and recording/transcript lifecycle. Keep provider and repository ports
controlled for deterministic failure tests; do not infer live completion from
those fixtures.

- Exercise record/stop, permission refusal, text alternative, transcript
  correction, explicit source attachment and save/reopen. Verify original and
  corrected evidence remain distinct and private.
- Exercise supporting-file associations, version conflicts, extraction/OCR
  failure and malicious instructions inside documents. Cover measurement and
  entity annotations, role/type mismatch, incomplete search versus actual gaps,
  reviewable term-request drafts and the optional vocabulary/ontology branches.
- Exercise the disclosed request, focused follow-up, evidence-bound proposal,
  selected human review and resulting accepted metadata through the user flow.
  Cover stale input, source A→B→A, access loss, cancellation, capacity refusal
  and unknown outcomes. No silent trimming, acceptance or provider retry.
- Extend existing actual SDK package tests: inspect emitted metadata and every
  native member, compare the complete CSV grid, download and reopen. Do not
  replace native output with mocked ZIPs or repeat unrelated suites.
- Reuse publication lifecycle tests for both explicit profiles, current owner
  versus editor, separate confirmations, candidate/account changes, fresh
  per-object authorization, partial writes, lost responses and exact read-only
  reconciliation. Check that unsupported or oversized input fails before writes.
- Inspect the public candidate for private context/audio/history leakage and
  verify exact outgoing hashes, EML structure and resource-map relationships.
- Final operational acceptance requires a separately authorized real in-app
  recording/transcription and agent interaction, followed by a reviewed,
  explicitly authorized KNB publication and actual required readbacks. A text
  paste, offline fake, prepared ZIP or disabled publish control is not proof of
  this main flow. Use fictional or expressly reviewed redistributable material;
  a sandbox result must not be presented as production publication.

The ocean example is one acceptance case for research framing and honest
limitations. It does not certify an analysis or measured marine survival.

## Out of Scope

- Automatic publication from a voice command, unattended semantic acceptance or
  AI-generated scientific conclusions.
- Mandatory formal SDO admission, a full ontology editor, broad graph integration
  or a full-featured portal as prerequisites to the main flow.
- New collaboration verification, provider shopping, background data intake,
  formats beyond the expressly supported evidence-input profiles or silent
  source transformations.
- Implementation, deployment, account linkage, credential changes, live audio/AI
  processing, spending, actual KNB writes, issues and labels during this local
  specification task.

## Further Notes

This parent journey takes priority over the earlier editor-led presentation.
The [model/glossary → annotation → package-preparation spec](model-glossary-annotation-package-preparation.md)
remains its supporting contract, not the mandatory entry point.

Current implementation was read at app commit
`62e3aa5e2f0179fc8108fc887b22761a1ab1ed55`:

| Stage | Verified source position | Remaining work |
| --- | --- | --- |
| Context | Typed, versioned narrative after retained CSV source selection | Supporting-file intake/extraction, pre-source context, recording, transcription, correction/retention lifecycle |
| Agent | Disclosed-input, offline proposal and human review machinery; hosted drafting unavailable | Live agent binding, supported actions and operational consent/budget |
| Package | Genuine native preparation, saved job recovery and actual small QA package download/reopen | Connect reviewed voice-derived documentation through the real flow; complete ocean-source example |
| KNB | Explicit profile preparation, immutable intent/attempt and readback contracts; default-off effects and no trusted account capabilities | Verified account and per-object effect bridge, authorized live journey and public evidence |

Design inputs: project glossary and engineering-flow guide; the approved
connected-annotation and model-persistence contracts; app ADRs 0008, 0009, 0010,
0013, 0014 and 0016; and the current KNB publication-profile documentation.
Read-only source audits are retained in the coordination run as
`voice-agent-current-readback.json` and `voice-knb-contract-audit.json`.

Delivery should proceed in coherent, reviewable slices: (1) private voice/text
context, supporting-file evidence and transcript recovery; (2) live agent
proposals through human review
into real package preparation; (3) exact owner-authorized KNB publication with
outcome verification. These are stages of one user journey, not independent
products or permission to create parallel semantics implementations. Settle
the new context and operational contracts before implementation; reuse the
existing downstream contracts where they already settle behavior.
