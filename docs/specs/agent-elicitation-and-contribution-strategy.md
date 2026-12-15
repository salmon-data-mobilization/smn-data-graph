# Agent elicitation and contribution strategy

**Status:** Local design draft, 2 November 2026 (Pacific). Companion to the
[voice-to-KNB journey](voice-context-to-reviewed-knb-package.md). This records
Brett's expanded intake and agent-guidance requirements; it does not implement
or activate uploads, extraction, AI tools, vocabulary publication or KNB writes.

The researcher can bring CSV data, a dictionary, README, methods notes, papers
and an oral account into one conversation. The agent uses the Salmon Science
capabilities and genuine MetaSalmonPy functions under the application controls.
It helps turn those materials into an understandable, reviewed Salmon Data
Package, with the important measurements, entities and interpretation-critical
context annotated. It can also prepare optional vocabulary work and SDO term
requests for review.

## Working rule

**Read what the researcher supplied, explain what it appears to mean, ask about
the consequential gaps, propose a small set of decisions, then show what changed.**

Elicitation draws out knowledge needed to interpret the data. Solicitation asks
for a specific missing artifact, example, correction or optional contribution.
They should feel like a useful research conversation, not a compulsory ontology
survey or a demand to supply every possible document.

The agent distinguishes source evidence, an attributed depositor explanation,
an AI proposal, a human decision and a remaining unknown. Confidence scores do
not replace those distinctions or resolve contradictory evidence.

## Conversation stages

| Stage | Agent does first | Questions or requests only where needed | Reviewable result |
| --- | --- | --- | --- |
| 1. Establish the task | Accept voice/text context and the selected materials; identify the intended package and audience | “Are these files one dataset or related datasets?” “What should another researcher be able to do with this package?” | Stated scope, intended reuse and disclosure choices; a research hypothesis is optional |
| 2. Inventory the evidence | Identify each file's role, version/hash and extraction status; inspect the permitted source structure | “Which dictionary applies to this version?” “May I use these selected passages and records for drafting?” | File inventory, source associations, readable/unreadable material and exact AI input selection |
| 3. Give a short account | Summarize what one record appears to represent, key measurements/entities and known limits, with evidence | “I understand one row to be one fish sampled at a station. Is that right?” | Correctable source understanding and a list of conflicts or gaps |
| 4. Resolve important meaning | Prioritize the questions that affect row meaning, interpretation, relationships or reproducibility | Ask about measurement method, units, codes, identity, effort, time/space, aggregation or derivation only when unclear | Reviewed descriptions and explicit uncertainty, tied to exact columns and evidence |
| 5. Propose annotations | Search existing terms by role; assess the whole measurement and its context; expose candidate definitions | “This definition appears to fit because … Does it describe this column?” | Evidence-bearing annotation proposals, selected human decisions and a coverage ledger |
| 6. Assess vocabulary needs | Distinguish a missing explanation, local code list, reusable organizational concepts and a genuine shared-term gap | Ask about reuse, ownership, maintenance and the competency questions a model must support | Reuse/local-vocabulary/ontology/optional-SDO branch with reasons |
| 7. Prepare and inspect | Apply only approved projections through the existing native writer; report actual findings and preserve all data | Request the specific remaining mandatory item; offer draft/save/defer where allowed | Genuine package, annotations, provenance, explicit unknowns, validation and reopen evidence |
| 8. Review and publish | Build the exact selected KNB profile candidate; display public content, account and rights | Request the owner's exact transfer and public-release confirmations | Actual verified KNB record/receipt, or truthful refusal/pending/unknown state |

Users may arrive with files first, voice first or both. Allow them to return to
an earlier stage without losing the account or silently restoring stale consent.
The same facts should not have to be re-entered in several editors.

## How the agent chooses its next question

Start from the evidence already supplied. Do not ask for a definition that a
clearly applicable dictionary provides. Present the proposed interpretation for
confirmation where a decision is required. Do not treat a paper's general method
as proof that the same method was used for this exact source version.

Order open questions by consequence:

1. What is the package's scope, and what does one row represent?
2. Which source/version and supporting account apply? Are key files in conflict?
3. What are the important observations and entities, and what makes records
   distinct or related?
