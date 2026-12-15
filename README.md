# smn-data-graph

Graph engine and project documentation hub for the Salmon Research Workbench.
The ocean-focused prototype connects research questions, source evidence,
reviewable data packages and project-specific graph work. Discovery metadata
alone does not establish marine survival, exposure or a continuous cohort.

## Start here

- [Shared workbench roadmap](docs/WORKBENCH-ROADMAP.md): the single implementation
  and release task table, owners, dependencies, evidence and holds.
- [Connected repositories](docs/CONNECTED-REPOSITORIES.md): engine, frontend,
  plugin and shared dependencies; exact local/committed/deployed boundaries.
- [Active entrypoints](docs/entrypoints.md): what runs, which files own it and
  bounded verification commands.
- [Module interfaces](salmongraph/INTERFACES.md): implemented, partial and stubbed
  Python APIs.

The frontend remains in `Br-Johnson/smn-data-gpt-app`; the Salmon Science plugin
remains in `Br-Johnson/smn-sci-plgn`. This project hub consolidates documentation
and coordination; it does not move their code or claim complete integration.

## Current scope

Local graph code includes dataset builds, review decisions/views and explicit
current/legacy admission. Reviewed local features now include structural catalog,
private release assembly and integrity checks, SELECT/ASK, MCP inspection with local stdio startup, CLI,
stated metadata export and private offline KNB review plans. HTTP transport,
public/release-wide publication and app/plugin graph integration remain incomplete. Scientific
interpretation, rights review and publication approval are separate decisions.
See the roadmap for current evidence rather than treating every documented API
as implemented.

`pyproject.toml` still uses the historical package name `salmon-demo-corpus`,
and configuration retains the historical default namespace. Neither was renamed
by this documentation cleanup. Earlier agent-runner setup remains in Git history;
`run_agent.py` and `smoke_test.py` are retained code, not the workbench's verified
entrypoint or an instruction to start paid agent runs. Existing source builds,
private raw data and frozen graph identifiers remain unchanged.

Shared domain terms: [GLOSSARY.md](GLOSSARY.md). Architecture decision history: [ADR-0001](docs/adr/0001-corpus-architecture.md).
