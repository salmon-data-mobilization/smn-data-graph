# Cohort evidence

**Stated estimate**: A source value for a specified population, quantity, stage and time, with its vintage, support and uncertainty as reported. A missing cell is a gap in the series, not an estimate of zero.

**Estimate/use evidence status**: What the recorded checks support for one stated estimate in one intended use. It is neither review of a graph assertion nor permission to use the data.

**Hold**: A restriction on use or redistribution that follows the source or other evidence into derived products. A hold can apply to a well-supported estimate.

**D1**: The table of observations: stated estimates for a population, brood year, life stage and age, one source cell for each row.

**D2**: The table of exposures: environmental conditions summarized over the time window of a life stage, joined to D1 by population, brood year and age.

**Release candidate (RC1 to RC6)**: A numbered local release that holds D1 and D2 with their evidence, holds, rights and assumptions. From RC3 on, each is built from the one before it. None is a public release. RC6 is the newest (2026-12-17).

**Question package**: A Salmon Data Package that a program builds for one question. It holds the rows that answer the question, a trace from each number to its source cell, the reason for each source that was refused, and a list of what is left out.

**Meaning record**: One statement of what one source column means, for all its rows or for the rows of one condition, with exact quotes from the publisher. "Not stated" is a permitted answer.

**Closed row**: A source row, or some of its cells, that a study keeps closed. A question package never uses it and shows only how many there are. A hold in a release is different: it is a restriction that travels with a visible row.

**Model-input bundle**: The columns that one model needs, exported from a release as a Salmon Data Package with a model contract: roles, split, uncertainty or the assumption used in its place, holds and hashes.

**Computed result**: A number that a program computed from a bundle, recorded as a graph statement with the hashes of its data and code. It is not a reported value from a source.
