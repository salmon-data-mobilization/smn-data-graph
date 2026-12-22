# Record a computed result as a graph statement

`python -m cohort.computed_result RECORD.json RESULT_FILE NEW_STATEMENT.nq` writes one statement about one computed result as sorted N-Quads. It is the computed-result statement of [ADR-0003](adr/0003-graph-shape-and-internal-approval.md) decision 8. Keep the record and the output local: the statement text can describe held data, and the holds of the bundle that it pins still apply.

## Record

`RECORD.json` is one JSON object with exactly these fields:

| Field | Content |
|---|---|
| `question` | The identifier of the question, in lower case with hyphens |
| `statement` | The statement text, as approved |
| `claim_status` | `exploratory`. The command writes no other status |
| `approved_by`, `approved_on` | The person who approved the statement text, and the date as `YYYY-MM-DD` |
| `result_sha256` | SHA-256 of the result file |
| `bundle_contract_sha256` | SHA-256 of `metadata/model_contract.json` in the [model-input bundle](release.md#model-input-bundle) |
| `release_manifest_sha256` | SHA-256 of `manifest.json` in the release |
| `code_commits` | The 40-character commits `bundle_exporter`, `model_runner` and `members` |

The command refuses a record that lacks a field, has an unknown field, has a malformed pin or names another claim status. It refuses a `RESULT_FILE` that is not a regular file or does not have the recorded SHA-256. It writes the complete output file or nothing, on a local filesystem, and it never replaces an existing file. It does not open the bundle, the release or the code. To check those, run `python -m cohort.bundle check BUNDLE --release RELEASE`.

## Statement

One named graph for each question holds the statements about it. The key of the statement node is the whole record. A changed text or pin therefore gives a new statement and keeps the earlier one. Codes are instance data under `code/`, not shared vocabulary terms.

| Record | RDF |
|---|---|
| Kind and `claim_status` | `dct:type` codes `statement-kind/computed-result` and `claim-status/exploratory` on the statement |
| `question`, `statement` | `dct:subject` the question node; `dct:description` the text |
| `result_sha256` | `prov:wasDerivedFrom` the file `urn:sha256:…`. This is the evidence |
| The other file pins and `code_commits` | `prov:wasGeneratedBy` one activity, which `prov:used` each `urn:sha256:…` file and each commit node. A commit node has its commit as `dct:identifier` |
| The role of each of those pins | A `prov:qualifiedUsage` node of that activity, with `prov:entity` the file or commit node and `prov:hadRole` the code `pin-role/<name>`, where the name is that of the record. The role belongs to that use, so a commit can have another role in another statement |
| `approved_by`, `approved_on` | An activity with the `dct:type` code `approval/statement-text`. It `prov:used` the statement, and has `prov:wasAssociatedWith` the person and `dct:date`. The key of the person node is the exact `approved_by` text, so two spellings of a name are two nodes, each with its `foaf:name` |

## Limits

- The statement holds text only. A number is in the graph only when the approved text quotes it. The values stay in the pinned result file, and the SHA-256 of that file is the only selector.
- The approval is the claim of the record about the statement text. The command cannot confirm who approved it. It is not a review decision in the assertion ledger, and it is not a scientific, rights or publication approval. The command marks nothing as verified.
- A report from a paper and a reproducing check are other kinds of statement. They have no entrypoint yet.

Run `python -m pytest -q tests/test_computed_result.py` for the checks on an invented record.
