# D2 cohort exposures

D2 describes conditions during conventional stage windows, not where fish were observed or what caused a return. Join to D1 on its printed population key, brood year and full European age. D1 rows that print a Gilbert–Rich age (`age_basis` = `Gilbert-Rich`) join after conversion with `cohort.calendar.Age.parse(age).european`; rows with only a freshwater age are not full age paths. Districts and rivers are separate keys; age composition does not weight the rows. `cohort.calendar.Age` supplies the smolt year, ocean winters and return year.

Run from the repository root with Python 3.13+, DuckDB and Poppler's `pdftotext` on PATH. Use a local intake directory containing the Chilko and Bristol Bay D1 exports and the IYS v4 integrated CTD CSV. Fetch checks the D1 export hashes. Source evidence and all generated tables stay outside git.

```sh
python -m cohort.exposure fetch RAW_DIR --intake data/intake
python -m cohort.exposure fetch-usgs USGS_RAW_DIR
python -m cohort.exposure build RAW_DIR NEW_OUTPUT --usgs-raw USGS_RAW_DIR
python -m cohort.exposure refetch RAW_DIR NEW_REFETCH
python -m cohort.exposure refetch-usgs USGS_RAW_DIR NEW_USGS_REFETCH
```

`fetch` binds every response and local input to its URL, UTC retrieval time, byte count and SHA-256 in `manifest.json`. Interrupted downloads can resume at verified responses. HYDAT canonical JSON drops only the root response timestamp: feature order, values, flags and links remain significant. A multi-response version digest hashes a compact, sorted UTF-8 JSON object of filenames and canonical hashes. `refetch` repeats every measurement request for HYDAT, OISST, PDO and NPGO and compares hashes. `build` verifies the pins and never uses the network. Use fresh output directories; compare builds using the same DuckDB and Poppler versions.

`fetch-usgs` pins the original bytes, retrieval times and canonical hashes for the two USGS daily-mean series. `refetch-usgs` compares those pins after dropping only the root `timeStamp`, checks one daily discharge through legacy NWIS, and writes `USGS_RAW_DIR/refetch.json`. The build requires the separate pin directory when Kvichak is present. Offline build rejects incomplete HYDAT page chains, including a missing first page for a planned date range. To run the optional byte-identical rebuild test, set `COHORT_EXPOSURE_RAW` to `RAW_DIR` and `COHORT_USGS_RAW` to `USGS_RAW_DIR`, then run `python -m pytest -q tests/test_exposure_inputs.py -k local_exposure`.

`d2.parquet` contains a row per population × brood year × age × stage × ocean winter ordinal (when applicable) × variable × statistic. Dates are inclusive. Source and version identify the evidence; units are null when unavailable. Rows describe:

- Incubation, lake rearing and outmigration: Chilko outlet daily mean discharge (window mean and max) and daily mean water level (window mean). Flagged values count toward statistics and coverage; the note counts days by the publisher's symbol for that variable. A freshwater age of zero gives an inapplicable lake window. Egegik river and district freshwater rows retain explicit outlet gaps.
- Kvichak freshwater: **assumption A1-kvichak-iliamna-proxy** uses USGS 15300300 (Iliamna River near Pedro Bay), an inflow tributary about 125 km from the outlet, as an index of year-to-year variation. It does not measure spawning-site, lake or outlet conditions. The assumption is weakest for outmigration. Flow and water temperature each have a window mean and a window maximum of the published daily means (`00003`), in their original units. Every nonempty window has status `proxy`, even below 80%. Its note carries the assumption and the count of provisional days when nonzero.
- First marine summer, each ocean winter and return migration: full-resolution OISST v2.1 temperature. Within each day, valid interior grid cells are weighted by cosine of latitude; the window mean weights valid days equally. Shelf boxes differ by stock system; the winter box is shared. PDO and NPGO use equally weighted monthly basin indices.
- Ocean winters and returns: the North Pacific total pink abundance printed for the winter's January year or the return year. `pink_cells.csv` preserves text-layer tokens, the printed unit field and the edition/page/year/column cell identity. No component sums or catch proxies.
- Selected expedition winters: a point sample of CTD casts in the box and window. Average valid temperatures at 0–10 m inclusive within each cast, then average the casts. These are sampled conditions, not cohort catches.

