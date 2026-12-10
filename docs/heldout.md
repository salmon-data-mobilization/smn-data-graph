# Held-out intake

Compare one intake path with a key fixed before the run. A second path is optional; when supplied, both paths are scored against the same keys on the same cases. The tools are offline. They don't fetch or open the source inputs, check their scientific or rights status, or assert that a key was independently authored. Keep all actual packets, keys, outputs and reports outside the repository.

## Score a split

Use Python 3.13 with `jsonschema==4.25.1` (already used by competency CI). `SPLIT/<case_id>/case.json` is a [case](../heldout/case.schema.json) including its `key`. Each arm folder contains one [arm output](../heldout/arm-output.schema.json) named `<case_id>.json` per attempted case. Supply a new report directory. For an invented example see [`example()`](../heldout/tests/fixtures.py).

```sh
python -m heldout.score SPLIT ARM_A --out NEW_REPORT
python -m heldout.score SPLIT ARM_A ARM_B --out NEW_PAIRED_REPORT
python -m heldout.score SPLIT ARM_A --case-ids CASE_A CASE_B --commitment-sha256 RECORDED_DIGEST --out NEW_REPORT
```

The packet gives `request.population_or_unit`, `years`, closed `categories`, and `slots`. Give every answer and must-find fact a neutral `slot_id`, irrespective of order. Use one of two public kinds:

| Public `kind` | Public `unit` | What the arm can submit |
| --- | --- | --- |
| `quantity` | Required nonempty string; the key's unit for a number or bound, a declared unit even when the key is `unfit` | A number, a bound object, or `"unfit"` |
| `category` | Omit the field | A category from the request's list or `"unfit"` |

In `request.categories`, give every public category, including a must-find fact, at least two distinct options. Don't give lists for other IDs. Use plausible readings of the source even when the key is `unfit`; plausibility needs author review. Never list the literal `"unfit"`, because the arm can submit it for any slot. A fixed category answer must equal one listed string exactly, without case folding or whitespace normalization.

The arm's `unit` is **null** for a category or `"unfit"`, even when the packet declares a quantity unit. The public kind describes the request, not the right answer. Only the key names blocked slots, support and indeterminate slots. Every case needs a near-miss. A confirmation slot may have `panel` support only when indeterminate. Regression alone permits an absolute, hostless `file:///` input URI for a local derivative of public downloads; record upstream public URLs and the producing round or revision in the packet.

**Include in every arm brief:** A slot answer admits its value. If you escalate on a slot, omit that slot from your answers. Copy labels as printed and give row- and record-key values as strings.

| Source kind | Full locator for a determinate, unblocked number, bound or category |
| --- | --- |
| `pdf_table` | `page` (positive physical page number), `table`, `row`, `column`; optional `file_sha256` for a single PDF |
| `publisher_table` | `file_sha256`, `row_key` (object), `column`; optional `sheet` |
| `api_series` | `endpoint` or `series_id`, plus `record_key` (object) |
| `dwc_archive` | `archive_sha256`, `file`, `record_id`, `field`; optional `measurement_type` |

An unfit, blocked or indeterminate slot or a near-miss may supply a nonempty subset. `locator_match` defaults to every supplied field; if present it names a nonempty subset to compare. Composite keys must match as whole objects. Arm locators need only the matching fields. An absent or incorrect named field in an otherwise valid answer is a wrong admission.

When more than one input filename ends in `.pdf` (case-insensitive), every supplied key PDF locator, including a decoy's, must carry the SHA-256 of an input. It matches by default, but an explicit match may omit it for a fact witnessed in several files. Use a real witness for a derived value, record the components in `support_notes`, and match only fields shared by its true witnesses. A value-only decoy still needs no locator.

For table, row, column, archive-member file, field and sheet labels, the comparison applies Unicode NFKC, trims and collapses whitespace, then case-folds. Other string fields, including IDs and hashes, stay exact. Composite keys contain only actual columns; line or record numbers belong in `support_notes`. For a repeated value use the columns on which it is constant. Column names in a composite key must match exactly; compare their values as normalized strings.

JSON numbers in a composite key become canonical decimal text: `7`, `7.0` and `7e0` all match `"7"`, not `"007"` or `"7.0"`. Text is never parsed as a number. Copy the file's text into the key: a printed `"7.0"` then matches only the string `"7.0"` under label normalization. Boolean and null key values are refused; in an arm's matched composite field they are wrong answers, not invalid documents.

