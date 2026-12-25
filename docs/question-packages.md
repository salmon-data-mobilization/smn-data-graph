# Question packages

A question goes in. A Salmon Data Package comes out, with the rows that answer the question and a trace from each number to its source cell. If the sources cannot answer the question, the program refuses and says why. The build is deterministic and uses no AI model. [ADR-0004](adr/0004-question-packages-first.md) says why new work starts here.

A package is local. The program has no publish step, and a package gives no permission to redistribute. A verdict says that the meaning of a column fits the question. It does not say that an estimate is good enough for a use.

Run it from the root of the repository, in the environment of the root `pyproject.toml`:

```sh
python -m question_package check WORKSPACE [QUESTION] --trusted-holds-sha256 DIGEST
python -m question_package build WORKSPACE QUESTION NEW_PACKAGE --trusted-holds-sha256 DIGEST
```

`check` lists the faults in a workspace: the first one of each record, rule and question. Run it again after a repair: some faults are listed only when nothing else is wrong, and no quote is tested while a source, a table or a document has a fault. With a question it also prints each record with its verdict, the reasons, its digest and its review state, and the same digest and state for the overlap rules and the join. `build` runs the same checks first, tests the expectations of the question, and then writes the package to a new folder. Neither command prints a source value. The exit status is 0 for success, 1 for a fault and, from `build` only, 2 for a refusal. A refusal that the question expects gives 0.

The program reads the salmon vocabularies (smn and gcdfo) from their `main` branches and records the commits in the package. `--vocabulary snapshot` uses the pinned copies in `competency/snapshots/` and needs no network.

## Work on a new question

1. Write the question file. Say for each part of the meaning which values you accept. Use `"any"` only if you mean it, and add `"?"` to a list if you accept rows whose source does not state it. `unit` and `species` do not take `"?"`: rows whose source states no species answer only a question with `species = "any"`.
2. Find the sources that could answer it. Write one meaning record for each column that you need, and one for the nearest column that must **not** answer it. Do not describe other columns: `check` refuses a record that no question needs.
3. Copy the exact words of the publisher for each part of the meaning. If the publisher does not state it, write `"?"`. Do not work out a meaning from the numbers.
4. Name each table in `holds.toml`, with the rows that must stay closed, or with a sentence that says why no row is closed.
5. Run `check`, then `build`.
6. Get a review of the records by a model of another family, and record it in `reviews.csv` ([ADR-0003](adr/0003-graph-shape-and-internal-approval.md), decision 6). Until then the package calls them proposed.
7. Give the package to a person who knows the fish. The `README.md` in the package is written for that person. No study uses a package before that.

## Workspace

The workspace is a private folder. [`tests/fixtures/question_package/`](../tests/fixtures/question_package/) is a complete example with invented data.

| File | Holds |
|---|---|
| `workspace.toml` | Creator and contact of the packages |
| `sources.toml` | For each source: title, publisher, citation, address, licence, redistribution, the table files and the publisher's documents |
| `holds.toml` | The gate: every table that a record may read, with its SHA-256 and the rows that stay closed |
| `records/<source>.toml` | Meaning records |
| `relations.toml` | Optional rules that say which two records count the same fish |
| `questions/<question>.toml` | One question, with the records that must answer it and the ones that must not |
| `reviews.csv` | Optional: reviews of records, rules and joins, and the reading of a package by a person |

### Meaning record

A record says what one column means, for all rows or for the rows of one condition (`where`). `means` gives every part of the meaning that applies to the property: stage, level, sex, adjustment, origin, scale, how the number was made, maturity, statistic, year basis, unit, and for some properties length type or fishery. [`question_package/meanings.toml`](../question_package/meanings.toml) lists the permitted values, their shared terms, and in `[applies]` which parts belong to which property. If a question needs a value or a unit factor that this file does not have, add it there. A record whose unit has no factor to the unit of the question is refused, and a factor of 1 is never assumed. Four forms are possible:

- a value of the list;
- `"?"`: the source does not state it;
- `"!words"`: the source states something that the list does not have, in words that you choose;
- `"=COLUMN"`: it varies by row, and `codes` translates each printed code.

