# Agent instructions

## Standing source-work authorization — 2026-10-26

Brett authorizes branch publication, draft pull requests and relevant updates,
CI, relevant fixes, and normal-rule merges for the existing `smn-data-graph`
and `smn-data-gpt-app` streams without repeated routine approval questions.
The exception to the unlinked Project-board requirement is permanent for
these streams. Preserve required checks, independent review, source history
and unrelated work. Do not bypass checks or use administrative overrides.

Deployment, provider/access/security/credential/origin/binding/migration changes,
research upload/deposit/DOI/publication, person contact, unrelated repositories
and major new scope retain their separate approval boundaries. Never add an
agent or model attribution trailer to a commit.

## Source and verification boundaries

Features and their commands: `docs/entrypoints.md`. Reviewers apply `CODING_STANDARDS.md`.
Open a draft pull request when you first push a branch, so CI runs before review.

Keep one documented active entrypoint for each feature. Use the standalone
`python/` project for the portable connected-discovery library; the root corpus
project remains separate. Do not copy local dependency URLs, private graphs,
source data, build outputs or coordination receipts into a source change.
Technical tests do not establish scientific, semantic, rights or publication
approval. Preserve pending critical assertions and their evidence.

## Salmon knowledge goes to the commons

Durable findings about salmon (what a term means, a notation or edition trap, why a ruling went the way it did) go to [`salmon-knowledge-commons`](https://github.com/salmon-data-mobilization/salmon-knowledge-commons), not to a PR body, a commit message or a chat. Search it before ruling on a term (`qmd query "<term>" -c salmon-commons`). Follow its `AGENTS.md`: every claim cites a source, agents never write `verified`, and no agent mints an ontology term.

With each source integration, apply the [ontology review and upstream feedback protocol](docs/ontology-integration.md) before admitting semantic mappings. Raw source-native intake may proceed without a mapping when the unresolved meaning remains explicit and downstream use does not assume it.

## Standing authorization — 2026-12-04

Brett authorizes agents to post issues and pull requests to `dfo-pacific-science/dfo-salmon-ontology`, following its `CONTRIBUTING.md`; DFO maintainers merge. Agents may create and merge pull requests in `salmon-data-mobilization/smn-sci-plgn`; as everywhere, they merge only on passing checks. Agents may add candidate terms to `salmon-domain-ontology` on branches, never on `main`. A pull request to its `main` needs review by the Research Data Alliance (RDA) salmon interest group and Brett's approval of the new shared term, and agents do not merge it ([ADR-0003](docs/adr/0003-graph-shape-and-internal-approval.md)). None of these authorizes mentioning a person, requesting a person's review, or publishing data.
