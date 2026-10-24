# salmongraph interfaces (v0.1.0, 2026-10-23)

This is the contract between the salmongraph modules, so engineers can build
them in parallel. ADR-0001 wins over this file, and this file wins over a
module's guess. Each stub's docstring has the full detail; this file has the
names, signatures, files and graphs that more than one module depends on.

To change something here, change the code and this file in the same commit,
and say so in your result. `tests/test_foundation.py` fails if a stub's public
name is missing from this file.

## 1. Status

| Module | State | What it does |
|---|---|---|
| `config` | **working** | IRI layout, namespaces, `SALMONGRAPH_*` settings |
| `iri` | **working** | minting helpers for every layout entry; slugs; guards |
| `vocab` | **working** | `VocabIndex`: smn + gcdfo + PSC CV at recorded pins; the IRI guard |
| `graph` | **working** | `GraphBuilder`: quads in named graphs, literals, RDF 1.2 reifiers |
| `io.det` | **working** | sorted N-Quads / TriG, gzip mtime 0, canonical JSON/CSV, sha256, portable paths |
| `provenance` | **working (minimal)** | D6 marks, review status, agent and activity nodes, corp: profile terms |
| `spec` | **working (bounded v1)** | local schema/YAML parsing, deterministic CURIE expansion, semantic/vocabulary validation; no source fetch or review decisions |
| `executor` | **working (bounded)** | private deterministic dataset build, genuine SDP round trip, graph compiler, observation Parquet, validation and review queue |
| `identity` | stub | authority nodes, published membership, crosswalks, selection sets |
| `combine` | **partial** | guarded corpus path and verified dataset loading; corpus assembly/shared graphs/cross-source checks remain stubs |
| `shapes/`, `validate` | **working (bounded)** | local SHACL + original-quad structural gates; not scientific approval |
| `review` | **working (bounded)** | pending queues; content-keyed append-only decision ledger; decision application; reviewed/full views; legacy RDF 1.1 conversion |
| `ledger` | **working** | run ledger: per-run JSON records, derived `runs/ledger.csv` |
| `catalog` | stub | VoID + DCAT for releases and graphs |
| `release` | stub | `dist/corpus-<version>/` and `releases/<version>/manifest.json` |
| `serve.sparql_server`, `serve.mcp_server` | stub | read-only SPARQL; MCP tools |
| `publish.schemaorg`, `publish.knb`, `publish.zenodo` | stub | JSON-LD; KNB dry-run plans; Zenodo metadata (no uploads) |

Every stub raises `NotImplementedError` when called, not when imported.

## 2. Rules every module follows

- **Never hard-code the base.** Build every corpus IRI with `salmongraph.iri`.
  Read namespaces from `config.current().ns` or pass `cfg=`.
- **Never invent a vocabulary IRI.** Every smn, gcdfo and PSC IRI must be
  declared at its pin: build with `GraphBuilder(vocab)` and call
  `assert_vocab()` before writing. Nothing goes under `def:` (read-only
  legacy prefix of the NuSEDS graph).