A part that has no sense for a stage, for example the maturity of smolts, is `"?"` in the record and `"any"` in the question. If a catch includes fish that were released alive, no value of `stage` fits: write `"!caught, kept or released"`. Only `"any"` in a question accepts `"!words"`, and `stage` cannot be `"any"`, so no question can use this record: name it under `refuse` with `stage`.

`level` says what kind of group a row is about: a stream, a stock, a Conservation Unit, an area or a region. Rows of different levels often count the same fish.

A spawner count takes the year basis `spawning`, `return` or `survey`, never `brood`. The shared term for brood year means the year in which the *parents* of the counted fish spawned.

`keys` says where the population, year and species of a row stand, and if you want them the region, the part (for example an age class) and a flag. A key is the name of a column, `"=words"` for a fixed text, `"?"` if the source does not state it, or `"sql:EXPRESSION"`, for example `"sql:left(Season, 4)"`. An expression can use only the functions in `FUNCTIONS` of [`question_package/sources.py`](../question_package/sources.py), and it cannot calculate. A row without a year is never used, and the package counts it. A year cell that is not blank must be four digits from 1800 to 2100. Any other text, for example `1990/91`, `1990.0` or `90`, stops the program: write an expression such as `"sql:left(Season, 4)"`, or take the rows out with `leave_out`.

`row` says in one sentence what one row of the record is, and the reading sheet prints it. If two rows have the same population, species, year and part, give `keys` a `part` that tells them apart. If nothing tells them apart, do not begin `row` with "one value for this": write for example "one visit to the stock", and the reading sheet counts the rows that repeat.

`where` picks the rows that the record is about. The package does not count the other rows, so compare the number of rows with the source. `leave_out` takes out rows that a person should not use, with a sentence `why`, and the package counts them. For both, text is compared as text: `Bear` is not `BEAR`. If a cell that a condition reads is blank, `leave_out` keeps the row, and `where` stops the program if the number cell of the row is not blank. A row with a blank number that `where` cannot decide is not in the record, and the package does not count it. Write `coalesce` or `is null` to say what a blank cell means.

`warnings` is an optional list of sentences that a reader of the package must see. The reading sheet prints them below a record that gives rows (it lists the first 12 records of a table).

The program reads CSV files as the publisher made them. A workbook, a file with a title above its header, or a file that is not UTF-8 or latin-1 needs a CSV copy first. Say in `publisher_file` where the original is. A cell that prints `NA`, `N/A`, `ND`, `null` or `.`, in capital or small letters, counts as blank in every column, also for a hold. Any other mark in the number column, for example `-` or `<5`, stops the program: take these rows out with `leave_out`. Two kinds of numbers stop it in the same way, and the fault gives their record numbers: a number that is not zero and whose size, without its sign, is below 1e-280 or is 1e280 or more; and, in `build`, a number of 16 digits or more that the validator of the package refuses in the unit of the question. That is a number just below a power of ten, for example `99.99999999999999` or `0.09999999999999998`, which a calculation can leave in place of 100 or 0.1, or a whole number of 29 digits or more. The package cannot hold these.

A document is plain text, HTML or XML. For a PDF or Word file, make a text copy and name the original in `citation`. A table cannot be a document, and a file of this workspace cannot be one. The program finds only the bytes that `holds.toml` pins, the tables in `sources.toml` and the files of the workspace, also under another name (a link or a hard link), not a copy with another line end or encoding. No hold closes anything in a document. So never name a copy of a table, or a report that prints closed rows, as a document. To quote the header of a table, make a text file that has only its header line.

### Holds

A hold is a condition on the columns of the source table, not on the names that a record gives them. It closes the full row, except the columns in `open_columns`. It states the exact number of rows that it closes, so a spelling error stops the program. A condition that cannot be decided, because a cell is blank, closes the row.

Three things make a hold too small, and the program cannot see them:

- **A count that comes from the condition itself.** It agrees with every mistake in the condition. Count the rows in another way, for example from a list of all names in the column that a person has read.
- **Text that is compared as text.** All cells are text, so `10` is less than `9`, and `Bear` is not `BEAR`. Use `cast` for numbers and `lower` for names.
- **A blank cell inside `concat_ws`, `coalesce`, `CASE` or `IS NOT DISTINCT FROM`.** These give false for a blank cell, so the row stays open. Add a condition for rows whose names are all blank.

