# Blind loop protocol, v3 (2026-11-28)

This protocol tests whether AI agents can read published salmon data and state, with evidence, what each value estimates and whether it is fit for a given use. Integrating those values naively produces wrong numbers. They come in competing editions, and they differ in how they treat jacks, effective females, origin, gross and net, expansions, effort, zero catches and overlapping aggregates.

Agreement between AI models is a robustness check, not accuracy. Accuracy claims rest only on the outside-reference tests of section 7. There is no human answer key (Brett's decision, 2026-11-27).

The loop's output is the evidence ledger (L1) that the cohort tables and model inputs read, as set out in the strategic plan of 2026-11-28 (kept locally in `data/intake/strategy/`).

Histories:
- v1 was a single-model loop run in Codex, recorded in `data/intake/*-202611{26,27}`.
- v2 round 1 is in `data/intake/crossmodel-blind-20261127/`.
- v2.1 round 2 is in `data/intake/crossmodel-r2-20261127/`.
- v2.2 round 3 is in `data/intake/crossmodel-r3-20261127/`; v2.3 came from its retrospective and Brett's no-human-key decision.
- v3 came from a five-member swarm review (`data/intake/strategy/`, 2026-11-28).
- The reviews behind each version are in `data/intake/loop-reviews/`.

These folders are local and are not in git.

## 1. Why the design is what it is

| Weakness found | Rule |
|---|---|
| **v1:** mapper and grader were the same model and shared blind spots | Mappers and graders come from at least two families, and at least one grader comes from a family that did not map |
| **v1:** the coordinator picked each case to show a known contrast | Cases are drawn at random from a sealed sampling frame. The frame is stratified by jurisdiction and never reuses a document cluster |
| **v1:** the protocol hinted at the answer | Every case uses the same generic question, written by `draw.py --cases`. The scout's reported values are never shown |
| **v1:** checker code was written before the mapper sealed; repairs were graded on the same case | No case-specific checkers. First-pass results are final. A repair is scored only on new cases |
| **v2r1:** holistic R1–R8 grades agreed at chance (κ = 0.12) | Graders label atomic claims as true, false or unsupported, and check the basis tag |
| **v2r1:** graders could identify mappers | Claims from all mappers and planted items are pooled and shuffled, with identity and probabilities removed |
| **v2r1:** retrieval was mixed up with reading | Two librarians from different families build one frozen packet. Mappers read only the packet |
| **v2r1:** no ground truth | Planted items measure grader sensitivity and specificity. A known-answer bank comes next |
| **v2r1:** the coordinator's hand-written claim sheets anchored respondents | Sheets for people are generated, show no AI verdict, and any edit to them is recorded with who proposed it |
| **v2r1:** Indigenous data authorities were invisible | The packet records `collected_by` and `rights`. Questions about data collected by Indigenous organisations go only through an existing relationship |
| **v2r2:** the headline κ pooled planted with natural items | The scorer computes agreement on natural items only |
| **v2r2:** every planted false item could be refuted from its own page, and plants were shorter than real items | Plants are near misses that need page context or a second document. Their lengths follow the distribution of natural items. A verifier from another family checks every label |
| **v2r2:** graders split on whether an inference counts as true (specific agreement on "not true" 0.39) | Graders judge the whole item: false if the packet contradicts a substantive clause, otherwise unsupported if a substantive clause is not established. A warranted inference from packet evidence can be true |
| **v2r2:** stock_recruit was ambiguous, and fitness grades agreed at chance | stock_recruit judges the spawner value S, with the recruit status and any missing harvest, age allocation or cohort coverage stated. Grades are defensible or incorrect |
| **v2r3:** planted sensitivity and the fitness choice were at their ceiling for a second round | Plants become an operational check with positive controls. Fitness becomes a stated estimate (estimand, value, units, cited inputs, a scriptable adjustment, or a bound), which graders compute on their own in the pre-key |
| **v3 (swarm, 2026-11-28):** the coordinator used about 31% of all tokens, mostly on steps a script can do; manual transcription caused the round 2 κ error | An orchestrator script seals, pools, scores, writes report tables and cost receipts, and resumes after a quota stop. The coordinator handles exceptions only |
| **v3:** fresh LLM plants cost 3.6M a round and sat at their ceiling | A reused, verified control bank: one negative and one true control per packet, with scripted value, unit and stratum mutations. An LLM author only refreshes contextual traps |
| **v3:** fitness prose cannot be joined to cohort tables | Mappers write stated estimates with estimand facet fields; graders compute their own estimate in the pre-key |
| **v3:** Gemini's quota blocked the round; OpenAI and Anthropic roles differ 5 to 7 times in tokens for the same job | A quota-aware schedule, and costs reported in each family's quota units as well as tokens |
| **v2r2:** sheets asked custodians to endorse AI inferences, and routed by the first document's publisher | Custodian sheets come from the mappers' factual questions, at most five per sheet. They are routed through a hand-kept authority table, by case where the table says so, with a series-level answer option. A separate sheet, one case each, goes to an assessment scientist |

## 2. Roles

- **Coordinator** (not blind): runs the orchestrator and handles its exceptions. Writes no answers, keys or plants.
- **Harvester** (a script): enumerates structured catalogues (for IYS, the NPAFC CKAN API, OBIS and ERDDAP) into the frame and the packets before any librarian runs.
- **Frame scout:** lists every eligible case against fixed criteria, without screening for interest, and records reported values. Those values are never shown to any role.
- **Librarians** (two, from different families): search only for what the harvest missed, separately, before their results are merged. They don't interpret documents.
- **Mappers** (two families): write atomic claims and one stated estimate per use from the packet alone.
- **Control bank** (replaces the plant author for routine rounds): verified negative and true controls reused across packets, plus scripted mutations. An LLM plant author (neither a mapper nor a grader) writes new contextual traps only to refresh the bank.
- **Plant verifier** (a family other than the author's; neither a mapper nor a grader): checks each new control before it enters the bank, and again when its source changes.
- **Graders** (three, one per family): first a sealed pre-key with their own stated estimates, then blind labels on the pooled items.

**What v3 changes, under §5** (amendments of the v3 signer, openai/gpt-6.2-sol, 2026-11-28):
- **Evaluation changes: two only.** Both were signed in the round 3 retrospective: stated estimates replace the fit categories, and plants become an operational control check (G1). Each is bridged: legacy fitness and stated estimates are reported on the same sealed cases, and fresh and banked controls are reported side by side with exact labels and both detection rates. Every realised mutation is verified in its packet context; controls rotate, and a first-pass failure is quarantined, never rerun clean.
- **Operational changes** (orchestrator, harvest, schedule, report tables) must be behaviour-equivalent. Before use, the orchestrator replays rounds 2 and 3 from their sealed inputs and must reproduce their scores and seals exactly.
- **Model and effort changes are trials, not adoptions.** Until the return-on-tokens experiment gives paired evidence, every role keeps its round 3 model and effort. The table below gives the candidates under test; they do not replace the baseline.
- **Generic tools are counted as they are,** not by file name or subcommand. G2 recipes are sealed reference fixtures, never case-specific mapper checkers.
- **Blinding.** The harvest is frozen, and each gap search is sealed on its own before the union. Each role reads only its own mount. Targets, duplicates, keys, arm labels and earlier verdicts are never in a role's view. After a quota stop, a role resumes on the identical sealed inputs, and Gemini never sees provisional outputs. Two-family results stay internal and incomplete, and never count toward the gate.

**Candidate model assignment** (under test; round 3 settings are the baseline until §4 gives evidence):

| Work | Who |
|---|---|
| Draw, harvest, packet, seals, pooling, scoring, citation checks, scripted controls, G2 and G7, report tables, cost receipts | Scripts |
| Gap search | Sonnet 5.5 (low or medium) and GPT-6.1 Sol (low) |
| Control verification, first-pass review, narrating orchestrator exceptions, PDF table extraction drafts | Sonnet 5.5 or GPT-6.1 Sol (medium) |
| Mapping | Fable 5.2 (high) and GPT-6.2 Astra (high) |
| Pre-keys | Opus 5 (high) and GPT-6.2 Sol (medium); Gemini 4 Carbon |
| Blind labels | GPT-6.2 Sol, Opus 5 (Sonnet 5.5 under test) and Gemini 4 Carbon |
| Gold panel; retrospective signature | Fable, Astra and Opus at maximum; a non-coordinating family signs |

**Quota rule.** Gemini runs out first, then OpenAI; Anthropic has the most headroom. Gemini starts its pre-key as soon as the first packet seals and labels as soon as its pool seals, and is used only for full blind grading. OpenAI capacity is reserved first for mapping, grading and signing. If Gemini has no window, outputs are marked two-family provisional and back-filled at reset. No role is ever moved to a second Anthropic model to cover a missing family.

**Budget per four-case round:** about 37M tokens for roles, 5M for the coordinator and 3M for review. A role that hits its cap yields an incomplete scope, logged as such. Packets and denominators are never shortened silently.

**People.** Custodian questions are drafted from the mappers' factual questions and attached to graph nodes as open questions. Nothing is sent without Brett's approval of the recipient, no step waits for an answer, and an answer is context, not an answer key (v2.3).

## 3. Procedure for one round

1. Seal the design, briefs, predictions, tools and the G2 targets (which stay hidden from mappers and graders).
2. Harvest, then draw with `draw.py --cases`; seal the draw and the case files.
3. Run the librarians' gap searches. Freeze each packet with `packet.py`, then seal. Start Gemini's pre-key on the first sealed packet.
4. Run the mappers and the other pre-keys in parallel. Seal each when it finishes.
5. Draw the controls for each packet from the bank (and any scripted mutations); seal them.
6. Pool with `pool.py blind`, then seal. Each grader starts phase 2 as soon as its own pre-key and the pool are sealed.
7. Seal the labels. Run the scorer, `check_citations.py`, G2 and G7. The orchestrator writes the report tables and cost receipts; the coordinator writes only the prose.
8. Review in one pass (report, retrospective and signature together) by at least two families, one of which did not coordinate.
9. Update the ideas register (§5 rule 11).

## 4. Measures

All rates are counts with denominators.

**Graders**, on natural items only:
- Fleiss κ, raw agreement, Gwet's AC1, and specific agreement on "not true". AI labels count as a provisional reference only when κ ≥ 0.75.
- Leniency toward their own family, on contested items only. It is "not estimable" when there are none.

**Graders, on planted items** (reported apart):
- caught negatives (false or unsupported, not labelled true), exact labels on negatives, and true items accepted, by grader and by mutation type;
- falling below the ceiling is an expected diagnostic, not evidence of better grading.

**Mappers:**
- precision against the graders' majority;
- false and unsupported counts, and overclaims (basis tag judged wrong);
- majority verdict by basis tag. Descriptive only: *hypotheses* are unsupported items tagged inferred; *overreach* is unsupported or false items tagged printed or computed;
- the Brier score of p and the AUC of p against grader flags, with the flag count. Descriptive only, because they compare p with AI votes, not with the truth;
- recall of the graders' pre-key facts;
- fitness choice against the sealed pre-key majority, exact and as usable or unfit;
- fitness grades. When a scale or definition changes, report the old and new versions on the same sealed cases. Report decisions under a new definition separately, never by collapsing the old grades. Unanimity is a reliability diagnostic only;
- scripted quote and value checks.

**Stated estimates** (v3; replaces the fit categories). Each use gets either an estimate or "unfit" with the reason. An estimate has:
- estimand facets: population or unit, life stage, age class (including jacks), origin, sex, year basis (brood, ocean entry, return or calendar), spatial support, temporal window, estimate type, statistical modifier, and a free-text remainder;
- value or bound, units, uncertainty and its kind;
- input figure IDs and the adjustment as arithmetic a script can run.

Graders give their own estimate in the pre-key. Report agreement on estimand facets and on value (within the sealed tolerance) separately. A correct value for the wrong year, unit or estimand fails.

From round 5, facets are structured (a rule 8 repair after round 4, where free-text facets put the joint score at its floor). Life stage, age class, origin, sex, year basis, estimate type and statistical modifier take values from short lists in the mapper brief; unit, spatial support and temporal window are compared by their parts (species, area bounds, dates). `unknown`, `not_applicable` and `unmapped` are separate values, and two `other` values never match only by label. The bridge is a frozen deterministic crosswalk from the round 4 free text, with old and new match counts and crosswalk coverage reported on the sealed round 4 pairs. More matches on equivalent descriptions are expected; they are not better accuracy.

**Other:**
- discovery by each librarian, after the harvest;
- tokens, quota units of each family (share of its window) and wall time per role, including the coordinator's, with quota waits apart from work;
- the outside-reference tests of section 7. Agreement between models is never reported as accuracy.

**Return on tokens** (a separate experiment, never a graduation criterion). Screening: one role at a time, models and effort levels (low, medium, high, max) on fixed evidence bundles, two paired clusters per cell, run order randomised, scorers blind to the arm. Confirmation: one challenger against one baseline per role, paired on four unseen clusters per round for five rounds. Plot quota units per cluster (log scale) against gold agreement and must-find recall, with the section 7 results alongside. A cheaper setting is adopted only if it loses no more than 5 points on recall and on externally supported agreement.

**Gold bank** (a separate experiment). Two models of different families at maximum propose each answer independently, attack each other's best case by a different evidence path, and a third family solves contested items before reading the attacks. A deterministic check settles what it can; otherwise alternatives and dissent are stored, or the item is "indeterminate", with no majority tie-break. Externally supported and panel-only keys are separate strata. The bank is sealed, versioned and retires exposed items. Rounds 1 to 3 seed a regression bank only. The gold measures conformance to an argued reading of a fixed packet, not scientific truth.

Report intervals only once there are 20 or more independent document clusters. Planted and known-answer rates are never pooled with natural rates.

## 5. Retrospective procedure

1. One page, written within a day, from the scored outputs only. The coordinator seals a draft before reading any review.
2. Check the preregistered predictions.
3. Propose at most two changes. Each must name:
   - its evidence: an outside-reference result (section 7), a known-answer result, a planted-item result, or a reliability failure under rule 8. Grader preference never counts;
   - the metric it should move, and in which direction;
   - its cost.
4. One in, one out: each new field, tool or criterion replaces an existing one. Keep at most five generic tools and no stock-specific checkers.
5. Delete anything that has not contributed to a confirmed finding in two rounds. "Contributed" means changed a reported number, a routing decision or a person-queue item.
6. A reviewer from a family that did not coordinate the round signs the page.
7. Keep the mapper brief to about one page.
8. A reliability failure on sealed outputs may justify repairing a measurement: clarifying a definition, or removing a measure. A reliability failure means κ below 0.40, specific agreement on "not true" below 0.50, or a measure at its ceiling or floor. The repair needs a bridge: the old and new versions reported on the same sealed cases. It never justifies:
   - adding a measure;
   - relaxing a threshold;
   - choosing a preferred figure;
   - dropping a strict grader;
   - claiming an accuracy or biological-correctness gain.
9. No change may be justified by a rise in majority precision or κ alone. Precision is always reported with recall and the hypothesis count. Model recall is not completeness.
10. Sheets for people are judged by the people who answer them: response, time taken and objections to wording. Rule 3's evidence types do not apply to them. This exemption covers sheet wording, routing and answer format only. It does not exempt changes to evaluation sampling, key eligibility or scoring from rules 3 and 4. No sheet reaches anyone until Brett approves the recipient.

11. The retrospective ends by updating the ideas register: each change and next step becomes an idea with impact, confidence and effort scores (1 to 5) and its evidence; only ideas the round gave evidence on are rescored; a model from another family reviews the score diff. Until Brett rules on a hub `I-` item kind, the register is section 10 of the strategic plan.

Rules 8–10 were accepted, with the amendments above, by the round 2 signer (openai/gpt-6.2-sol).

## 6. Tools

`scripts/blind_loop/`:
- `draw.py`: the draw and the case files;
- `packet.py`;
- `pool.py`: `blind`, and `score` with `--authority`, `--edits` and `--sheets`;
- `check_citations.py`.

Added after round 4: `pool.py facets` (the frozen facet crosswalk in `facets.py`, with its bridge report), `pool.py bridge-r3`, `pool.py reference g2 --annotate` (dispute annotations and consistency checks), `calendar.py crosswalk` (age notation and brood, ocean-entry and return years) and packet data-file summaries (`summaries/`).

Planned for v3 (each replaces manual coordinator work, so the five-tool limit of rule 4 counts the orchestrator as the one new tool; the others are subcommands of it or of `pool.py`): `loop.py` (orchestrator: seals, resume, report tables, cost receipts), `loop.py harvest`, `pool.py controls`, and `pool.py reference` for G2 and G7.

Tests are in `tests/test_blind_loop.py`. The authority table, `data/intake/authority.json`, is kept by a person. Each round's edits to custodian questions are in its `coordinator/sheet-edits.json`.

## 7. Graduation gate: outside references, no human key (v2.3)

Brett set the design principle on 2026-11-27: no human in the loop and no human answer key. People are fallible too, and the loop exists to gather evidence that sits outside anyone's memory. This gate replaces the human-key gate of v2.2. It was reviewed in round 3 by openai/gpt-6.2-sol (signed with amendments) and google-gemini-4-carbon, and their amendments are applied.

### Principle

Agreement between models cannot find an error that every model shares, for example a wrong figure that every source repeats. So each test below uses a reference that comes from outside the models but needs no person in the loop: planted mutations, published results, later revisions, raw data and arithmetic.

### Tests

| ID | Test | Reference | Pass |
|---|---|---|---|
| G1 | Plant check (operational, not a graduation criterion) | Verified negative plants and verified true plants (positive controls) | Any miss marks the grader broken; specificity is reported with sensitivity |
| G2 | Reproduce published results | Derived results that the sources publish (totals, trends, CPUE, stock proportions). The targets and their duplicates are sealed away from the mappers, and scripts recompute them from versioned raw records | ≥ 0.80 reproduced within a tolerance based on rounding or on the effect on decisions, or the difference explained with a citation. Cited discrepancies are counted separately. 0 silent mismatches. Matching a publication can reproduce its error |
| G3 | Hidden revisions | Documents from before a known erratum, revision or supersession, with the later document withheld, plus matched controls that were never revised. Revisions with no earlier warning sign are excluded | ≥ 0.70 of the later-corrected issues flagged as contested, superseded or unfit, with the false-flag rate on controls reported |
| G4 | Citation integrity | Scripted check against the packet's own text, plus a visual check of table cells and rendered image pages | 100% of quotes resolved at the cited page. Unresolved and fabricated are reported separately. 0 fabricated documents |
| G5 | Stability | A second independent run (other librarian and mapper families, another packet build, another seed) | ≥ 0.85 same estimand and value per cell, within tolerance; every difference flagged. This test detects instability, never a stable error |
| G7 | Scripted invariants | Rules that hold whatever any model says: no join fan-out on cruise, station, event and specimen keys; every zero-catch haul kept; specimen counts no greater than catch; stock probabilities summing to 1; effort and swept area positive; positions, depths, temperatures and salinities inside physical bounds | 0 violations, or each one explained with a citation |
| G6 | Defect escape | A fixed, independent audit of critical outputs, omissions and unanimous accepts, with its search effort sealed in advance | 0 errors that change a headline result. Zero finds without stated search effort means nothing |

Before the gate certifies any graph output, it seals the denominators, the minimum coverage by independent cluster, the tolerances, and hard stops for any silent critical failure. Thresholds are never met by abstaining or by flagging everything.

**G2 disputes are annotations only** (round 4). A cell where every role agrees within tolerance and all differ from the target is annotated `consensus_against_target`; if the target also fails a sealed consistency check in its own table (a percentage, row total or column total), it is annotated `target_internal_inconsistency`. The classes, denominators and verdict do not change, and the cell stays nonpassing until independent adjudication resolves it. Consensus never exempts a cell. For adjudication, seal the source locators, file hashes, consistency arithmetic and raw-data lineage.

### What the gate cannot show

- Errors that all sources share and that no published result, revision or raw data exposes.
- Facts that exist only in a person's memory. The graph records these as "not established by the documents" and attaches the open question to the node. Nobody waits for an answer.

### What stays

- CARE and Indigenous data holds. These concern rights, not accuracy, so the hold rule stays unchanged.
- Custodian questions as an output attached to graph nodes, not as a gate.

### What goes

- The assessment-scientist sheets and the human-key thresholds in v2.2 §7.

### Route to the IYS High Seas Expeditions graph

Round 3 (spawner abundance) is the last escapement round. Round 4 is an IYS pilot on the 2019, 2020 and 2022 expeditions. A pass on G2 and G7 in the pilot is not graduation: G2 tests reproduction, not source truth, and G7 tests integrity, not accuracy.

**Sealed before round 4 starts** (conditions of the v3 signature):
1. *Reference fixtures:* for each G2 cell, the source, version and hash, the raw-field lineage (including separate GSI files), filters, units, denominators, coverage by cluster and tolerance. Outcomes are reproduced, explained, failed or untestable, defined in advance; a missing input never passes. The target publications are fixed reference fixtures, never unseen cases.
2. *Join and biology rules:* cruise and gear sampling strata, effort, zero-catch versus unsampled, key cardinality, specimen and GSI checks, hard stops, the age and calendar conventions, probabilistic stock and cohort crosswalks, provenance and CARE holds. Bristol Bay catches are sampled observations, not river-cohort abundance.
3. *Leakage and partitions:* verbatim hypotheses, generic briefs, the eligible frame, cluster and deduplication rules, seeds, access manifests, controls, the development, confirmation and regression partitions, and the quota-stop and first-pass rules.

G2 recomputes published expedition results (first fixtures: Neville and Beamish 2022, NPAFC Technical Report 18, Table 2; Weitkamp et al. 2024, NPAFC Bulletin 7, Table 4) from the raw Darwin Core records. G7 runs on the event, catch and specimen joins. The hypotheses come verbatim from the cruise plans (NPAFC Doc. 1995, Annex A), not from model memory. The expeditions caught too few Fraser sockeye to follow Fraser cohorts as catches, so IYS data enter the cohort products as conditions, a species-level winter index and validation, and as stage observations only for Bristol Bay sockeye in 2019 and 2022.

**Round 4 result.** G2 found one published cell that is likely a transcription error: the raw data and the table's own percentage disagree with the printed count. The details stay in the local round 4 report until the authors are told. Five of 15 catch cells were outside tolerance for all five roles; G7 found no violations. The 2019 and 2020 sockeye GSI files are not public, and the 2022 GSI groups are too broad to identify a river stock.

**Sealed before round 5 starts** (conditions of the round 4 signature):
1. *Stock attribution:* group-to-river limits and missing-GSI handling. Broad groups cannot identify Chilko, Egegik or Kvichak; high-seas data enter as ocean-condition covariates, not river abundance.
2. *Cohort reconstruction:* age and annulus conventions, brood–smolt–return conversions, harvest and jack treatment, denominators, revision precedence and unresolved ages. Versioned Chilko and ADF&G targets and their duplicates are withheld by a separate step.
3. *Survey comparability:* gear, area, season and effort strata; zero against unsampled; join cardinality; age-selection checks; tolerances, coverage and hard stops; separate development and unseen confirmation clusters.
4. *Age and calendar crosswalk:* a deterministic table from brood year, freshwater age, ocean age and capture month to ocean-entry and return year, with zero tolerance on years, for Gilbert–Rich and European notation.
5. *Censoring and leakage:* a completeness cutoff and edition for recent brood years; G2 fixtures from raw components (escapement, catch by age) with the check that ages sum to the total, because brood tables hold inputs and targets together.
6. *Open from v3:* the stated-estimate bridge on the round 3 sealed decisions, and the frozen facet crosswalk.

**Round 5 result.** Two clusters: Chilko (the PSC stock-recruit dataset; mostly reading) and Egegik and Kvichak (published returns by age withheld, reconstruction inputs kept). Bristol Bay escapement was reproduced by every role. Returns by age reconstructed from the raw inputs came close to the withheld published cells for some roles (best median error 5.4% for Kvichak) but reproduced only 9 of 50 at the sealed tolerances; that proximity is descriptive, not a G2 pass. Graders split on whether an unpublished reconstruction is usable (claim-label κ 0.179 in that cluster).

**Amendments from round 5** (signed with amendments by openai/gpt-6.2-sol):
- *G2 "explained" needs a locator:* a discrepancy note counts only if it cites a packet document and page for a competing printed value or a stated estimand difference. Bridged on rounds 4 and 5.
- *Usable, clarified:* a value is defensible only with cited inputs, runnable arithmetic and a warranted allocation; where the allocation is not identified, a bound or `unfit` is defensible. Bridged by a blind regrade of the round 5 estimates under both definitions.
- *Bounds:* a bound that contains the target passes G2 under the existing rule, so bound widths are reported with G2.
- *Relative error* on derived targets is descriptive only; it never relaxes a G2 threshold.
- *Facet crosswalk v2* is deferred to a later retrospective (rule 3 allows two changes).

**Round 6** builds local, provisional cohort products (D1 rows for Chilko, Egegik and Kvichak, brood years 2015 to 2019) from published values in a sealed, twice-read pass, with reconstructions kept as labelled computed cross-checks. They are not certified model inputs.