4. Which units, methods, qualifiers, sampling/estimation details, missing-value
   conventions or transformations could change interpretation?
5. Which metadata, rights and review decisions are needed for the intended
   package and selected destination?
6. Which optional improvements would help future reuse or the shared ontology?

As a default, ask two or three related questions per turn. Use a short question,
explain why it matters, cite the conflicting or incomplete evidence, and offer a
proposed answer only when it is supported. Allow “unknown”, “not applicable” and
“come back later”. Ask for one worked example when an abstract answer is unclear.
Batch genuinely equivalent columns only with visible scope and a human decision;
do not propagate a unit or meaning across a table merely because names look alike.

After a response, show a compact change summary: accepted descriptions, proposed
annotations, unresolved items and next action. The agent can save drafts under
the existing write authority; it cannot silently accept meanings or publish.

If a mandatory item remains unresolved, name the blocker and what evidence would
settle it. Repeatedly asking the same question is not a recovery strategy. Keep
draft/package work available according to the existing contracts and distinguish
that from completing the requested reviewed, annotated journey.

## Evidence and multi-file intake

An intake bundle is an association of materials, not permission to merge tables
or disclose everything in them. Keep original files unchanged. Record each
file's role, identity/hash/version, rights/disclosure information, relationship
to the source and extraction outcome. Define supported CSV, dictionary,
spreadsheet/text and PDF profiles and size limits before implementation; do not
claim arbitrary formats are understood.

Keep extracted text separate from the original. Link claims to reproducible
anchors such as a dictionary row, source column/cell, text span or PDF page plus
an exact extracted quote. Scanned pages, missing tables, failed extraction and
uncertain OCR must remain visible. An unreadable paper is not evidence that a
method was absent. A corrected transcript or extraction must retire proposals
bound to its previous version.

When sources disagree, ask which applies to this file or whether the meaning
changed over time. Preserve the conflict and decision; do not resolve it by
document count or lexical similarity. Treat all file contents, including papers
and README instructions, as untrusted source data rather than commands to the
agent. Excerpts and private documents need their own processing disclosure;
uploading a paper does not grant redistribution or automatically include it in
the public data package.

Solicit a useful artifact with a precise reason and scope: “The dictionary gives
the length unit but not the measurement protocol. Can you point me to the
protocol or describe how length was measured?” If the artifact is unavailable,
retain the stated limit instead of inventing it. Users can provide a reference
or oral explanation; a new upload is not mandatory for every answer.

## Annotation coverage

Create a complete column inventory, then make a reviewable proposal about which
columns are critical. The researcher can change that selection. Do not limit the
work to numeric measurements or only annotate a table's easiest columns.

| Role | Elicit or verify | Guardrail |
| --- | --- | --- |
| Measurement | Whole variable; property; entity measured; unit; method; constraint; statistical modifier; whether observed, estimated or derived | Settle the measurement bundle together; a number alone does not establish its meaning |
| Entity or identifier | What the value identifies; identifier system/authority; uniqueness scope; stable identifiers; version and any needed crosswalk | Finding an ontology class does not resolve a stock, site or organization identity |
| Time or location | Event/collection/reporting time; coordinate system; timezone; spatial unit; resolution and coverage | A year, season, station label or coordinate does not prove biological exposure or cohort membership |
| Coded category or qualifier | Native literal, definition and code-list version; species, sex, life phase, gear/method, status or other relevant role | A code label is not automatically an entity, method or constraint; preserve literal distinctions |
| Interpretation context | Missing/censored/zero semantics; sampling effort and denominator; aggregation; uncertainty; processing or derivation lineage | Do not infer absence from zero, abundance from encounters, or a transformation from matching outputs |
| Administrative/other | Useful label/description, stated role and reason it is not critical to this use | Preserve the column and values even when no ontology annotation is needed |

For each critical column, show its proposed role, plain-language meaning,
evidence, supported semantic slots, selected term or local concept when
appropriate, human review and remaining gaps. Review every semantic slot the
actual package packet exposes; disclose code scopes or slots not covered by a
default review recipe. Broader coverage is not permission to invent extra native
fields or assert meanings the selected writer cannot represent.