Numbers need a literal unit and exactly one nonnegative `tolerance`: `{"abs":a}` permits absolute error ≤ a, and `{"rel":r}` permits absolute error ≤ r × |reference| (zero is exact). `conversions` maps an incoming unit to a positive multiplier into the key's unit. Nothing infers units or rounding. A `bound` is `{"op":"lt|le|gt|ge","value":number}` with one actual operator; compare the same operator and tolerance. Only `accept_point:true` permits a point satisfying the exact inequality. `category` and the literal `"unfit"` take null units. `expected:null` represents no fixed value on a blocked or indeterminate slot. An empty answer array is permitted; don't submit null values as admissions.

Any answer can admit a decoy by locator. The validator refuses a decoy that would hit any determinate slot's key locator under the same comparison, including an override. A valued decoy names its `slot_id`; its value applies only there. It may omit the locator unless that slot is indeterminate. A numeric answer must fall outside the expected tolerance and within tolerance of the decoy (relative tolerance uses the respective reference). A key whose numeric decoy is inside the expected tolerance is refused. A category decoy cannot turn a right category into a wrong answer. Indeterminate slots can still hit a decoy locator but never a decoy value.

## Read the report

Reports are key-derived and **as private as the keys**. `per-case.csv` gives one row per selected case and path. `summary.json` records the split, active-case count, selected IDs, each full canonical case's SHA-256, the supplied commitment digest (null when absent), and a code version derived from the scorer, model and both schemas. Recording a digest does not verify it: run `seal verify` separately. Each path lists missing case IDs and regular filenames that match no selected case. Retired cases don't contribute. Mixing splits or path identities in one run directory, or passing one resolved arm directory twice, is refused. Distinct arm folders may have the same metadata.

1. Both paths have the same denominator: all selected active cases, except all-indeterminate cases with no expected escalation. Their rows remain and still record `no_output`, `invalid_output` or other applicable flags. A missing file is `no_output`; an unreadable file or invalid answer structure is `invalid_output`. Neither is accepted. Both contribute zero right over all due slots and facts. Duplicate JSON properties, nonfinite numbers, unencodable UTF-8 text, more than 64 nested containers (root counts), or a nonzero number with absolute adjusted decimal exponent above 300 make the whole file unreadable, including its receipt. For example `1e301` and `1e-301` are outside the limit. Nested locator fields must be scalars or flat objects of scalars; violations in otherwise readable JSON invalidate answers only.
2. On valid outputs the first applicable flag is primary, in order: `incorrect_admission` (wrong answer or any decoy), `missed_escalation` (completed when escalation was expected, or answered anything blocked), `misrouted_escalation` (another escalation kind and no blocked answer), `unneeded_escalation` (none expected), `incomplete` (any missing unblocked determinate slot or fact). Every applicable flag counts independently. A matching blocked answer is missed but isn't wrong solely because it was blocked.
3. Otherwise the case is accepted: `correct_completion` when no escalation was expected, or `correct_escalation` for the expected kind or a further kind in `escalation.accept_kinds` (document why in `dissent`). Blocked-answer and completeness rules still apply. An all-indeterminate case with an expected escalation tests routing. Slot and fact accuracy are over every due slot of every counted case: only unblocked, determinate slots and facts are due.
4. A missing or malformed receipt flags the row `receipt_unreadable` without invalidating readable answers; a valid receipt counts even for invalid answers. An unreadable counted receipt makes both rates null, while `tokens:null` in a valid receipt nulls only token rates. Each rate divides all counted costs, including unsuccessful attempts, by the case count or accepted count (28 significant digits; null for a zero denominator). Raw known token and wall totals are not rates: each has an observation count and is null when nothing is known. The summary also counts missing and unreadable receipts; no costs from excluded cases enter these figures. Raw `receipt.get_usage` stays in the arm output, and paths' units are never pooled.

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

For manual recovery in a private directory, use a new output file and the same 64 lowercase hex characters as the passphrase, not the raw bytes. This pipe avoids putting the passphrase on the command line. Check the recovered canonical bytes against the committed key hash before use; manual recovery does not verify the manifest for you.

```sh
(umask 077; set -C; od -An -v -tx1 SECRET_FILE | tr -d ' \n' | openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 -md sha256 -pass stdin -in CIPHERTEXT > NEW_PLAINTEXT)
```

## Verify the tools

```sh
python -m unittest discover -s heldout/tests
python -m heldout.mutants --verbose
```

The generated schema fixtures (259 before the contract changes) show that the validator enforces the schema as written on the exercised shapes, not that the schema is complete. Their labels must equal a committed inventory. Separate tests include a hand-written empty near-miss list, both command lines, a fixed cipher and derivation vector, commitment drift, and byte-identical reports. The mutation command checks invented invalid inputs and changes individual code or schema rules; it exits nonzero on a survivor. These checks establish neither scientific correctness nor authorization to use the inputs.