# Write a PSC population recipe

Write the recipe from the source files, source documentation and `targets.md` for your stock and edition. Copy the TOML structure from [`chilko.toml`](../cohort/recipes/chilko.toml), not Chilko's selections. A recipe is a set of source locators and rules, not a place for example counts, tolerances learned from an output, or assertions about a particular source cell. An input is restricted if a custodian shared it privately or its terms forbid hosted processing. For restricted inputs, a hosted agent uses the profiler, difference classifier and private-command wrapper instead of opening CSVs, Parquet files, the oracle, raw logs or generated D1. The `local-only` and `redistribution-unconfirmed` labels limit republication and rehosting, not reading; `care` blocks public output. If an authority, identity or expectation cannot be resolved from the material you may read, stop that claim and record the gap for the coordinator.

1. Set `schema=1`, `edition` and `identity.code` (as text), `name`, `evidence` and `mapping_conflict`. Use the CSV code/name pairing as ruled in targets even when a documentation table differs. `identity.external` optionally lists `{scheme,id,evidence,relation}` for a DFO CU or PSE key; only `pending` and `comparison only` are supported. Do not join on a common name. List mistaken identities or scopes under `near_misses`.
2. Pin each `[sources.NAME]` by intake-relative `path` and whole-file `sha256`. `summary` and `detail` use the exact keys in the template. Add `documentation`; the executor verifies the pin, not the text. Other evidence sources can be pinned, optionally `optional=true` when the check is explicitly optional. Omit Chilko's PSE and reference inputs and `[auxiliary]` for stocks without those specific historical comparisons. No paths to a historical D1 or release.
3. Set `row_set` to `summary` or `detail` as ruled: one D1 brood for every distinct brood year of that stock in that source. `detail` may contain broods absent in summary. It is not a rule to replace a missing summary cell with a detail value. Declare `ages` from the target's full age paths, in output order; `notation='Gilbert-Rich'`. Do not assume a dominant age or the template's juvenile stages. Choose `[[measure]]` blocks from the available columns, targets and intended estimands; do not infer fry/age-specific smolts from adult age composition.
4. Each measure declares `stage`, `estimand`, authoritative `source`, literal `column`, event `basis` and either integer brood-year `offset` or `expand='ages'`. For a juvenile give its `age` and `age_basis` only if established. For recruits, `column='recruits_age{age}'` expands over the selected summary columns; in detail, `column='num_recruits'` selects by stock/brood/age. Return year is brood plus the first Gilbert–Rich digit, checked against detail. A brood-level detail measure can repeat over ages: every repeated token must match; keep the records as witnesses, don't sum them.
5. For a summary recruit, an optional detailed `witness` names its column. `compare='exact token'` checks spelling too; `compare='decimal'` permits formatting differences but never a changed numeric value. Neither rounds a value. `NA`, empty, absent record and measured zero stay distinct. An absent required witness for a populated summary recruit fails. Never turn absent records into zeros. Unit is fish and uncertainty is not supplied for this source family.
6. `[flags].brood` and `.return` name **detailed CSV columns**, not values. Brood flags (spawner exclusion, channel, supplementation, spawning events) join on stock/brood. Return flags (Big Bar, run size, recruit exclusion and assessment methods) join on stock/return year for age-expanded measures. Keep the record number of each matching row, including repeated or conflicting labels; a publisher flag neither deletes data nor grants a use.
7. `[censor]` has `rule='missing required age or explicit brood year'` and `years=[...]` from targets. Missing any selected recruit age, or being an explicitly censored first/last/other brood, marks the brood partial without deleting or filling its values. `[expect].stages` names represented stages; `.locators` lists `source:column` witnesses and `.censored_years` optionally asserts the exact set on an all-years build. Never use a documentation figure as a measured expectation.
8. `rights`, `holds` (must include `local-only`) and `assumptions` accompany every derived cell. `pending` on a measure lists unresolved meanings, e.g. enhanced-spawner inclusion or smolt age in a particular reference. `terms` is a list of existing absolute IRIs supplied by a reviewed mapping, not a term-minting mechanism. RC2's native observations carry textual facets, not a shared measurement IRI; omit unsupported bindings. `[[checks]]` records `source`, `column`, `scope`, `evidence` and `relation` (`independent`, `dependent`, `pending`). These declarations describe checks; they **never** promote evidence or assert that a check ran. Do not count an aggregate comparison as validation of its contributing cells.

For a `[[checks]]` rule, `fixture` names a pinned JSON source, `slot` is its identifier template with `{year}`, and `years` selects brood years (summary) or return years (detail). `return_age` optionally restricts an aggregate to one total-age digit. The local fixture supplies the printed reference, tolerance, locator and independent extraction. Summary checks use the exact selected cell; detail checks require one row for every declared contributing age across **all** brood years. No check runs for an absent optional fixture; never treat that as agreement. Executed comparisons are written to private `references.json`.

A detailed brood row can have no age, return year or recruit count yet. It still defines a brood and supplies brood-level observations and flags. It cannot witness a recruit or supply return-year flags. A populated recruit (including zero) with no age, or an inconsistent return-year calendar, is an error. Use column names from the pinned CSV header if the documentation spells a locator differently.

## Build and check locally

For a summary row set, optional `[added_broods]` requires `source='detail'`, integer `through` (inclusive; no default), and `pending` (a nonempty list of nonblank strings). Every measure then needs an explicit `added_column` in the detail header, even if no years are added. Put the exact full-source list of admitted years in `[expect].added_years`, even for a selected build. A source's omission of a brood is labelled, not followed. Only broods absent from the summary qualify. Their brood measures cite the first detailed CSV record in file order; evidence retains every record, whose tokens must agree. Recruits cite their detailed record in both pointers; no record means `source row absent` with both pointers blank. No summary witness comparison runs on added broods. `added_brood=true` and the additional pending strings travel on each such evidence row, including censored rows. Existing broods are never filled. The executor refuses an undeclared age with a populated summary recruit or any aged detail record for the stock, including outside the requested years.