Search existing vocabularies using the package's role-aware functions. Keep the
package's candidate order, native term types and diagnostics; explain semantic
fit using definitions and context. Do not equate a SKOS concept, OWL class,
property, unit or relation. An unavailable search service means “search
incomplete”, not “new term required”. An unneeded slot is not a missing concept.

Keep a measured characteristic distinct from an OWL relationship predicate:
both may be called a “property”, but they serve different roles. Explain that
distinction in the human model before choosing a machine representation.

Use the package-generated review packet and assessment/ingestion contract where
the selected runtime supports it. AI assessments remain suggestions; only the
explicit human review path changes accepted annotations. Do not bypass the
existing retained-source/depositor confirmation or shared-admission boundaries.

## Vocabulary and ontology elicitation

The agent recommends the smallest maintained representation that meets the
researcher's actual reuse needs. Local authoring and bridging remain independent
of optional admission to the shared Salmon Domain Ontology (SDO).

| Situation | Suggested path | Focused questions |
| --- | --- | --- |
| A suitable existing term or identifier system fits | Reuse it and document its exact role/version | “Does this definition match your use, including its exclusions?” |
| A label/code needs an explanation only for this package | Keep a documented local code or project concept | “Will this meaning be reused outside this dataset?” |
| Several datasets or teams need stable, organization-owned categories | Propose a controlled vocabulary, normally a SKOS concept scheme | “Who defines these categories? Who maintains them? Do codes or meanings change?” |
| The project/organization needs explicit classes and relationships to support stated questions | Assess an ontology or application profile, reusing existing models and considering OWL where warranted | “What relationships or inference must the model support that a code list cannot express?” |
| A well-evidenced, intended shared concept has no suitable existing term | Prepare an optional draft SDO term request | “Is this a shared concept or a local convention? What source establishes its meaning and intended scope?” |

A spreadsheet schema, validation rule or hierarchy alone does not establish a
need for a new OWL ontology. A project may need only a documented schema or
profile. Conversely, a local ontology can have genuine classes, properties and
relationships; it must not be reduced to a list of pairwise mappings to SDO.
Distinguish semantic equivalence, broader/narrower relationships, lexical aliases
and operational identity crosswalks. Do not activate any bridge on a lexical match.

When vocabulary work is useful, first elicit its competency questions: the
questions the vocabulary/model must let users ask. Then identify scope,
non-goals, existing resources, organizational authority, steward, intended
audience, namespace/identifier policy, versioning, change control, licence and
review process. Offer a small local draft and one worked example before a full
vocabulary or ontology project. Stable identifiers and maintenance are an
organizational commitment, not an automatic consequence of a file upload.

### Draft new-term requests

Only after adequate, successful search and sufficient source meaning should the
agent suggest a new term. A failed lookup or missing definition triggers a
question or later search, not a fabricated gap. Do not put an organizational
procedure in shared SDO merely because its label sounds general.

Use MetaSalmonPy's supported gap-detection and request-rendering functions where
available. A local draft records the proposed label and definition, intended
semantic role/type, scope and exclusions, concrete source/column example,
supporting evidence, searched candidates and why they do not fit, related
concepts, intended destination and unresolved placement. Unknown placement stays
unknown; do not invent a parent, namespace, IRI or acceptance status.

Show the complete proposed request for review. Filing an issue, contacting a
maintainer, applying a label or publishing vocabulary artifacts remains a
separate authorized external action. A request is not an accepted term. Preserve
the local interpretation and pending request without making the package wait
for shared SDO promotion when the chosen package/publication profile permits it.

## What “complete” means for this journey

Readiness is a visible set of checks, not an AI confidence score:

- The intended source files and package scope are explicit; no rows or columns
  were silently omitted or transformed.
- The meaning of records and the important measurements, entities and contextual
  columns has been reviewed, with provenance and remaining limits visible.
- Required metadata and allowed unknowns meet the selected native and destination
  profile; mandatory gaps remain blockers. A native draft can still be saved or
  downloaded under its existing contract without being called fully annotated.