Daily and monthly coverage divides valid periods by calendar periods, including dates absent from a source's time axis. One valid observation suffices for a value. Below 80%, the label is `partial` (or `proxy` for the tributary); the maximum is over observed periods only and the mean can be biased if gaps cluster. With zero valid observations the value is null. A printed annual value has full coverage. For CTD, `n_obs` counts qualifying casts and coverage counts distinct sampled days divided by window days; there is no 80% cutoff. The note counts distinct in-box, in-window casts without a valid 0–10 m temperature when any occur. `coverage.parquet` collapses statistics sharing coverage; `coverage.md` counts statuses by population, brood year and stage, lists reasons and proxy coverage, and tabulates casts against the actual D2 windows. Its excluded-cast total counts an event once even when age paths share it. Technical reproducibility does not establish scientific or redistribution approval.
## Extending monthly index windows

Run `python -m cohort.release rc4 --help` for the offline release command. Supply the assessed RC3 directory, its trusted manifest digest, the intake containing its pinned D2 manifest, index re-fetch and policy files, a population with existing stage conventions, and inclusive brood-year bounds. Use a fresh output directory for each build. Run `python -m cohort.release check OUTPUT REPEAT` before using the local candidate.

Only admitted full D1 ages in that population and brood range generate additional rows. Each marine window receives both monthly indices, even when the source has no months in the window. Overlapping index rows must reproduce the previous release, including evidence and holds. Other exposures retain the prior domain. `join.json` reports that domain and the index extension separately; the latter checks stage dates and winter ordinals as well as distinct age paths. For a **complete** monthly window require `coverage_fraction = 1`; the release's `covered` label alone allows missing months. A basin index is not an observation of conditions at a fish's location.

## Chilko coastal SST (RC6)

Install `netCDF4==1.7.5.1.post1` in the cohort environment. Use a pinned RC5 release, the [NOAA ERSST v5 monthly grid](https://downloads.psl.noaa.gov/Datasets/noaa.ersst.v5/sst.mnmean.nc) matching [the source pin](../cohort/release_ersst.py), and an RC5 bundle contract for the comparison brood IDs. The download URL rolls forward. The offline build checks the file digest before reading the grid.

```sh
python -m cohort.release rc6 RC5 sst.mnmean.nc model_contract.json NEW_OUTPUT --trusted-manifest-sha256 RC5_PIN --contract-sha256 CONTRACT_PIN
python -m cohort.release check NEW_OUTPUT REPEAT
```

Repeat the first command with a fresh output directory named `REPEAT` before running the second. The build compares all inherited rows and CSV bytes with RC5. The check repeats the comparison against the saved fingerprints, validates the new rows against the monthly series and admitted ages, and compares both builds. See `join.json` for coverage and equality checks.

For each admitted Chilko full age with one freshwater winter in brood years 1952–2017, `sst_ersstv5` averages June through October of the smolt year equally. It requires all five months and a stable mask. Each monthly mean weights valid cells in `bc_seak_shelf` (51–58°N, 137–128°W) by cosine of latitude, halved at 58°N and again at 128°W. The regional reconstruction carries no inference about fish locations. [Huang et al. (2017)](https://doi.org/10.1175/JCLI-D-16-0836.1) describe the product.

`ersst.json` records provenance, weights, monthly and summer means with both edge rules, and their differences over distinct comparison broods. Only the half-weight result enters exposures. The contract supplies only split IDs and the RC5 reference for that check. For a bundle, select `table = "exposures"` and `where = {variable = "sst_ersstv5", statistic = "mean", stage = "first_marine_summer", age = "1.2", region = "bc_seak_shelf"}`. The variable stays source-native pending semantic review.