Complete extension example for a two-measure invented recipe (add these tables and measures to the usual identity, source pins, age list and other required declarations):

```toml
[added_broods]
source = 'detail'
through = 2080
pending = ['summary membership unresolved']

[expect]
added_years = []
stages = ['parent spawner','recruit']
locators = ['summary:total_broodyr_spawners','detail:num_recruits']

[[measure]]
stage = 'parent spawner'
estimand = 'total spawners'
source = 'summary'
column = 'total_broodyr_spawners'
added_column = 'total_broodyr_spawners'
basis = 'spawning'
offset = 0

[[measure]]
stage = 'recruit'
estimand = 'returning recruits'
source = 'summary'
column = 'recruits_age{age}'
added_column = 'num_recruits'
basis = 'return'
expand = 'ages'
witness = 'num_recruits'
compare = 'exact token'
```

### Score one stock

Run `python -m cohort.oracle build SPEC.json INTAKE NEW_ORACLE`, then `python -m cohort.oracle score SPEC.json NEW_ORACLE STOCK_CODE D1_DIRECTORY NEW_REPORT.json`. Use fresh local destinations. The build reads the pinned summary and detail CSVs, not a recipe. Its local JSON spec declares `edition`, `sources`, `ages`, `through`, `brood_columns`, both `flags` grains, reason-to-string `pending`, and `stocks` keyed by code. Each stock names its identity, summary and added years, year-to-reason `censor`, and included brood `columns` with optional `age` and pending IDs. `facts` binds target counts or distributions to inventory checks. The report includes each logical cell, status counts and failing cell locators with difference classes. Any failure exits nonzero. Excluded cells must not create another D1 row. Censoring precedes pending but does not excuse a token, locator or flag mismatch. An added brood retains its pending reason even when censored. Treat the spec, oracle, score and console output as local data, subject to the same reading and redistribution boundaries as the sources.

From the source checkout, use `python -m cohort.recipe RECIPE.toml SEALED_INTAKE NEW_OUTPUT` with an absolute intake and a fresh local destination. If any input is restricted, run the command through the private wrapper below. For unrestricted public downloads, run it directly, read the output and inspect its differences from the oracle. `observations.csv` is D1; `evidence.jsonl` attaches states, repeated-record provenance, policy, pending semantics, flags and censoring at stock/year/source-column/age. `recipe.toml` travels with them. This is source-native evidence, not a release, survival calculation or approved mapping. For the historical RC2 interface, `python -m cohort.chilko --intake V --output NEW_OUTPUT [--years FIRST-LAST]` projects the same extraction into the existing five files. Its coverage layout, two CU comparison and private round-5 fixture checks are historical adapters, not defaults for other stocks.

`python scripts/private_run.py --logs PRIVATE_DIR --cwd CHECKOUT -- PYTHON -m cohort.private_tools profile SOURCE --local-output NEW_JSON` computes file and stock-column summaries locally. Replace the subcommand with `classify OLD_CSV NEW_CSV --keys STOCK YEAR [AGE] --columns COL ... --local-output NEW_JSON` for uniquely keyed numeric columns. Non-numeric unresolved differences are not classified. For long D1, partition locally by measure/column first; never silently overwrite duplicate keys. `--local-output` stays private, **including identifiers from unreviewed files**. Use mode-0700 log and temp directories, a restrictive umask, read-only views, no network, `PYTHONDONTWRITEBYTECODE=1`, and trusted commands. No model-supplied predicates on private cells. The wrapper is a log boundary, not an OS sandbox. Do not give it arbitrary untrusted programs.

By default only a random log locator and process status leave. Do not query singleton test predicates or expose a failure frame that identifies a source assertion. `--reviewed-code PATH` is for pre-screened, non-disclosing frames only. Suppress test cases entirely unless **static**, pre-reviewed labels and outcomes are safe in combination; never parse pytest parameter IDs. The optional `--facts`, `--binding`, `--review`, `--review-pin` arguments are controlled by the local operator: a reviewed JSON `{kind, binding, packet}` selects an **exact** approved payload, not a reusable wildcard. Its trusted whole-file digest must be supplied separately. Bind `recipient_use`, `inputs`, `comparator`, `prior_reports` to the actual authorized run and cumulative disclosures. Do not self-approve new fields or generate trusted pins from candidates. Screen candidate facts locally against comparator knowledge, logical implications and earlier disclosures before signing off; in particular a negative presence answer can reveal every state in a series. Without a current review, withhold. No log bodies, traces, comparison values, or hashes of unknown literals are returned.

`python scripts/round_ledger.py ROUNDS.csv` validates the local ledger and prints selected trends. UTC instants must be timezone-aware. Shares are exact fractions or decimals, supported by both complete totals. Put per-field `file#section` references and missing reasons in JSON objects in the corresponding CSV columns. Blank means unentered; unknown, not applicable and not run are explicit states. Validate through the private wrapper for a real ledger; do not export the trend table unreviewed.
### Reading a recipe export

`python -m cohort.slice build EXPORT NEW_STORE --dataset ID` keeps native rows from the three-file recipe bundle. Every stock/year/column/age slot needs one matching evidence record. The store preserves each source status, null record pointers on absent primary rows, and the full row evidence; the slice manifest records the three file digests. No age, calendar or smolt-scope interpretation is needed to retain the native row. Use the guarded release or join commands for derived uses.