Closed cells are removed before any text of a record runs. A package shows the number of closed rows, the open columns and the sentence `why`. All text that you write in a record, a rule, a question, a hold or `sources.toml` can also go into a package: a sentence, a fixed key, a code, a warning, a title. That can be the package of another question, also if all rows of the record are closed. So name no closed stock, year or number in any of these. The open rows can show what is missing: if other rows of the same stock are open, a gap in the years or in the record numbers shows which year a hold closes. A source file can have columns without a name. They stay in the file, but no hold, record or key can read them. Two tables with the same bytes stop the program, also if they are in two sources: a second name for a file could open the rows that its holds close. If two publishers give the same file, name it one time, and say in `warnings` of its records who repeats it.

The operator gives the SHA-256 of the approved `holds.toml` on the command line. Keep this digest outside the workspace, with the name of the person who approved it. A deleted or changed hold then stops the program. The digest finds a change. It cannot stop an operator who approves a wrong file.

Before you open a column, think about what it gives together with others. For fish with a fixed life of two years, catch plus spawners gives the recruits. A package also has the SHA-256 of each source file. If a hold closes only one or two numbers, a reader who has the rest of the file can find them by trial.

### Overlap rules

A rule in `relations.toml` says that the fish of one record (`part`) are also counted in another (`whole`), and on which keys the rows meet. Without a mark, the program keeps the whole and leaves the part out. If a part has another name than its whole, `population` names the part and `whole_population` the whole, and `on` does not have `population`. A rule works inside the table of one need. Between two tables it marks nothing and compares no sums. If one table has rows of the part and another one has rows of the whole for the same keys, the reading sheet names the two tables at the rule, because they can count the same fish. It also says if a blank key leaves this unknown; it does not compare the other keys of such a row. A part that has its whole in its own table is marked there and not named again.

- Rules are not chained. If A is in B and B is in C, also write that A is in C. If not, a year without B shows A and C with no mark.
- The rules must form no circle of records, also if they name different populations. To put a piece of a record in another piece of it, give one of them a record of its own with `where`.
- If the parts of one record, under all rules that meet the same rows of this whole, add up to more than the whole (by more than 0.5%), one of the numbers is wrong, or two of these parts count the same fish (an area and a piece of it, or a split by gear and a split by area). In the second case, give one of them a record of its own with `where`, and a rule for each of its wholes. The whole and these parts are left out as "parts larger than their whole", also with `overlap = "mark"`. If only some of the rows of a whole go out in this way, another part of this whole stays beside the other rows, and both sides are marked. A rule with `partly = true` does not test this, and the reading sheet says so.
- For two splits of one whole (by gear and by area), also write a rule with `partly = true` that puts one split in the other. If not, a year without the whole shows both splits with no mark, and with `overlap = "mark"` no split names the other.
- The program does not compare the year bases of a rule. If one record has the brood year and the other the return year, leave `year` out of `on` and write `partly = true`: without it, the program compares the sums of all years, and leaves out all years of the part.
- A whole is one record, and the program adds its rows for the same keys. A row without a number adds nothing, and neither does a row that a hold, the record or the question takes out. A whole with such a gap can go out, with good parts, as smaller than its parts, and a part can go out as inside a whole that is only a piece. If a source divides the total over several records, use `partly = true`, which keeps both sides and marks them. If not, the part is compared with only a piece of its whole, and good rows are left out.
- A blank key (population or region) never matches, also not another blank key. The rule takes no such row out, and `also_counted_in` says `not known` for it if the same table has a row of the other record that the rule is about. A rule that names a population says nothing about a row with a blank population. A species that the source does not state is a blank key too, except in two cases. The two numbers stand in one row of one table, and neither record states a species for it. Or no row that counts (not left out, with a number and a year) of the two records states a species: then the rows meet by the other keys. If no row of a part meets a row of its whole, the rule stops the program. A row of a species that is not in the closed list does not count there, because no question can use it.
- A row names another record in `also_counted_in` only if the same table has a row of that record for the same keys.

