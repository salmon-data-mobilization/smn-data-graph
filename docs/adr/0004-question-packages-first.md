# ADR-0004: Question packages first

- **Status:** accepted 2026-12-25. It records Brett Johnson's instruction of that date to carry out the design recommendations below. Implementation details are the drafter's, not further rulings: file formats, commands, thresholds and tests.
- **Builds on:** [ADR-0002](0002-cohort-evidence-and-graph-home.md) and [ADR-0003](0003-graph-shape-and-internal-approval.md). It keeps their rules on numbers, holds and approval. It changes how new work starts and what is built.

## Context

The cohort releases were built in a chain: from RC3 on, each release starts from the one before it, and a view repeats their numbers in RDF. This serves the two studies that use RC5 and RC6. It does not serve a new question about other fish, because a new dataset must enter the whole chain first.

The source intake holds 36 datasets as separate packages. They are not joined. A trial index described the columns of 32 of them in advance, in 184 records. A rule set before the trial said to stop if fewer than a third of the records served two or more questions. Only 16 did. The trial also showed what does work: a program that starts from one question, uses only the columns that can answer it, and gives a traced package or a refusal.

## Decisions

1. **Start from a question.** A dataset or a column is described only when a question needs it. Nobody maps all datasets in advance, and no general index of all datasets is kept.
2. **The product is a question package.** One question gives one Salmon Data Package, with a trace from each number to its source cell, or a refusal with the reasons. The build is deterministic and uses no AI model.
3. **Numbers stay in tables.** New work does not copy a measured number into RDF. The RDF of a question package holds sources, meanings and links only.
4. **No release on top of a release.** RC5 and RC6 stay frozen for the studies that use them. The commands that extend an earlier release (`rc3`, `rc4`, `rc6`, `derive-mappings`) and the RDF view stay so that those releases can be repeated and tested. New work does not use them.
5. **One record for each meaning.** A person or an agent writes what a column, with a row filter, means, once and with exact quotes. "Not stated" is a permitted answer. The program fills the column dictionary from the record.
6. **No nearby term alone.** A shared term is written only when it says the same as the numbers. If a limit has no shared term, or the term states a limit that the numbers do not have, the term stays blank and the description names the nearest term with a warning. The program checks that a term exists in the vocabulary and is of the right kind; for species and units, only the form of the address.
7. **A package says what it lacks.** It lists the rows of its records that it leaves out, with the years and the reason, and the number of closed rows, and the commit of each vocabulary that it used.
8. **A rule that matches nothing stops the build.** This applies to holds, overlap rules and row filters. A hold that was deleted or changed also stops the build until the operator confirms the new file.
9. **Links wait for a question.** A link between two groups of fish is added only when a question needs it. The year is one of its keys, and a rule can leave it out if the two records name the year on different bases. A list of groups names its edition.
10. **A person who knows the fish reads a package before a study uses it.** Checks by programs and by AI models do not replace this reading. A package has a reading sheet for that person.

## Consequences

- ADR-0003, decision 6 still governs internal approval: a mapping stays proposed until its exact version has a passing test and an accepting review by a model of another family. A question package may show proposed mappings, labelled as such; it does not make them approved and it is not a release.
- The committed NuSEDS graph keeps its numbers as the legacy example. No new graph gets numbers.
- The competency questions and the door still use the RDF view of a release. A question states its own test: a record that must answer it and the nearest one that must not. For private records this test runs in each build, and the package keeps its result. CI runs the same program on invented data.
- A verdict in a question package says that the meaning of a column fits a question. It is not an evidence status under ADR-0002, decision 3, so a package states no fitness for a use.
- A question package is local. The program has no publish step; ADR-0003 still governs a public release.
- ADR-0002's tables D1 and D2 stay the input of the two studies and of the model-input bundle.
- Reconsider this decision if several questions ask for the same records again and again. Shared records are then worth the work, and the count of questions for each record shows it.
