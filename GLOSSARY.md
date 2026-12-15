# Salmon Research Workbench

Shared language for research projects that connect salmon questions, source
evidence, data packages and reviewable graphs. These terms distinguish research
intent, recorded claims and decisions from permission to analyse or publish.

## Language

**Research project**:
A bounded research effort with a question, hypotheses, analytical framework,
selected sources and recorded decisions. Its scope does not itself establish a
scientific result.
_Avoid_: Workspace, when a single research effort is meant.

**Analytical framework**:
The stated question, hypotheses, intended comparisons, spatial and temporal
scales, and source inclusion or exclusion criteria for a research project. It
expresses research intent rather than a completed analysis or permission to
perform a transformation.
_Avoid_: Model, when only the research framing is meant.

**Source**:
Data or documentation from a stated origin, described with the available
version, meaning, access and reuse information. A source retains authority over
its reported content; discovery alone does not admit it to analysis or grant
redistribution rights.
_Avoid_: Package, when referring to the original evidence.

**Project source understanding**:
The accumulating descriptions, context and interpretations of a source within a
research project. This understanding can evolve without changing the original
source or establishing scientific acceptance.
_Avoid_: Original source, globally accepted meaning.

**Depositor narrative**:
An attributed explanation, in a depositor's own words, of a dataset's content,
collection, meaning and limitations. It is evidence of the depositor's account,
distinct from generated documentation or mapping proposals and subsequent human
acceptance.
_Avoid_: Generated summary, accepted mapping.

**Metadata proposal**:
A suggested README section or data-dictionary entry presented separately from
the original depositor narrative. A researcher reviews and can edit each item
before accepting it as package metadata; acceptance does not establish
scientific validity or permission to publish.
_Avoid_: Original narrative, validated fact.

**Proposal set**:
A collection of metadata proposals tied to the chosen source-file version and
saved explanation version used to prepare them. That binding identifies their
input evidence; it does not accept the proposals on the researcher's behalf.
_Avoid_: General source understanding, accepted package metadata.

**Needs review**:
The status of a retained, previously accepted description after its bound source
file or explanation changes. It preserves the earlier work without asserting
that the description remains current.
_Avoid_: Current acceptance, deleted description.

**Stale proposal**:
An unaccepted metadata proposal whose bound source file or explanation has
changed. It cannot be applied until regenerated for the current inputs.
_Avoid_: Needs review, when referring to previously accepted work.

**Explanatory data sample**:
A small selection of source data, with the full source in scope, used to help
describe the dataset and its columns. It supplies examples for interpretation,
not evidence of statistical representativeness or a scientific result.
_Avoid_: Representative sample, when no sampling basis supports that claim.

**Project sample**:
A retained subset of source data for private project review and drafting. It
does not replace the complete original source needed to regenerate a full
source-data package.
_Avoid_: Full source, complete dataset.

**Stored source version**:
A complete uploaded source retained privately for a project with its file
identity and version. It is distinct from the portion selected for AI drafting
and from a generated Salmon Data Package.
_Avoid_: AI sample, regenerated package.

**AI input selection**:
The specific explanation, metadata and source values disclosed for an optional
AI drafting request. It may contain a sample or a larger portion of the source;
storing the full source does not itself consent to sending it to a model.
_Avoid_: Full-source upload permission, model-processing consent.

**Observational grain**:
What one record in a table represents, including the entity or event and the
dimensions that distinguish records. It must be established from source meaning
and evidence, not inferred from the table's layout alone.
_Avoid_: Row layout, when the record's meaning is intended.

**Tidy derivative**:
A separately identified tabular artifact produced by an explicit, reviewed
reshape of source data. It retains its relationship to the original and the
reshape recipe; it does not replace the original or certify scientific meaning.
_Avoid_: Unchanged source, ordinary source-preserving export.

**Salmon Data Package (SDP)**:
A dataset exchange artifact carrying source data and their stated metadata,
provenance, semantic descriptions and reuse conditions. A package can remain a
draft with unresolved interpretations or rights.
_Avoid_: Analytical result, source authority.

**Package validation finding**:
A reported missing, unresolved or invalid part of a Salmon Data Package under a
stated technical check. It describes package conformance and is separate from a
human review decision.
_Avoid_: Review decision, scientific approval.

**Research graph**:
A derived network of research entities, assertions, evidence and relationships
organized for a project or corpus. Presence in the graph does not by itself
establish scientific acceptance.
_Avoid_: Authoritative source, central biological database.

**Assertion**:
A claim about an entity, value or relationship, together with its evidence and
attribution. Recording the claim does not mean it has been accepted.
_Avoid_: Accepted fact, when the claim is still a proposal.

**Bridge**:
A proposed or reviewed relationship connecting identifiers or concepts governed
in different contexts, with a stated relationship, scope and evidence. Acceptance
of the relationship alone does not authorize joining, pooling, normalization or
biological equivalence.
_Avoid_: Universal identity, permission to combine.

**Review decision**:
An attributable human judgment accepting, amending or rejecting particular
content on stated evidence. It applies to that content and review scope, without
approving unrelated analytical operations or publication.
_Avoid_: Confidence score, technical validation.

**Release**:
A named, versioned snapshot of selected packages or graph content with its
provenance and review records. A release can remain private and unpublished.
_Avoid_: Publication, upload.

**Publication**:
A deliberate external dissemination of specified content under stated access,
rights and attribution conditions. Preparing or checking a package or release
does not itself authorize publication.
_Avoid_: Release assembly, download.

**Local vocabulary**:
Terms and definitions governed for a project, application or organization, with
an explicit scope. A local definition neither changes a source's meaning nor
becomes a shared ontology term merely through local use.
_Avoid_: Shared ontology, when a local definition is meant.

**Shared Salmon Domain Ontology (SDO)**:
The jointly governed vocabulary of reusable salmon-domain concepts and
relationships for use beyond an individual project or organization. Contribution
follows its formal review process and is optional for local research.
_Avoid_: Project dictionary, when the shared ontology is meant.

**Project domain model**:
The research team's explicit account of the entities, properties, relationships
and rules that give its data meaning. It can contain unresolved interpretations
and does not itself establish a formal ontology or a scientific result.
_Avoid_: Source network, table schema, when conceptual meaning is intended.

**Project ubiquitous language**:
The terms, definitions and examples the team uses consistently within its stated
project context. Local agreement does not imply adoption by other organizations
or the shared ontology.
_Avoid_: Shared SDO, when the project's own language is intended.

**Model starter**:
A provisional model suggested from selected source information, with its origins
and uncertainties visible. It is a starting point for human editing and review,
not an accepted interpretation.
_Avoid_: Approved model, automatic ontology.

**Semantic annotation**:
An explicit description linking a dataset, table, column or reported code to its
stated meaning, using identified terms and recorded evidence. A suggested
annotation remains distinct from an attributable human acceptance.
_Avoid_: Automatic standardization, scientific validation.

**Graph contribution**:
Specified dataset descriptions, evidence and relationships made available for
discovery within a stated graph and visibility scope. A contribution does not
by itself publish the source data or establish that datasets can be combined.
_Avoid_: Contribution commitment, source-readiness brief, repository deposit.

**Discovery match**:
An explained relationship between datasets based on stated meanings, methods or
identifiers and their evidence. Exact identifiers, reviewed relationships and
unreviewed suggestions are distinct kinds of match.
_Avoid_: Biological equivalence, scientific combinability.

**Repository deposit**:
Specified files and metadata retained by an identified research repository under
its access and version conditions. A private or prepared deposit is distinct
from a final public release.
_Avoid_: Graph contribution, local package download.