### Question

Each need has one unit. A question can also say `overlap = "mark"` (keep the parts beside their total and mark them) and can join two of its tables by authority, population, species and year, inside one source. `same_source = false` also pairs rows of two sources, if their record files give the same `authority` (who defines the population names). Two rows whose species the source does not state are a pair, also if they come from two sources: they meet by authority, population and year alone. In a table of several species they can be two species. `units` gives such a pair the species `not_stated`, and the reading sheet counts these pairs. A row without a population has no partner.

The join pairs one row with one row, and it does not add numbers. These cases stop it with a fault (exit 1), not with a refusal: one number of a source answers both needs, so it would be its own partner; a left row has two right rows in one source, or a right row has two left rows (for example recruits in two age classes); the two rows of a pair name different parts or regions; the two rows of a pair have different year bases, other than `spawning` with `brood`; the source does not state the year basis of one of them; no row has a partner. A spawner count by `return` or `survey` year thus does not join with recruits by brood year. Do not write `spawning` to make the join work if the publisher does not say it.

`[expect]` names at least one record that must answer the question (`use`) and the nearest one that must not (`refuse`), with all the parts of the meaning that stop it. `use` is a list of record ids as text, and it takes no `need`. An item of `refuse` is a table with `record` and `facets`. If two needs have the property of the record of such an item, add `need = "NAME"` to the item, or the first one is tested. `check WORKSPACE QUESTION` prints these parts. If no record comes near, write `no_near_miss` and why. If you expect that no source can answer, write `use = []`, and `none` and why. A build that breaks an expectation stops. This is the competency test for the records of the question.

### Reviews

```csv
kind,id,sha256,test,test_output_sha256,author_family,reviewer,reviewer_family,verdict,date
record,river-office/recruits,DIGEST,recruits-per-spawner,SHA-256 OF THE OUTPUT OF check BEFORE THIS ROW,claude,gpt-x,gpt,accept,2030-01-02
```

`kind` is `record`, `within` (an overlap rule), `join` or `package` (the reading by a person, with `person` as `reviewer_family`), and `verdict` is `accept` or `reject`. A row is bound to a digest, so a change to a record sends it back to "changed after review". `check WORKSPACE QUESTION` prints the digest of each record, rule and join. A review of a join also covers the two needs that it joins. A review of an overlap rule covers the rule only: each record has its own review. The order of the parts and of the keys of a rule changes no digest. The state is shown and stops nothing: a rejected record is still used, and the package says "rejected".

The reading of a package is bound to `data_review_sha256` in its `build.json`, which covers the data, the question and the records that gave rows. After the row is added, build the package again, and its first line names the reader and the date.

## What a package contains

`data/` has one table for each need of the question, and the joined table `units` if there is a join. Each row has the number as printed, the number in the unit of the question, and the source table, column and record. `printed_value` is exact. `value` is a binary double: the nearest one to the printed number times the unit factor, which the file gives in its shortest form. It agrees with the exact product in 15 digits, and a later digit can differ. The header of a source file counts as record 1. Other columns say what the source does not state, which other record also counts these fish, and which other record prints the same numbers. `units` has the two numbers with their row ids, sources, parts, flags and what is not stated. The marks for overlap and for equal numbers are only in the tables of the two needs. If a rule puts the left number in the right one, or the other way round, no table marks it: see the overlap rules in `README.md`.

`README.md` is the reading sheet. `reproducibility/provenance/` holds the question; the records that are not refused and the other side of each contradiction, with their sources and digests; the records that the question expects to be refused; the decision for each record; what is left out and why (for a refused record, all its open rows), with the holds of each table that the package names, also as a copy or in an overlap rule; the years and copies for each population; the build record; and a small graph of links (`links.nq`) without numbers. `sources.csv` lists the table of each record in `records.json` and of each copy that the package names, and `gives_rows` says if the package has rows of it. The metadata of the package name a licence only if all these sources have the same one and their redistribution is confirmed. In the number of populations, a species that a source does not state counts as one more species.