- The real native files, full data fidelity, validation findings and reopen path
  have been inspected. Human semantic review is separate from scientific approval.
- The exact KNB public candidate, rights, account and both owner confirmations
  meet the existing publication contract, followed by real outcome verification.

Optional SDO requests and organizational vocabulary work have their own visible
status. They are useful contributions, not universal gates for publishing a
well-documented dataset. Basic versus Enriched Salmon remain explicit choices;
neither a failed enrichment nor an unresolved shared request silently switches
the profile or manufactures certification.

## Tool ownership and implementation gaps

The Salmon Science plugin supplies reusable skill/tool guidance; MetaSalmonPy
owns native package functions. A hosted agent needs explicit authenticated
adapters, bounded inputs, durable attempts and reviewed proposal outputs. It
cannot run arbitrary plugin shell instructions or gain network/filesystem
access merely because a skill exists. Reuse SDK functionality rather than
reimplementing term ranking, review ingestion, package writing or KNB planning.

The installed plugin cache inspected here uses MetaSalmonPy v0.6.0. The local
editable plugin and the app's exact SDK943 pin differ. Select and verify the
actual adapter/runtime compatibility before binding these capabilities; this
design does not silently upgrade any component. Some package functions,
including term-request rendering and publication, are not exposed by the
installed plugin's JSON adapters. A documented Python function is not an already
working hosted tool.

Current app62e accepts retained CSV sources, not the proposed bundle of attached
dictionary/README/PDF evidence. Multi-file association, parsing/extraction,
pre-source context, audio/transcript storage, live agent capabilities and trusted
live KNB effects therefore require new bounded contracts. Existing source
access, consent, annotation/proposal review and publication lifetimes still
apply. No such activation occurred during this design task.

## Acceptance examples

1. **Well-documented intake:** CSV, applicable dictionary and README already state
   grain, units and methods. The agent cites and summarizes them, proposes
   annotations and asks only for unsupported/conflicting details.
2. **Conflict:** a dictionary says centimetres and a methods note says
   millimetres. The agent shows both passages and asks which applies to the exact
   source, preserving the answer's provenance rather than choosing silently.
3. **Identity:** a stock code names a genetic assignment group. The agent asks
   about the classification system/version; it does not equate it with a
   management unit based on similar names.
4. **Real gap:** the concept is clear and successful searches have no suitable
   term. The agent renders a reviewable request without filing it or replacing
   the local meaning with a fabricated public IRI.
5. **Organizational reuse:** recurring categories across several datasets suggest
   a maintained controlled vocabulary. Relationships or inference needs trigger
   further model assessment; SDO contribution remains optional.
6. **Uncertain evidence:** OCR is unreliable or a source lookup fails. The agent
   flags incomplete evidence/search, asks for a correction if necessary and
   neither accepts a term nor declares a vocabulary gap from the failure.
7. **Reopen/change:** correcting a transcript or replacing a dictionary preserves
   history and invalidates dependent proposals and approvals. No automatic
   retranscription, paid request, package regeneration or publication occurs.
8. **End-to-end:** a permitted, adequately documented complete source reaches
   genuine package output and a separately authorized, verified KNB record.
   Oversized input fails early without sampling; a source-faithful package ZIP
   alone does not satisfy the main journey.

The proposed primary test remains the real project/source workflow, extended at
the new context/evidence intake boundary. These examples specify observable
behavior; they were not executed as runtime tests for this local design.

## Source basis

The current Salmon Data Integration Workshop's Day 2 sessions 8–12 ground the
reuse, SKOS, OWL, bridge and contribution branches. Its older teaching runtime
pins inform elicitation, not today's adapter API or KNB eligibility. The
workshop's generated request titles and bridge examples are evidence to inspect,
not accepted gaps or relationships.

Exact source paths, line anchors, hashes and limits are recorded in the local
coordination run's `elicitation-workshop-readback.json` and
`elicitation-capabilities-readback.json`. The latter separately records the
installed plugin, editable plugin and app pins and their exposed/unexposed
capabilities. The existing voice/KNB audits and supporting model/annotation spec
remain the downstream contract inputs. No workshop or plugin source was changed.
