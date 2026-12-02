# Coding standards (applied in review)

Reviewers apply these judgement rules to every diff. Rules a script can check belong in CI instead. For example, `tests/test_spec_lint.py` checks that Spec rights fields agree with each other and that hashes are well formed. It cannot tell whether a licence covers the data, which is the review rule under Rights below.

## Data boundary

- **Tests over local data check structure, determinism and internal arithmetic.** Assert that a rebuild is byte-identical, that each value traces to its source record, and that differences equal their operands. Never assert a source value, a count or a check outcome from local data. Invented fixtures may carry any values.
- **Docs describe what a product contains, not what it found.** Name the checks and where to read their results. A figure such as a difference range or a match rate stays in the local output.
- **A public entrypoint runs without private coordination artifacts.** Loop fixtures, receipts and round outputs are optional inputs: pinned when present, and recorded as skipped when absent.

## Identity and meaning

- **A join key asserts identity.** When a source prints a different unit than the target (a district instead of a river, a stock group instead of a population), keep the printed unit as its own key. A note on a row does not undo an identity its key asserts.
- **Copy printed values; never correct them.** Keep the printed token, its unit as printed, and the locator. Flag a subtotal that does not add up or a revision between editions, and keep both values.

## Rights

- **Redistribution follows the contributor, not the host.** A host's licence covers what the host owns. When another party contributed the data and gave no statement of its own, record redistribution as unconfirmed.