A number column gets a shared term only if the term says all that the numbers mean. If "female" or "effective" has no shared term, the cell stays blank and the description names the nearest term with a warning. The description names each limit of the numbers in both cases. The same applies if the term states a limit that the numbers do not have: a count with jacks does not get a term that says "adult". A peak count, a mean or a statistic that the source does not state does not get the term for a total count.

### The number test

If two sources print the same numbers for one species under different meanings, both are left out and a person must decide. The program does not say which one is wrong. The test compares the numbers as the sources print them, not the numbers in the unit of the question. So the same printed numbers under two units (kg and g) are a contradiction, and a copy that a source prints in another unit (the same catch in kg and in lb) is not found: the two series then have equal numbers in the column `value`, and neither names the other. The rows that an overlap rule puts inside such a series in the same table stay in the package, and the reading sheet counts them: decide for them also. If the whole has other rows for the same keys, they stay too: the part is not compared with them, and each side names the other. This test is for abundance, catch and recruits. Only years in which both numbers are above 20 count, also in the counts that the package prints. A year in which a series has two rows with the same key (population, species and part) is not compared. The test needs:

- ten or more equal years with another meaning, and nine of ten of the shared years equal (equal is a difference of 0.5% or less);
- five different numbers, and three that are not multiples of 50. A series that cannot pass this is "not testable" in `populations.csv`: nobody has compared it.

Two records can read one column and give its numbers two years (brood and return). The test compares equal years only, so it does not see this. If both rows are in one table, each names the other in `same_numbers_as`. If the test takes the number out under one year, it stays under the other year, and `same_numbers_as` says so: decide for it also. If the question accepts only one of the two years, the package does not name the other record, also if the test finds a contradiction for it.

The test does not compare the scale, the level or how the numbers were made. These are also no contradiction, because two correct sources can agree there:

- spawners, run and returning adults;
- fish with and without jacks;
- all and effective fish, if both sources state the same sex;
- two names for the year, if both sources state the same stage or two stages of the first item, the stage is not recruits and none of the years is the brood year;
- a meaning that is not stated or not in the closed list;
- a source that prints the numbers under both meanings. This is true for the years that it prints two times. If ten or more years stay that it prints under the other meaning only, they are a contradiction. The second cells count only if ten or more years and nine of ten shared years are equal, and if they state the other meaning in all these years.

In these cases the rows stay, and the package names the other source if five or more years, and at least half of the shared years, are equal. A smaller part gives "no copy found", and so do equal years with fewer than five different numbers, or with fewer than three that are not multiples of 50. Rows of two species are never compared. A row whose source does not state the species is compared with no row, also not with another row without a species: its series is "not testable" in `populations.csv`, with any number of different values, and a series beside it that states the species can say "no copy found".

All fish and natural-origin fish, or all catch and the catch of one fishery, stay a contradiction, although both can be right for a stock without hatchery fish or a place with one fishery. If a person finds that both are right, take the shared years of this population out of the record of one source with `leave_out`. The package then names no copy for these rows: `same_numbers_as` and `populations.csv` say "no copy found". So write in `warnings` of the record that stays which source prints the same numbers, and with which meaning. Choose a record that is not the whole of an overlap rule: the parts of a whole that you take out come back into the package, beside the other source and with no mark. If you must take the whole out, write a rule that puts its parts for this population in the record of the other source. Delete an overlap rule that names only the rows that you take out: a rule that meets no row stops the program.

## What the program cannot find

- A valid but wrong meaning, if no second source prints the same numbers, and a wrong species in all cases.
- A copy, if one of the two sources does not state the species, or if the two sources print the numbers in different units. A copy or a contradiction also stays hidden in the years in which a series has two rows with the same key, for example two visits to a stock.
- A printed zero that means "not surveyed", if no other column shows it.
- Something that the source does not mention, for example the age of the fish or a change of method.
- An open table that repeats closed numbers. If the `README.md` of a package names a copy and also names closed rows, check that the copy does not print the closed years or stocks.
- A quote that is exact but leaves out an exception that stands elsewhere.
- Two sources that count the same fish, if no rule says so and the numbers differ. One group that is the sum of two others is such a case.
- A place that does not fit. A question cannot name a region, so keep sources about other regions out of its workspace.

The person who reads the package is the control for these.
