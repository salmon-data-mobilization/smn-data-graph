# Agent instructions

This repository answers one salmon question at a time with a traced local data package, built from published datasets ([ADR-0004](docs/adr/0004-question-packages-first.md)). It also keeps frozen local releases, exports model-input bundles from them, and records computed results. [README.md](README.md) gives the overview.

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

## Record research and findings

Record research and findings about this project as plain-text cards in its Open Knowledge Format bundle, in the same session. Never leave them only in a chat or a scratch folder. The bundle is in the private records repository, at `data/intake/knowledge/` of the main checkout (`~/code/smn-data-graph`); other checkouts do not have it. Read its `index.md` before you start. Salmon knowledge still goes to the commons, as below.

## Salmon knowledge goes to the commons

Durable findings about salmon (what a term means, a notation or edition trap, why a ruling went the way it did) go to [`salmon-knowledge-commons`](https://github.com/salmon-data-mobilization/salmon-knowledge-commons), not to a PR body, a commit message or a chat. Search it before ruling on a term (`qmd query "<term>" -c salmon-commons`). Follow its `AGENTS.md`: every claim cites a source, agents never write `verified`, and no agent mints ontology terms in the Commons or on an ontology's `main` branch; candidate branches follow the standing authorization below.

With each source integration, admit a semantic mapping only when the [ontology review and upstream feedback protocol](docs/ontology-integration.md) returns `reuse` or `profile mapping` and its review and internal-use approval gates pass; other outcomes stay source-native. Raw source-native intake may proceed without a mapping when the unresolved meaning remains explicit and downstream use does not assume it.

## Standing authorization — 2026-12-04, amended 2026-12-05

In `dfo-pacific-science/dfo-salmon-ontology`, its `AGENTS.md` decides about pull requests, not this file. It has no rule for issues, so agents ask Brett before they post one there. Its `CONTRIBUTING.md` applies to both. Brett authorizes agents (2026-12-05) to push commits to and edit the text of the issues and pull requests they posted there; only DFO maintainers merge. Brett authorizes agents to create and merge pull requests in `salmon-data-mobilization/smn-sci-plgn` without asking first, and (2026-12-05) to create its release tags; follow that repository's `AGENTS.md`, including its release rule. Agents may add candidate terms to `salmon-domain-ontology` only on branches, never on `main`; [ADR-0003](docs/adr/0003-graph-shape-and-internal-approval.md) sets the second-agency pull request, the recorded human review by the Research Data Alliance (RDA) Salmon Monitoring and Research Interest Group and Brett's approval, and agents never merge those pull requests. None of these permissions authorizes contacting or mentioning anyone, requesting review from a person or team, or publishing data.
