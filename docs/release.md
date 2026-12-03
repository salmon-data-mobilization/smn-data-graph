# Local descriptive cohort release

A brood is population × brood year; a cohort is brood × age. The release keeps stated estimates separate from conditions during conventional stage windows. A citation, evidence status and basis, contrary checks, questions, assumptions, rights and holds travel with every row. They describe this use only: neither a model-input recommendation nor permission to deposit or redistribute data. Missing is not zero. PSE counts are attributed to the Pacific Salmon Foundation and stay distinct from PSC stock estimates. Publisher flags do not replace an evidence assessment.

From the repository root, with the cohort test environment installed:

```sh
python -m cohort.release build INTAKE NEW_OUTPUT
python -m cohort.release build INTAKE SECOND_OUTPUT
python -m cohort.release check NEW_OUTPUT SECOND_OUTPUT
python -m cohort.d1_join NEW_OUTPUT/exposures.parquet NEW_OUTPUT/observations.parquet
```

`build` requires a supplied local intake, not network access. Under it, supply `chilko-d1` and `round6-d1/build` (D1 observations, manifests, reference checks and printed cells); `round6-d1/read-fable/cells.csv`, `round7-exposure/pink_join.csv` and `round7-exposure/refetch` (independent evidence); `pse/dataset1` (CSV and record); `open-questions/index.json` (rights and questions); and `round8-release` (D2, PSC re-fetch CSVs/receipt, and the policy CSVs `holds_by_rights`, `contested_scope`, `assumptions`). `--d2 PATH` selects an alternative intake-relative D2. A USGS receipt and original responses under `round8-release/raw-usgs` support the proxy check; without the receipt, a proxy value cannot claim reproduction. Optional `round8-release/held_values.csv` has one `row_id` per decision-5 hold. Unknown or unmatched holds, IDs, invalid predicates and hash collisions fail closed. The tests make a small intake without using private records.

The command independently builds two fresh trees before installing one. `check` recomputes counts and the join in DuckDB, verifies the file inventory and reads both resources back through metasalmonpy. With a second tree it also compares every file by SHA-256. The manifest includes input pins, key fields, absence of PSE CU-years, questions outside scope, counts per question/check/assumption and per evidence/rights/holds group. Read it alongside the two Parquets or `sdp/`; keep these local. SDP metadata describes a draft mixed-measure table, not approved measurement IRIs.

The standalone join command accepts `TABLE D1 [D1 ...]` (CSV or Parquet). Both sides supply population (`stock` is also accepted), `brood_year` and `age`; D1 also supplies `age_basis`. Only full D1 age paths participate. Both sides parse their ages with `Age`; populations are compared literally. Repeated statistics/windows count once. The JSON lists every unmatched key in each direction; exit is nonzero unless all are allowed. For another use, `--allow FILE.csv` accepts exact keys with columns `side,population,brood_year,age` (`only_table` or `only_d1`). RC1 allows no exceptions.
For RC2, pass `--rc2 --d1 CHILKO_D1 BRISTOL_D1 --rules RULES --psc-refetch PSC_FETCH --pse-refetch PSE_FETCH` to `build`. These paths are intake-relative. The two-way D2 check covers brood years 2015–2019; earlier D1 age paths remain in the release and their count appears in the join report. PSE values are checked by CU, year and count field against the pinned re-fetch; its receipt carries the publisher's citation. A1 must match the proxy assumption verbatim in both release profiles.