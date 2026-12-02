# D2 cohort exposures

D2 describes conditions during conventional stage windows, not where fish were observed or what caused a return. Join to D1 on its printed population key, brood year and full European age. D1 rows that print a Gilbert–Rich age (`age_basis` = `Gilbert-Rich`) join after conversion with `cohort.calendar.Age.parse(age).european`; rows with only a freshwater age are not full age paths. Districts and rivers are separate keys; age composition does not weight the rows. `cohort.calendar.Age` supplies the smolt year, ocean winters and return year.

Run from the repository root with Python 3.13+, DuckDB and Poppler's `pdftotext` on PATH. Use a local intake directory containing the Chilko and Bristol Bay D1 exports and the IYS v4 integrated CTD CSV. Fetch checks the D1 export hashes. Source evidence and all generated tables stay outside git.

```sh
python -m cohort.exposure fetch RAW_DIR --intake data/intake
python -m cohort.exposure build RAW_DIR NEW_OUTPUT
python -m cohort.exposure refetch RAW_DIR NEW_REFETCH
```

`fetch` binds every response and local input to its URL, UTC retrieval time, byte count and SHA-256 in `manifest.json`. Interrupted downloads can resume at verified responses. HYDAT canonical JSON drops only the root response timestamp: feature order, values, flags and links remain significant. A multi-response version digest hashes a compact, sorted UTF-8 JSON object of filenames and canonical hashes. `refetch` repeats every measurement request for HYDAT, OISST, PDO and NPGO and compares hashes. `build` verifies the pins and never uses the network. Use fresh output directories; compare builds using the same DuckDB and Poppler versions.

`d2.parquet` contains a row per population × brood year × age × stage × ocean winter ordinal (when applicable) × variable × statistic. Dates are inclusive. Source and version identify the evidence; units are null when unavailable. A note gives source-specific unit or preliminary-index qualifications. Rows describe:

- Incubation, lake rearing and outmigration: Chilko outlet daily mean discharge (window mean and max) and daily mean water level (window mean). A freshwater age of zero gives an inapplicable lake window. Bristol Bay outlet flow and water temperature have explicit missing-series rows, without tributary substitutes.
- First marine summer, each ocean winter and return migration: full-resolution OISST v2.1 temperature. Within each day, valid interior grid cells are weighted by cosine of latitude; the window mean weights valid days equally. Shelf boxes differ by stock system; the winter box is shared. PDO and NPGO use equally weighted monthly basin indices.
- Ocean winters and returns: the North Pacific total pink abundance printed for the winter's January year or the return year. `pink_cells.csv` preserves text-layer tokens, the printed unit field and the edition/page/year/column cell identity. No component sums or catch proxies.
- Selected expedition winters: a point sample of CTD casts in the box and window. Average valid temperatures at 0–10 m inclusive within each cast, then average the casts. These are sampled conditions, not cohort catches.

Daily and monthly coverage divides valid periods by calendar periods, including dates absent from a source's time axis. Coverage below 80% leaves a null value (`partial`, or `missing` if zero). A printed annual value has full coverage. For CTD, `n_obs` counts qualifying casts and coverage counts distinct sampled days divided by window days; there is no 80% cutoff. `coverage.parquet` collapses statistics sharing coverage; `coverage.md` counts statuses by population, brood year and stage, lists reasons, and tabulates casts outside the box/window. Technical reproducibility does not establish scientific or redistribution approval.