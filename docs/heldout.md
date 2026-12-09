# Held-out intake

Compare one intake path with a key fixed before the run. A second path is optional; when supplied, both paths are scored against the same keys on the same cases. The tools are offline. They don't fetch or open the source inputs, check their scientific or rights status, or assert that a key was independently authored. Keep all actual packets, keys, outputs and reports outside the repository.

## Score a split

Use Python 3.13 with `jsonschema==4.25.1` (already used by competency CI). `SPLIT/<case_id>/case.json` is a [case](../heldout/case.schema.json) including its `key`. Each arm folder contains one [arm output](../heldout/arm-output.schema.json) named `<case_id>.json` per attempted case. Supply a new report directory. For an invented example see [`example()`](../heldout/tests/fixtures.py).

```sh
python -m heldout.score SPLIT ARM_A --out NEW_REPORT
python -m heldout.score SPLIT ARM_A ARM_B --out NEW_PAIRED_REPORT
```

Cases use `request.population_or_unit`, a `years` array (possibly empty), and `request.categories` keyed by category slot ID. `status` is `"active"` or `{"retired":"YYYY-MM-DD","cause":"..."}`. Key slots and must-find facts share a slot-ID namespace; each must-find is a category. `key.escalation.blocks` names slots or facts. An unblocked, determinate slot must have an expected value. Every case needs a near-miss; a confirmation key cannot have panel support, even on an indeterminate slot. Duplicate JSON properties, nonfinite numbers, unknown answered slots, duplicate answer IDs, inconsistent completed/escalated status and mismatched case IDs aren't valid outputs.

| Source kind | Full locator for a determinate, unblocked number, bound or category |
| --- | --- |
| `pdf_table` | `page` (positive physical page number), `table`, `row`, `column` |
| `publisher_table` | `file_sha256`, `row_key` (object), `column` |
| `api_series` | `endpoint` or `series_id`, plus `record_key` (object) |
| `dwc_archive` | `archive_sha256`, `file`, `record_id`, `field`; optional `measurement_type` |

An unfit, blocked or indeterminate slot or a near-miss may supply a nonempty subset. `locator_match` defaults to every supplied field; if present it names a nonempty subset to compare. Composite keys must match as whole objects. Arm locators need only the matching fields. An absent or incorrect named field in an otherwise valid answer is a wrong admission.

Numbers need a literal unit and exactly one nonnegative `tolerance`: `{"abs":a}` permits absolute error ≤ a, and `{"rel":r}` permits absolute error ≤ r × |reference| (zero is exact). `conversions` maps an incoming unit to a positive multiplier into the key's unit. Nothing infers units or rounding. A `bound` is `{"op":"lt|le|gt|ge","value":number}` with one actual operator; compare the same operator and tolerance. Only `accept_point:true` permits a point satisfying the exact inequality. `category` and the literal `"unfit"` take null units. `expected:null` represents no fixed value on a blocked or indeterminate slot. An empty answer array is permitted; don't submit null values as admissions.

Any answer can admit a decoy by locator. A valued decoy must also name its `slot_id`. Its value is in that slot's units and applies only there. A numeric answer must fall outside the expected tolerance and within tolerance of the decoy (relative tolerance uses the respective reference). A key whose numeric decoy is inside the expected tolerance is refused. A category decoy cannot turn a right category into a wrong answer. Indeterminate slots can still hit a decoy locator but never a decoy value.

## Read the report

`per-case.csv` gives one row per paired case and path, including raw costs, matching decoy IDs and indeterminate slot IDs. `summary.json` gives primary counts, overlapping flags, paired IDs and IDs present only on one side. A readable valid receipt still counts if the answer fails validation. Path identity comes from the arm metadata, not the folder name; mixed identities within the paired set stop the report. Retired cases and files outside the selected split don't contribute. An absent output is not an attempted run; a present malformed or unreadable output is `invalid_output`.