- **Determinism.** Same inputs, same bytes. Write RDF only through `io.det`
  (or the builder's writers), JSON with `io.det.write_json`, CSV with
  `io.det.write_csv` after sorting rows. Dates come from inputs or an explicit
  `build_date` argument (YYYY-MM-DD), never the wall clock. No absolute paths
  in outputs: use `io.det.portable_path`. Blank nodes only via
  `GraphBuilder.bnode(key)`. Parquet is written with pyarrow, zstd, rows
  sorted by their IRI key; its bytes are stable for a fixed pyarrow version,
  which the manifest records.
- **D6.** Anything a source does not state is marked with
  `provenance.mark_derived` or `provenance.mark_statement` (section 6).
- **Licensing (D2).** Unconfirmed redistribution never reaches a public
  release (`spec.DatasetSpec.public`).
- **Secrets.** Never read, print or store credentials; publication modules
  only prepare plans (section 9).

## 3. Configuration (`salmongraph.config`)

| Variable | Default | Meaning |
|---|---|---|
| `SALMONGRAPH_BASE` | `https://w3id.org/salmon-demo-corpus/` | instance base (provisional, ADR-0001 D10; proposal `https://w3id.org/smn/data/`) |
| `SALMONGRAPH_PROFILE_BASE` | `<BASE>profile/` | corpus profile terms, prefix `corp:` (proposal `https://w3id.org/smn/profile/corpus/`) |
| `SALMONGRAPH_SDPV_NS` | `<PROFILE>sdp/` | SDP vocabulary properties, prefix `sdpv:` (provisional: see 3.2) |
| `SALMONGRAPH_SMN_TTL` | `~/code/salmon-domain-ontology/salmon-domain-ontology.ttl` | smn flat build |
| `SALMONGRAPH_GCDFO_URL` / `SALMONGRAPH_GCDFO_TTL` | raw `main` URL / unset | gcdfo source / local file instead |
| `SALMONGRAPH_PSC_URL` / `SALMONGRAPH_PSC_TTL` | `https://w3id.org/psc/vocab/psc-vocabularies.ttl` / unset | PSC CV source / local file instead (e.g. a clone's `public/psc-vocabularies.ttl`) |
| `SALMONGRAPH_VOCAB_CACHE` | `data/raw/_vocab/` | download cache (git-ignored) |
| `SALMONGRAPH_OFFLINE` | unset | `1`: no network |

```python
config.ROOT: Path                         # repository root
config.Config(base=..., profile_base=None, sdpv=None)   # frozen, validated
    .ns -> dict[str, str]                 # STATIC_NS + corpus, id, corp, sdpv
    .legacy_ns -> {"def": ...}            # read-only
    .prefixes -> dict[str, str]           # ns + legacy, sorted: the serialisation map
    .excluded_subtrees -> tuple[str, ...] # what the guard never treats as terms
config.current() -> Config                # innermost override, else the environment (cached)
config.override(cfg=None, **fields)       # context manager; fields are NOT merged with env
config.reset() -> None                    # re-read the environment next time
config.BASE, .PROFILE, .SDPV, .NS, .PREFIXES   # dynamic module attributes
config.SMN_NS, GCDFO_NS, PSC_VOCAB_NS, PSC_CONCEPT_NS, PSC_SCHEME_NS
config.SMN_DATA_SUBTREE, SMN_PROFILE_CORPUS_SUBTREE
config.DATASET_GRAPH_PARTS, SHARED_GRAPHS, RESERVED_SLUGS, LAYOUT
```

A `Config` refuses a base that contains a vocabulary namespace (it would
switch the guard off), a base under gcdfo or the PSC CV, and a profile base
equal to the base.

### 3.1 Prefixes

The fixed prefixes (`config.STATIC_NS`) keep exactly the IRIs of
`pipelines/corpuslib.NS` (rdf, rdfs, xsd, owl, skos, dcterms, dcat, prov, qb,
csvw, sosa, schema = `https://schema.org/`, foaf, geo, wgs, iop, smn, gcdfo,
obo, unit, qk, sssom, dwc, dqv, oa) and add pav `http://purl.org/pav/`, void
`http://rdfs.org/ns/void#`, semapv `https://w3id.org/semapv/vocab/` (as
metasalmonpy's SSSOM code), qudt `http://qudt.org/schema/qudt/` and psc
`https://w3id.org/psc/vocab/concept/`. Configurable: `corpus` = BASE (the
architecture's `data:`), `id` = BASE + `id/`, `corp` = PROFILE, `sdpv`.

### 3.2 The `sdpv:` namespace

metasalmonpy defines **no RDF namespace** for the SDP: its `sdp:` keys
(`sdp:columnRole`, `sdp:termIri`, `sdp:termType`, `sdp:unitIri`,
`sdp:unitLabel` in field `custom` blocks; `sdp:table`, `sdp:requirement` and
others in the schema files) are JSON keys, never bound to an IRI, in
metasalmonpy 0.6.0 or metasalmon. So `sdpv:` is provisional and sits in the
corpus profile until smn-data-pkg or smn publishes one (architecture.md 18,
question 3). Before minting an `sdpv:` term, check these, which already fit
most needs:

| Need | Reuse |
|---|---|
| column of a table | `csvw:column`, `csvw:name`, `csvw:title`, `csvw:datatype` |
| unit of a column or observation | `qudt:unit` (as the NuSEDS pipeline does) |
| observed property of an observation | `sosa:observedProperty`; `qb:measureType` in a Data Cube |
| numeric result | `sosa:hasSimpleResult`, or the measure property in a Data Cube |
| standard uncertainty | `qudt:standardUncertainty` |
| method | `sosa:usedProcedure` (gcdfo method concepts, ADR-0001 D13) |
| variable decomposition | `iop:hasProperty`, `iop:hasObjectOfInterest`, `iop:hasConstraint`, `iop:hasStatisticalModifier` |
| concept measured by a component | `qb:concept` |

The bounded compiler uses `qb:concept` on a source-local column/variable and
an explicit brood/return-year Data Cube component. It does not mint a generic
`sdpv:` term for estimate type, age notation, CV or interval bounds: those stay
in the saved spec, SDP and Parquet with an explicit RDF gap where necessary.
Any future `sdpv:` term needs a stated reason and a declaration here before use.

## 4. IRI layout (`salmongraph.iri`)

All helpers take `cfg=None` (current configuration). Names (kind, authority,
slug, mapping set, scheme) are lower-case kebab tokens, checked and never
altered; make one from free text with `iri.slug()`. Values (local IDs,
versions, keys, column names, code values) are percent-encoded per segment
with `iri.segment()`, reversibly (`iri.unsegment()`); unreserved characters
pass unchanged, so `ident()` equals `corpuslib.ident()` for IDs like `7`,
`SEL-21-02` or `fraser-chilko`.

| Thing | Helper | Path under BASE |
|---|---|---|
| identity node | `ident(kind, authority, local_id)` | `id/{kind}/{authority}/{local}` |
| dataset release | `dataset(slug, version)` | `dataset/{slug}/{version}` |
| distribution | `distribution(slug, version, name)` | `dataset/{slug}/{version}/dist/{name}` |
| table / column | `table(slug, version, table)`, `column(slug, version, table, column)` | `.../table/{table}[/column/{column}]` |
| observation | `obs(slug, version, *key)` | `obs/{slug}/{version}/{key...}` |
| crosswalk assertion | `xwalk(mapping_set, n)` | `xwalk/{set}/{n}` |
| quality annotation | `quality(*path)` | `quality/{path...}` |
| membership assertion | `membership(source, version, key)` | `membership/{source}/{version}/{key}` |
| selection set | `selection(name, version)` | `selection/{name}/{version}` |
| dataset named graph | `named_graph(slug, version, part)`, `dataset_graphs(slug, version)` | `graph/{slug}/{version}/{part}` |
| shared corpus graph | `corpus_graph(name, corpus_version)` | `graph/corpus/{corpus-version}/{name}` |
| vocabulary graph | `vocab_graph(key, sha256)` (or `VocabIndex.graph_iri(key)`) | `graph/vocab/{key}/sha256-{16 hex}` |
| agent | `agent(kind, *path)`; `software_agent(name, version)`, `model_agent(model)`, `person_agent(name)`, `org_agent(name)` | `agent/{software\|model\|person\|org}/...` |
| activity | `activity(kind, *path)` | `activity/{build\|agent-run\|combine\|release\|review\|ingest\|publish}/...` |
| corpus release | `release(version)` | `release/{version}` |
| source code value | `code(scheme, value)` | `code/{scheme...}/{value}` |
| profile term | `profile_term(localName)` | `{PROFILE}{localName}` |
| profile SKOS | `profile_scheme(scheme)`, `profile_concept(scheme, concept)` | `{PROFILE}{scheme}[/{concept}]` |
| SDP vocabulary term | `sdpv_term(localName)` | `{SDPV}{localName}` |

Also: `iri.stable_key(*parts, length=16)` (deterministic key: use it for
crosswalk and quality IRIs), `iri.check_mintable(iri)` (the guards below),
`iri.parse(iri) -> ParsedIRI | None` (invert the layout, for debugging and
`describe()`), `iri.MintError`.

Guards on every minted IRI: under BASE or PROFILE; no query, fragment,
whitespace or dot segment; dataset slugs `corpus` and `vocab` are reserved;
and **never a single-segment IRI directly under `https://w3id.org/smn/`**
(section 6.2 condition 2), which matters once BASE moves under smn.

Persistence (6.2 condition 4): a published IRI is never reused for something
else. Key observations, crosswalks and memberships on source identifiers or
`stable_key`, never on row numbers. Version-specific things carry the version.

## 5. Named graphs

| Graph | IRI | Written by | Contents |
|---|---|---|---|
| dataset `metadata` | `named_graph(slug, v, "metadata")` | executor | DCAT dataset + distributions, CSVW tables/columns, variables, licence, attribution |
| dataset `mappings` | `named_graph(slug, v, "mappings")` | executor | source codes as SKOS concepts, their mappings |
| dataset `identity` | `named_graph(slug, v, "identity")` | executor | authority nodes this dataset mentions |
| dataset `cube` | `named_graph(slug, v, "cube")` | executor | RDF Data Cube / SOSA aggregates |
| dataset `provenance` | `named_graph(slug, v, "provenance")` | executor | build activity, inputs, checksums, tool versions, `VocabIndex.provenance()` |
| shared `identity` | `corpus_graph("identity", cv)` | combine / identity | nodes from published identity sources |
| shared `membership` | `corpus_graph("membership", cv)` | combine / identity | published roll-ups (reified) |
| shared `crosswalk` | `corpus_graph("crosswalk", cv)` | combine / identity | equivalence assertions (reified, SSSOM terms) |
| shared `quality` | `corpus_graph("quality", cv)` | combine | DQV annotations of cross-source discrepancies |
| shared `review` | `corpus_graph("review", cv)` | review (`apply_ledger`) | human decision records: curation marks on each decided target, reviewer persons, `activity/review/{decision_id}` |
| shared `vocab-pins` | `corpus_graph("vocab-pins", cv)` | combine | `VocabIndex.provenance()` + `provenance.profile_vocabulary()` |
| shared `catalog` | `corpus_graph("catalog", cv)` | catalog | VoID + DCAT of the release and every graph |
| vocabulary content | `VocabIndex.graph_iri(key)` | combine (`VocabIndex.load_into`) | smn, gcdfo, PSC CV as loaded |

`cv` is the corpus version (for example `2026.10.27`). D6 marks live in the
graph of the statement they mark. Queries use the union of named graphs as
the default graph.

## 6. D6 marks (`salmongraph.provenance`)

### 6.1 The pattern

```turtle
<target>  prov:wasAttributedTo <agent/model/claude-...> ;
          prov:wasGeneratedBy  <activity/agent-run/20261024T...-psc-fraser-sr> ;
          prov:wasDerivedFrom  <https://doi.org/...> , _:e ;    # cited source / text evidence
          corp:confidence  corp:highConfidence ;                 # | mediumConfidence | lowConfidence
          corp:criticality corp:critical ;                       # | nonCritical
          corp:reviewStatus corp:awaitingReview ;                # agentAccepted only for high + nonCritical
          dcterms:created "2026-10-24"^^xsd:date .               # optional
_:e a prov:Entity ; prov:value "totals agree within 0.5% for 66/68 brood years" .
<activity/...> a prov:Activity ; dcterms:date "2026-10-24"^^xsd:date ; prov:wasAssociatedWith <agent/...> .
```

`<target>` is a reifier (`xw rdf:reifies <<( s p o )>>`) when one statement
is agent-derived, or a node when the node is agent-generated as a whole.
Exactly one `corp:reviewStatus` per target in any built store.

### 6.2 Functions (stable signatures)

```python
provenance.CONFIDENCE_LEVELS = ("high", "medium", "low")
provenance.CRITICALITY_LEVELS = ("critical", "non-critical")
provenance.REVIEW_STATUSES = ("agentAccepted", "awaitingReview", "humanAccepted", "humanAmended", "rejected")
provenance.REVIEWED_STATUSES = {"agentAccepted", "humanAccepted", "humanAmended"}
provenance.CRITICAL_ASPECTS      # identity-equivalence, membership, measure-counts, unit-scale,
                                 # year-basis, age-notation, estimate-type, licence,
                                 # method, statistical-modifier
provenance.NON_CRITICAL_ASPECTS  # label, description, keyword, documentation-link
provenance.CRITICAL_PREDICATES   # {predicate IRI: critical aspect}: the criticality floor (6.3)
provenance.criticality_of(aspect) -> "critical" | "non-critical"
provenance.criticality_floor(predicate) -> aspect | None
provenance.review_status(confidence, criticality) -> "agentAccepted" | "awaitingReview"
provenance.terms(cfg=None) -> ProfileTerms(confidence, criticality, review_status, schemes, values)
provenance.token_of(concept_iri, cfg=None) -> str | None
provenance.profile_vocabulary(graph, *, cfg=None) -> list[Quad]
provenance.mark_derived(builder, target, *, agent, activity, evidence, confidence,
                        criticality, graph, date=None) -> status
provenance.mark_statement(builder, reifier, s, p, o, *, graph, agent, activity, evidence,
                          confidence, criticality, assert_triple=None, date=None) -> status
provenance.software_agent(builder, name, version, *, graph, label=None) -> iri
provenance.ai_agent(builder, model, *, graph, label=None, on_behalf_of=None) -> iri
provenance.person_agent(builder, name, *, graph, orcid=None) -> iri
provenance.activity_node(builder, activity, *, graph, label, date, used=(), associated_with=(),
                         informed_by=(), started_at=None, ended_at=None) -> iri
```

Extend only by adding keyword arguments with defaults.

Pending statement marks are statement-only by default. `assert_triple=None`
asserts only a reviewed status; explicit `False` keeps a reifier unasserted.
Explicit `True` for a pending statement fails, as does a matching live SPO
already in that target graph. Aggregate validation also checks cross-graph leaks.
This does not create human decisions or certify the underlying semantics.

### 6.3 Criticality

Critical means it can change a number or a join: identity equivalence or
membership; what a measure counts (sex, the effective adjustment, origin,
life stage, jacks); unit or scale; year basis; age notation; estimate type;
licence or access; and, from design review S6(b), method and statistical
modifier (the Spec gate already required critical marks for both; ADR-0001 D6
does not list them yet, see section 10). Use `criticality_of(aspect)` instead
of choosing by hand.

**Floor (design review S6a).** `CRITICAL_PREDICATES` maps each predicate that
always makes a statement critical to its aspect: the SKOS mapping predicates,
`owl:sameAs`/`equivalentClass`/`equivalentProperty`, the pinned membership
pairs (`gcdfo:conservationUnitOf`/`hasConservationUnit`,
`smn:populationOf`/`hasPopulation`, `smn:demeOf`/`hasDeme`), `skos:broader`
and its family, `skos:member`, `prov:hadMember`, the I-ADOPT decomposition
properties, `qb:concept`, `qb:measureType`, `sosa:observedProperty`,
`qudt:unit`/`hasUnit`, `qb:dimension`, `smn:broodYear`/`returnYear`,
`sosa:usedProcedure`, `dcterms:license`/`accessRights`/`rights`, and a
membership's validity period (`schema:validFrom`/`validThrough`, which decides
the years a join covers). The SKOS mapping predicates include their
super-property `skos:mappingRelation`. `review` closes the table over the
`rdfs:subPropertyOf` (transitive), `owl:equivalentProperty` and `owl:inverseOf`
axioms a store asserts, since a statement with such a predicate entails the
floor one (the legacy NuSEDS graph declares `def:conservationUnit
rdfs:subPropertyOf gcdfo:hasConservationUnit`). An agent
may raise criticality, never lower it: a statement with one of these
predicates is critical whatever its mark says. `mark_statement` still records
the agent's label as given (so a mislabel stays visible); `review` treats such
an `agentAccepted` statement as pending (section 9). Age notation and estimate
type have no RDF predicate in this version (3.2), so only the Spec gate covers
them. A node target (`mark_derived`) is under the floor when its own content
asserts a floor predicate that no review target of its own governs; `review`
then refuses it unless a person accepted it (section 9).

### 6.4 Corpus profile terms minted, and why

Checked on 2026-10-23 against PROV, PAV, DQV, SSSOM, VoID, DCAT and
schema.org. Every term below is declared by `profile_vocabulary()`.

| Term | Why no existing term fits |
|---|---|
| `corp:confidence` | `sssom:confidence` is a number in [0, 1] for mappings; D6 needs an ordinal (high/medium/low) for any assertion, and inventing numbers would misstate it. PROV, PAV, DQV, VoID, DCAT and schema.org have no confidence property. `sssom:confidence` is still written beside it when a crosswalk has a score. |
| `corp:criticality` | No vocabulary in the list has a property for "can change a number or a join". |
| `corp:reviewStatus` | `schema:creativeWorkStatus` is closest, but its domain is a creative work and its values are free text, and the PSC CV already uses it on its concepts ("active"), so reusing it would mix review states with PSC term statuses in one store. PAV has who and when (`pav:curatedBy`, `pav:curatedOn`, used by `review.py`) but no state; SSSOM, DQV, PROV, VoID and DCAT have none. |
| `corp:confidenceLevels`, `corp:criticalityLevels`, `corp:reviewStatuses` | SKOS concept schemes holding the values of the three properties above. |
| `corp:highConfidence`, `corp:mediumConfidence`, `corp:lowConfidence`, `corp:critical`, `corp:nonCritical`, `corp:agentAccepted`, `corp:awaitingReview`, `corp:humanAccepted`, `corp:humanAmended`, `corp:rejected` | Values of the properties above, as SKOS concepts with the ADR token as `skos:notation`. |

Reused instead of minted: evidence (`prov:wasDerivedFrom`, `prov:value`),
agent (`prov:wasAttributedTo`), activity (`prov:wasGeneratedBy`), dates
(`dcterms:date`, `dcterms:created`), reviewer and decision time
(`pav:curatedBy`, `pav:curatedOn`), the SSSOM reviewer (`sssom:reviewer_id`), the
human review of a mapping (`semapv:MappingReview`), an amended statement (`prov:wasRevisionOf`, `semapv:ManualMappingCuration`),
validity periods of memberships
(`schema:validFrom`, `schema:validThrough`), selection-set inclusion
(`prov:Collection`, `prov:hadMember`). The architecture's placeholders
`corp:validFrom`, `corp:SelectionSet` and `corp:includes` are therefore not
needed; `corp:excludes` may be (identity.py docstring).

## 7. Files and locations

| Path (repository root) | Committed | Written by | Contents |
|---|---|---|---|
| `specs/<slug>.yaml` | yes | agents | dataset spec (`spec.py` docstring has the YAML shape) |
| `data/raw/<slug>/` | no | fetch | source files, `SHA256SUMS`, `source.json` |
| `data/raw/_vocab/` | no | `VocabIndex` | gcdfo and PSC CV caches, `<file>.pin.json` |
| `build/<slug>/<version>/` | no | executor | `dataset.trig`, `observations.parquet`, `sdp/`, `report.md`, `report.json`, `review-queue.csv`, `manifest.json` |
| `build/corpus/<corpus-version>/` | no | combine | `store/`, `shared.trig`, `crosswalk.sssom.tsv`, `checks.json`, `summary.json` |
| `dist/corpus-<version>/` | no | release | `corpus.trig.gz`, `void.ttl`, `observations/`, `schemaorg/`, `sdp/`, `review-queue.csv`, `decisions.csv` (`review.snapshot_decisions`), `ledger.csv`, `ATTRIBUTION.md`, `manifest.json`, `SHA256SUMS` (and `zenodo.json`) |
| `releases/<version>/manifest.json` | yes | release | the release manifest, byte for byte |
| `reviews/decisions.csv` | yes | people, via `review.record_decision` | append-only human review decisions keyed by assertion content (`review.DECISION_COLUMNS`) |
| `runs/<run_id>/ledger-<dataset>.json` | yes | ledger | one run-ledger record per dataset per run |
| `runs/ledger.csv` | yes | ledger | derived from the records: one row per dataset per run (`ledger.LEDGER_COLUMNS`) |
| `salmongraph/shapes/*.ttl` | yes | shapes | SHACL shapes |

`<version>` in a path is `iri.segment(version)`.

## 8. Implemented modules: public API

### `salmongraph.vocab`

```python
VocabIndex(sources=None, *, cfg=None, offline=None, refresh=False, timeout=60.0)
    .pins: dict[str, VocabPin]        # key, namespace, title, ontology_iri, url, path (portable),
                                      # sha256, triples, version, version_kind, version_info,
                                      # repository, version_note
    .owner(iri) -> "smn" | "gcdfo" | "psc" | None
    .is_guarded(iri) -> bool          # in a vocabulary namespace and not excluded
    .exists(iri) -> bool              # declared by the OWNING source at its pin
    .check(iris) -> list[str]         # sorted undeclared guarded IRIs; [] = good
    .label(iri) -> str | None         # skos:prefLabel, then rdfs:label; @en first
    .declared(key) -> frozenset[str]
    .graph_iri(key) -> str
    .quads(key) -> list[Quad]
    .load_into(store) -> {key: graph IRI}
    .store -> pyoxigraph.Store        # all three, lazily
    .pins_dict() -> {key: dict}       # for manifests
    .provenance(graph, *, include_paths=False) -> list[Quad]
default_sources(env=None) -> list[VocabSource]
VocabularyError, UndeclaredIRIError(.iris)
```

Declared means: subject of an `rdf:type` triple in the source that owns the
namespace, or a version IRI that source names. Not guarded: the smn sub-trees
`data/` and `profile/corpus/`, the base and profile base when under a
vocabulary namespace, each namespace root, and the PSC CV's document IRIs
(`psc-vocabularies.ttl/.jsonld`, `release/...`, `concept|scheme/{id}.ttl|.jsonld`).
Version kinds: `git-commit` (last commit touching the file), `git-commit-dirty`,
`release-tag`, `declared`, `unknown` (with `version_note`).

### `salmongraph.graph`

```python
GraphBuilder(vocab=None, *, cfg=None)      # alias G
    .add(s, p, o, graph) -> Quad           # strings are IRIs or CURIEs; literals via L()
    .discard(quads) -> int                 # only review.apply_decisions removes quads
    .extend(quads); .type(s, cls, graph); .label(s, text, graph, *, lang="en", predicate="rdfs:label")
    .reify(reifier, s, p, o, graph, *, assert_triple=False) -> NamedNode
    .bnode(*key) -> BlankNode              # deterministic label
    .undeclared() -> list[str]; .assert_vocab()
    .quads; len(); .graphs() -> {graph: count}; .to_store(store=None)
    .nquads() -> bytes; .trig(prefixes=None) -> bytes
    .write_nquads(path, *, gzip=None); .write_trig(path, *, gzip=None, prefixes=None)
    .marked: dict[str, str]                # maintained by provenance
expand(curie_or_iri, *, cfg=None); N(iri_or_curie); L(value, dtype=None, lang=None)
RDF_REIFIES
```

The default graph is refused. `L()` unwraps numpy/pandas scalars and
refuses missing values. SPARQL finds reifiers with
`?r rdf:reifies <<( ?s ?p ?o )>>`.

### `salmongraph.io.det`

```python
sorted_quads(quads); nquads_bytes(quads); trig_bytes(quads, prefixes=None, *, only_used=True)
used_prefixes(quads, prefixes); term_key(term); quad_key(quad)
gzip_bytes(data, *, level=9)               # mtime 0, no file name
write_bytes(path, data, *, gzip=None)      # atomic; gzip when path ends .gz
write_text(path, text, *, gzip=None); json_bytes(obj); write_json(path, obj)
csv_bytes(header, rows); write_csv(path, header, rows)
sha256_bytes(data); sha256_file(path); file_record(path, *, root=None)
portable_path(path, *, root=None)          # repo-relative, else ~/..., else <external>/name
```

## 9. Downstream modules: signatures

Details, inputs and outputs are in each docstring.

### `salmongraph.spec`

`SPEC_VERSION`, `SPECS_DIR`, `SpecError`, `DatasetSpec` (`.public`),
`spec_path(slug)`, `load_spec(path_or_slug)`, `validate_spec(spec, vocab) -> list[str]`,
`spec_sha256(spec)`.

`observations[].year_column` is required: a named integer source column,
listed in that block's `dimensions`. The initial writer does not infer the
year column from its name. Measure `year_basis` stays explicit
(`smn:broodYear` or `smn:returnYear`). Optional column `mark` values record
explicit agent assertions; missing marks do not imply any review decision.
The single column-level mark governs every semantic binding on that column.
A noncritical label/description mark is therefore allowed only on a purely
descriptive column. Measures, code mappings, designated year columns, and
columns with explicit concept/unit/year-basis/age/type/method/decomposition
bindings require a critical mark when marked. A label-only evidence record is
refused rather than reused to approve a critical interpretation.

The age-name screen has one source-catalogue exception: the entire spec must
have no observations or identities, and every column must be an unmarked string
attribute with no semantic bindings or code mappings. Its age field names and
values remain uninterpreted source text. Any observation, identity, typed value,
semantic binding, code mapping or mark restores the age-notation requirement.
This exception admits no biological age interpretation or measured observation.

The initial parsers are typed CSV and XLSX. XLSX requires an explicit
`tables[].sheet`; CSV and bespoke parsers cannot silently select a sheet.
Custom `module:function` parsers resolve to verified project-local source and
return exactly the declared table DataFrames. Spec loading never imports them.
`source.licence` may be null only when redistribution is explicitly
`unconfirmed`. Such a build stays private and records a publication gap; null
never means public domain or an inferred licence grant.

### `salmongraph.executor`

`BUILD_DIR`, `BUILD_FILES`, `AgentRun(run_id, model, date)`, `BuildResult`,
`build_dir(slug, version)`,
`build_dataset(spec, *, build_date, vocab=None, raw_dir=None, out_dir=None, run=None, validate=True) -> BuildResult`,
`compile_dataset_graph(spec, sdp_dir, *, builder, build_date, run=None) -> {part: graph}`,
`write_observations(spec, frames, path) -> int`.
`observations.parquet` columns: `obs_iri` (unique, sorted), `dataset_iri`,
`measure_iri`, `value`, `unit_iri`, `year`, `year_basis_iri`,
`<dimension>_iri`..., optional `standard_error`, `cv`, `lower`, `upper`,
`estimate_type_iri`, `method_iri`, and `review_status`.
`review_status` is nullable for source-stated semantics with no explicit
agent marks; absence is not an accepted status.

Source code dimensions retain their own identities even when a target mapping
is missing. The compiler and Parquet writer share the private helper
`_source_code_iri(slug, table_id, column_name, value)`: scheme
`<slug>/field-<stable_key(table_id, column_name)>`, then `iri.code(scheme, value)`.
Mapped vocabulary targets never replace these source-code dimension IRIs.

The graph compiler keeps I-ADOPT decompositions and units on source-local
columns, rather than redefining a shared biological concept. A column's
`qb:concept`, unit, method and year interpretation follow its explicit mark.
Critical pending bindings are statement-only and trace to their actual
`AgentRun`; missing run evidence fails rather than inventing an agent or date.
Observations retain their source-local variable and numeric value. Required
key dimensions are Data Cube dimensions; optional non-key dimensions are
attributes, so missing source values do not become invented unknown identities.

Target-only code declarations do not imply `skos:exactMatch`. An actual SSSOM
row supplies its predicate. Published non-agent rows retain source evidence and
justification without an invented human acceptance. Inherited agent mappings
without their own D6 evidence stay a literal source inventory and an explicit
gap, outside the asserted alignment graph. The compiler validates genuine SDK
extensions and refuses conflicting source/spec semantics transactionally.

Build orchestration verifies saved spec and raw SHA256 values before parsing
and before replacing outputs. It uses the genuine SDK with semantic guessing
and model assessment disabled, selects the supported vendored schema, and
compares source values after the SDP round trip. A changed source value fails.
Dates are explicit inputs. The manifest records actual runtime source hashes,
vocabulary pins, tool versions and every exported file except itself. Existing
outputs are replaced only when their prior build manifest and hashes still
match; unknown or dirty outputs are preserved. Custom parsers run as trusted
project code, with counted Python network guards; this is not an OS sandbox.

The default build runs local SHACL. `validate=False` explicitly records a
skipped check. The build validates `reviews/decisions.csv` and records
`review.ledger_state()` in the manifest (`review_decisions`), but never applies
decisions: its outputs stay the agent-built store, and an invalid ledger fails
the build. Cross-source expectations are recorded as not run until combine exists. Private build reports retain metadata/RDF/publication gaps and
always report publication readiness as false. No build uploads an artifact.

### `salmongraph.identity`

`MembershipRow`, `authority_node(builder, kind, authority, local_id, *, graph, label, source, types=(), species=None, region=None, identifier=None)`,
`load_dfo_smu_cu_du(path, *, source_version) -> list[MembershipRow]`,
`add_membership(builder, row, *, graph, predicate="skos:broader", assert_triple=True)`,
`add_crosswalk(builder, subject, predicate, obj, *, mapping_set, graph, justification, evidence, confidence_score=None, published_source=None, agent=None, activity=None, confidence=None, date=None)`,
`selection_set(builder, name, version, *, graph, label, includes, excludes, agent=None, activity=None)`.

### `salmongraph.combine`

`CORPUS_BUILD_DIR`, `CombineResult`, `corpus_build_dir(corpus_version)`,
`load_dataset_build(store, build_dir) -> manifest`,
`combine(build_dirs, *, corpus_version, build_date, vocab=None, out_dir=None) -> CombineResult`,
`run_cross_source_checks(store, *, corpus_version, build_date, parquet_dirs) -> dict`.

Only `corpus_build_dir` and `load_dataset_build` currently work. The loader
recognizes the current private `salmongraph-build/1` manifest, verifies closed
file/directory inventories and hashes, parses captured RDF into a temporary
store, and checks dataset/configuration/graph/count/sidecar consistency before
one atomic extension. Blank-node IDs are scoped deterministically by dataset
release, including inside reified terms; repeated loads are idempotent and
different content under the same release graph is refused. Reified SPOs are
never materialized merely by loading them.

The caller must own its store as a single writer. Snapshot checks detect input
edits but do not lock the source tree. Hashes establish local artifact
consistency, not signed authenticity, original-source/tool provenance truth,
scientific validity, rights or publication approval. This loader does not rerun
SHACL or perform cross-source comparisons. Required captured artifacts/RDF are
memory-bound. Legacy/future manifest formats need an explicit adapter.

### `salmongraph.shapes` and `salmongraph.validate`

`shapes.SHAPES_DIR`, `shapes.shape_files()`;
`validate.Violation`, `validate.ValidationReport`, `validate.ShaclViolationError`,
`validate.for_shacl(quads)` (rewrites `?r rdf:reifies <<( s p o )>>` as a
literal so pyshacl/rdflib can read it), `validate.validate(data, *, shapes=None, graphs=None)`,
`validate.assert_valid(data, *, shapes=None, graphs=None)`.

Validation uses local shapes plus structural checks on the original quads.
RDF 1.2 triple terms become literals only for the SHACL compatibility view;
their embedded triples are never asserted as shadow data. Pending SPO leakage
is checked across the supplied graph union. A passing report establishes the
bounded structural contract, not biological correctness, reviewer identity,
redistribution permission or publication readiness. An explicitly unconfirmed
private dataset can omit a licence IRI only with the matching access-rights
marker; confirmed redistribution still requires a real licence IRI.

### `salmongraph.review`

```python
REVIEW_QUEUE_COLUMNS, DECISION_COLUMNS, DECISION_TOKENS, DECISIONS_PATH, VIEWS
KEY_SCHEME = "salmongraph-assertion-key/2"; AMENDMENT_MAPPING_SET = "review-amendment"
LedgerError(ValueError); ReviewItem; Decision; LedgerApplication; MaterialisedViews; LegacyConversion
review_queue(data, *, graphs=None) -> list[ReviewItem]; write_review_queue(items, path); status_counts(data)
assertion_key(s, p, o, mapping_set) -> hex; node_key(target, content) -> hex; mapping_set_of(reifier) -> str
node_content(data, target) -> hex | None
review_keys(data) -> {target: key | None}
decision_id(decision) -> 16 hex; load_decisions(path=DECISIONS_PATH) -> list[Decision]
effective_decisions(decisions) -> {key: Decision}
append_decision(decision, path=DECISIONS_PATH) -> Decision
record_decision(data, target, decision, *, reviewer, date, reviewer_orcid=None, amended_object=None,
                note=None, review_minutes=None, supersedes=None, path=DECISIONS_PATH) -> Decision
ledger_state(path=DECISIONS_PATH) -> dict
snapshot_decisions(dest, path=DECISIONS_PATH) -> record; verify_decisions_snapshot(snapshot, path) -> problems
apply_ledger(data, decisions, *, review_graph, vocab=None) -> LedgerApplication
apply_decisions(builder, decisions, *, graph) -> missing targets
view_quads(data, view="reviewed") -> list[Quad]; view_store(store, view="reviewed") -> Store
materialise_views(data, decisions, *, review_graph, vocab=None) -> MaterialisedViews
convert_legacy_statements(data, *, legacy_profile=None) -> LegacyConversion
```

Queues prioritize critical targets, then explicit downstream dependency count
and IRI. They leave the suggested decision blank. Conflicting statuses and
invalid review proof fail rather than supplying an approval.

**Criticality floor (design review S6a).** `agentAccepted` holds only for a
target whose marks are high confidence and non-critical and, for a statement,
whose predicate has no floor (`provenance.criticality_floor`, 6.3). Any other
`agentAccepted` target is pending in effect: the queue lists it with its
recorded status and its effective criticality (`critical` for a floor
predicate), `write_review_queue` accepts such a row, the reviewed view leaves
its triple out (or strips the node), and `apply_ledger` refuses it while its
triple is asserted, until a person decides it. An `agentAccepted` target
without marks fails. A node target is under the floor when its own content
(every triple with the node as subject, outside its D6 record and curation
marks, and not reified by a review target or amendment of its own; the
canonical year counts) holds a floor predicate. Its content is asserted by
definition, so the queue lists it as `critical`, the reviewed view strips it
unless a person accepted it, and `apply_ledger` refuses it as pending,
rejected or `agentAccepted` alike, judged on the decided store (a year-basis
acceptance that would add a year to a pending node is refused too). The
producer keeps such a link statement-only by reifying it with
`mark_statement`, as `identity` does for a selection set's entries.

**Keys (design review E6).** A decision attaches to an assertion by content:
`assertion_key` hashes `KEY_SCHEME`, the N-Triples forms of subject, predicate
and object, and the mapping set. The mapping set of a reifier is its minting
namespace, the IRI up to and including the last `/` (`xwalk/{set}/`,
`membership/{source}/{version}/`, legacy `assertion/{slug}/`). Renumbered or
re-hashed reifiers keep their keys; the same triple in two mapping sets is two
records. A node target is keyed by its IRI and `node_content`: the SHA-256 of
the sorted canonical N-Triples of every triple with the node as subject (any
graph), minus its D6 record and curation marks, the triples a review target or
amendment reifies (their own decisions govern them) and the canonical year a
year-basis decision derives. The same IRI with other content is another key,
so a rebuild cannot carry an acceptance onto unreviewed content (E6).
Statements, or node content, with blank nodes have no key. Scheme `/2`
(2026-10-24) added the node content; no row was ever written under `/1`.

**Ledger.** `reviews/decisions.csv` has `DECISION_COLUMNS` = key, target,
subject, predicate, object, mapping_set (canonical N-Triples; empty for a node
target), node_content (64 hex; only for a node target), decision (`humanAccepted` | `humanAmended` | `rejected`), reviewer,
reviewer_orcid, date (YYYY-MM-DD, or ISO date-time with zone), amended_object,
note, review_minutes, supersedes. It is append-only and only canonical bytes
load. One effective decision per key; a later row must name the `decision_id`
of the row it supersedes, dated no earlier. `target` is for audit only.
`record_decision` is the tool people use; agents never write rows.

**Application.** `apply_ledger` replaces the agent status with the decision in
the graphs holding it (one status per target; criticality and confidence never
change). In `review_graph`: `pav:curatedBy` (`prov:Person`, ORCID when known),
`pav:curatedOn` (xsd:dateTime) or `dcterms:date` (xsd:date), `skos:editorialNote`,
`sssom:reviewer_id` on SSSOM mappings, and `activity/review/{decision_id}`
(`prov:used` the target; also `a semapv:MappingReview` for an SSSOM mapping,
SEMAPV's class for a human checking a mapping candidate, design review S11). `humanAccepted` asserts the reified triple in the
reifier's graphs and, for an accepted year basis, the observations' canonical
year (the compiler's live rule). `rejected` asserts nothing and withdraws an
agent-accepted triple. `humanAmended` keeps the original statement-only and
asserts the amended triple with a reifier at `xwalk/review-amendment/{key}`
(`prov:wasRevisionOf` and `prov:wasDerivedFrom` the original,
`sssom:mapping_justification semapv:ManualMappingCuration`). Unmatched decisions
are reported (`missing`), renamed targets too (`retargeted`). Re-applying the
same ledger is a no-op; a store decided with another ledger, a human status the
ledger lacks, pre-existing curation marks, unconverted legacy targets, a triple
whose subject is any IRI under smn, gcdfo or the PSC CV (no sub-tree exempt:
`smn/data/` and `smn/profile/corpus/` are refused too), and any pending,
rejected or amended-away triple, or floor-violating `agentAccepted` triple, left
asserted, and a node target not `humanAccepted` whose own content asserts a
floor predicate, all fail. A later decision on a key may not be dated before the one it
supersedes; two date-times compare as instants, a date-only value by its
calendar text. The dataset
build does not apply decisions; a release applies its snapshot of the ledger.

**Views.** In a store `apply_ledger` has decided, both keep pending and rejected
statements, and the critical (floor) links of pending, rejected or floor-violating
node targets, statement-only (`apply_ledger` refuses any left asserted); the other
content of a pending or rejected node target stays in the full view. `reviewed`
enforces it for any store: it keeps a live triple only when a source states it or
`humanAccepted`, an amendment or an `agentAccepted` the floor allows supports it,
and strips pending, rejected or floor-violating node targets to their D6 record, with the
blank-node structure only the stripped content reached; a triple both supported
and pending fails. A human status needs the record `apply_ledger` writes
(`pav:curatedBy` on the target and a `prov:Activity` that `prov:used` it):
`reviewed` refuses a hand-set one, as `apply_ledger` does, so serve the views
`materialise_views` returns. `full` is the store as given, so for an undecided agent-built store it
shows whatever that store holds, leaks included.

**Legacy.** `convert_legacy_statements` rewrites RDF 1.1 `rdf:Statement` review
targets as RDF 1.2 reifiers (same IRI, the graphs of their status), keeps every
other property, adds `prov:wasDerivedFrom` for `dcterms:source` IRIs and the
`rdfs:comment` context as a `prov:Entity` value, and maps `legacy_profile` marks
onto the current profile. Ambiguous, blank-node, mixed-encoding, evidence-less or
asserted pending statements, statement nodes under smn, gcdfo or the PSC CV, and
other review namespaces fail; unmarked
`rdf:Statement` source data is untouched. The `rdfs:comment` literal is copied
as is (language tag included). Every other reader of review marks (queue,
counts, keys, node content, `record_decision`, `apply_ledger`, the reviewed
view) refuses a `reviewStatus` predicate outside the current profile (in a
namespace ending in `/`, `#` or `:`, as `legacy_profile` may), as `combine` does: when the base moves to `https://w3id.org/smn-data-graph/`, the
legacy NuSEDS graph keeps its `salmon-demo-corpus/profile/` marks, and without
the refusal its candidates would not be targets at all. Convert them with
`legacy_profile=` first.

A recorded decision is the reviewer's claim; nothing here verifies science,
reviewer identity or publication readiness.

### `salmongraph.ledger`

`LEDGER_PATH`, `LEDGER_COLUMNS`, `RECORD_SCHEMA`, `RUN_GROUPS`, `METHODS`, `LedgerRow`,
`append_run(row, path=LEDGER_PATH)`, `read_ledger(path=LEDGER_PATH)`,
`write_run_record(row, runs_dir=None)`, `read_run_records(runs_dir=None)`,
`compile_ledger(runs_dir=None, path=None)`, `record_path(run_id, dataset, runs_dir=None)`,
`row_from_run(run, *, dataset_version, tool_versions, run_group="corpus", method="unknown", ...)`.

Each row is its own record, `runs/<run_id>/ledger-<dataset>.json`; `runs/ledger.csv`
is derived (sorted by run and dataset) and a row with no record is refused, so
parallel runs never share an append (design review E12). `row_from_run` takes wall
minutes from `started_utc`/`ended_utc` and cost from every model's `costUSD`;
rows also carry `cost_basis`, `run_group` (`probe` runs are a separate series),
`method` and the corpus, prompts and metasalmonpy commits. Values are recorded
inputs, never the clock.

### `salmongraph.catalog`

`graph_triple_counts(store)`,
`describe_dataset_release(builder, *, slug, version, graphs, counts, graph)`,
`describe_corpus_release(builder, *, corpus_version, build_date, datasets, shared_graphs, vocab, counts, graph)`.

### `salmongraph.release`

`DIST_DIR`, `RELEASES_DIR`, `ReleaseResult`, `dist_dir(corpus_version)`,
`build_release(combined, *, build_dirs, build_date, public=True)`,
`verify_release(path) -> problems`. The manifest fields are in the docstring;
every `.gz` file also records `content_sha256` of its uncompressed bytes,
because compressed bytes can differ between zlib builds.

### `salmongraph.serve`

`sparql_server.query(store_dir, sparql, *, view="reviewed")`,
`sparql_server.serve(store_dir, *, host="127.0.0.1", port=7878)`,
`sparql_server.main(argv=None)`;
`mcp_server.TOOLS` = sparql, sql, describe, datasets, review_queue;
`mcp_server.build_server(store_dir, parquet_dir, *, name="salmon-corpus")`,
`mcp_server.main(argv=None)`. Default view: reviewed.

### `salmongraph.publish`

`schemaorg.dataset_jsonld(store, dataset_iri)`,
`schemaorg.write_dataset_jsonld(store, dataset_iri, path)`;
`knb.plan_dataset_publication(sdp_dir, *, manifest_path, eml_path=None, public=None)`,
`knb.plan_release_publication(release_dir)` (dry runs only);
`zenodo.deposition_metadata(manifest)`, `zenodo.write_deposition_metadata(release_dir)`.
Nothing here uploads; Brett runs uploads.

## 10. Known gaps in this version

- Core interoperability is tested against public metasalmonpy commit
  `943fe1f50d7ac5b88b8be81250dca2e7aeb0f632`, including its canonical
  `semapv:AgentBasedMatching` support. The current dependency URL and lockfile
  still reference the earlier baseline. Integrate the immutable SDK pin and
  regenerate a coherent lockfile before claiming a fresh locked installation;
  source-runtime fixture tests do not establish that installation path.
- `sdpv:` has no published home (3.2).
- Decisions are applied to RDF only. Observation Parquet `review_status` is a
  per-row aggregate of column marks with no target IRI, so a reviewed Parquet view
  needs the executor to record which targets decide each row. An accepted unit or
  method binding is asserted on its column; observations do not get `qudt:unit` or
  `sosa:usedProcedure` copied (the validator does not require it).
- The PSC CV default URL is the latest complete Turtle; its version is the
  release tag whose manifest lists the same sha256, found from a local clone
  or the release index. Pin a release explicitly with
  `SALMONGRAPH_PSC_URL=https://w3id.org/psc/vocab/release/<tag>/psc-vocabularies.ttl`.
- gcdfo's version is the last commit on `main` touching `ontology/dfo-salmon.ttl`
  whose bytes match the cache (GitHub API); offline and with no `.pin.json`
  it is `unknown`.
- `iri.parse()` is for debugging; it does not round-trip multi-segment keys exactly.
- Whether a decision carries to a new release depends on what its key covers,
  and that needs Brett's ruling. A decision on a dataset binding (its subject is
  a versioned column or variable IRI) or a membership (`membership/{source}/{version}/`)
  does not carry: applying an earlier ledger to a new release reports it
  `missing`. A crosswalk decision does carry: `iri.xwalk(set, stable_key(s, p, o))`
  between unversioned `id/` subjects keys on the triple and the mapping set
  alone, so an earlier acceptance applies to the new release's candidate even
  when its evidence or confidence changed (reviewer probe P1). Legacy NuSEDS
  `assertion/{slug}/` candidates behave the same. The E6 key design permits
  either answer; the other one is a versioned mapping set (`xwalk/{set}/{version}/`).
  Until the ruling, a release must not rely on `missing` to send crosswalks
  back for review. No tool migrates a decision forward.
- Design review S6, by part. (a) The floor is enforced in `review` (section 9),
  on statements and on a node target's own content, closed over the property
  axioms the store asserts. Still open: `provenance.mark_statement` records a lowered label as given
  (refusing it at marking time is `provenance`'s call; foundation fixtures label
  `skos:closeMatch` non-critical), and the SHACL gate (`validate`) does not check
  the floor. Axioms only in the pins (`VocabIndex`, not in the store) are not
  read; a release store that carries the `vocab-pins` graph has them. `rdf:type`
  to a vocabulary class (`a gcdfo:ConservationUnit`) has no floor, although it
  changes which units a query counts: the table is keyed on the predicate alone,
  so an entry keyed on the object needs `provenance` to extend
  `criticality_floor` (an `obj=` keyword) and Brett to rule its aspect. (b) `method` and `statistical-modifier` are critical aspects and
  floor predicates; ADR-0001 D6's list and the `corp:critical` definition text
  still omit them, which is Brett's to amend. (c) Done: the statement-only rule.
  (d) `validate` already checks pending SPOs on the original quads rather than
  through pyshacl; requiring a reifier on every crosswalk or membership edge
  (design review E2) is also `validate`'s. (e) One confidence scale (`sssom:confidence` 0 to 1,
  with the high/medium/low band derived from it) is not done; it needs band cut
  points ruled, then `provenance` and `identity.add_crosswalk`. (f) `serve`
  defaults to the reviewed view, but no document says which view the PICES demo
  shows, or that the reviewed view holds little of the agents' semantics until
  people decide them (architecture.md 11; Brett).
- An amendment reifier always carries `sssom:mapping_justification
  semapv:ManualMappingCuration`, a year-basis amendment too, and no review
  status, so views count it as a person's source assertion. The validator's
  `SourceAssertion` shape requires exactly one justification on an unmarked
  reifier; a review status would make it a target that a re-application refuses
  ("a human status the ledger lacks").
- Design review S11, quality annotations: DQV requires `oa:motivatedBy
  dqv:qualityAssessment` on every `dqv:QualityAnnotation`, and Web Annotation puts
  a text body in `oa:bodyValue`, not a plain-string `oa:hasBody` (the example in
  architecture.md 7.2 still has the old form). The `quality` graph is `combine`'s
  (its cross-source checks are stubs in this version), so writing both is
  `combine`'s. The review part of S11 is done here: `semapv:MappingReview`,
  `sssom:reviewer_id` and `pav:curatedBy` instead of minted terms.
- `node_content` leaves out `dcterms:date` and `skos:editorialNote` wherever they
  appear, because a decision writes them on its target. A node target whose own
  content carries either is keyed without it, and `apply_ledger` refuses to
  decide it ("already carries curation marks"). This fails closed; telling a
  node's own date from a decision's needs the record's graph or a dedicated
  predicate.
- `combine.load_dataset_build` requires every queue row to be `awaitingReview`.
  `review_queue` also lists a floor-violating `agentAccepted` target, so a build
  holding one fails to load ("review queue disagrees"). The Spec gate keeps the
  executor from building one; the loader's check should still accept what
  `review_queue` lists.
- A release gate must call `verify_decisions_snapshot` against the previous
  release's snapshot (deleting a ledger row that nothing supersedes still loads
  cleanly), and validate both the decided store and its reviewed view.
- Rejecting a required slot of a measure column (its `qb:concept`, unit or year
  basis) gives a decided store the validator refuses, so a release with such a
  rejection cannot pass its gate. Needs a ruling: refuse `rejected` there and ask
  for `humanAmended`, or teach the validator to leave the affected observations
  out of the reviewed view.
- Rejecting or amending an `agentAccepted` statement withdraws its triple from
  the reifier's graphs, including a source's identical plain triple in the same
  graph (the two are the same quad). The compiler does not produce that overlap.
- `config.excluded_subtrees` still exempts `smn/data/` and `smn/profile/corpus/`
  from the vocabulary guard, and `Config` still accepts a base under smn (the D10
  proposal). The binding base is the separate root `https://w3id.org/smn-data-graph/`,
  so both belong to `config` to remove; `review` no longer consults the exemption.