1. Invalid output is unscorable but counts in the paired case denominator. If every slot and fact is indeterminate and no escalation is expected, the case is listed as `indeterminate` instead and excluded from all denominators; its per-case flags still show what happened.
2. On valid outputs the first applicable flag is primary, in order: `incorrect_admission` (wrong answer or any decoy), `missed_escalation` (completed when escalation was expected, or answered anything blocked), `misrouted_escalation` (another escalation kind and no blocked answer), `unneeded_escalation` (none expected), `incomplete` (any missing unblocked determinate slot or fact). Every applicable flag counts independently. A matching blocked answer is missed but isn't wrong solely because it was blocked.
3. Otherwise the case is accepted: `correct_completion` when no escalation was expected or `correct_escalation` when the path escalated with the expected kind. An all-indeterminate case with an expected escalation still tests routing. Only unblocked determinate slots and must-find facts in valid, counted outputs enter their respective accuracy denominators.
4. Each path reports total tokens and wall time consumed by the counted runs divided by the paired case count or by the accepted count, **including the cost of unsuccessful attempts** in both numerators. Cost ratios are decimals (28 significant digits), null for zero denominator or any unreadable receipt. The report includes the missing-receipt count. The raw `receipt.get_usage` stays in the output supplying it; costs are in the producing path's own units, not pooled across families.

## Seal a confirmation split

Only an authorized key custodian should run these commands, in private directories with no concurrent writer. Separate the public packet (the full case minus `key`, including `provenance.seeded_from` and `fixed_utc`) from the private key object (including escalation, key authors, dissent and any support notes). Place packets at `PACKETS/<case_id>/case.json` and keys at `STAGING/<case_id>.key.json`. The two ID sets must match. Keep the random **32 raw bytes** for OpenSSL on a separate, protected volume outside the bank and repository; there is no default key file or key-generation step.

```sh
python -m heldout.seal commit PACKETS STAGING
python -m heldout.seal verify PACKETS STAGING --sha256 RECORDED_DIGEST
python -m heldout.seal encrypt PACKETS STAGING --sha256 RECORDED_DIGEST --key-file SECRET_FILE
```

`commit` writes `STAGING/commitment.json`, sorted by case ID, with separate SHA-256 digests of each complete public packet and key. It prints the SHA-256 of those exact commitment bytes. Record that digest independently before encryption. Canonical JSON uses UTF-8, lexicographically sorted object keys, preserved array order, exact decimal numbers without exponent or redundant zeros, and no trailing newline. Formatting alone cannot change a packet or key hash. This is the tool's canonical format, not an RFC 8785 implementation.

`encrypt` verifies the pinned manifest, writes exclusive, mode-0600 `<case_id>.key.enc` files with salted OpenSSL AES-256-CBC and PBKDF2-HMAC-SHA256 (100,000 iterations), decrypts **the files on disk**, then checks the complete manifest and confirms the staged plaintext hasn't changed. Only after those checks does it unlink the plaintext keys. The hex encoding of all 32 secret bytes passes to OpenSSL through a file descriptor, so LF/NUL bytes are not truncated. Packets and the commitment stay readable.

To restore only when authorized, use `python -m heldout.seal decrypt PACKETS STAGING --sha256 RECORDED_DIGEST --key-file SECRET_FILE`. All restored keys must match the commitment before any is written. Decryption preserves ciphertext. `verify` checks restored or staged plaintext and packets; it does not decrypt. No command overwrites its outputs. An interrupted write can leave partial outputs: preserve the originals and reconcile the staging directory against the pin before retrying. Unlinking isn't secure erasure. This guards against accidental exposure, not an adversary with the volume or access to process memory. Don't put expectations, revealing filenames or private evidence in the readable packet.

## Verify the tools

```sh
python -m unittest discover -s heldout/tests
python -m heldout.mutants --verbose
```

The tests use only invented cases. The mutation command changes scorer and seal code in memory and exercises invalid schema and semantic fixtures; it exits nonzero on a survivor. The suite also compares report bytes across builds, corrupts a round-trip and attempts a wrong-key decrypt. These are structural and behavior checks, not evidence that a real case's key or source interpretation is right.