# Connected repositories and tools

Observed 25 October 2026, 04:04–04:18 UTC. `smn-data-graph` owns the project documentation hub and graph engine. The [workbench roadmap](WORKBENCH-ROADMAP.md) is the single task and release table; this map records ownership, actual connections and boundaries. [Entrypoints](entrypoints.md), the [glossary](../GLOSSARY.md) and [architecture ADR](adr/0001-corpus-architecture.md) retain their separate roles.

The read-only inventory verified **11 canonical GitHub repositories and one GitLab project**, with **34 open PRs and one MR**. All 11 GitHub repositories report `fork: false` and default branch `main`. That does not establish that local main is current. Configured `Br-Johnson/salmon-demo-corpus` redirects to the same repository ID as `salmon-data-mobilization/smn-data-graph`; its older local clone and cache remain preserved. The plugin is exactly `smn-sci-plgn`, not `smn-sci-plugin`. No repository move, rename, consolidation or source migration is authorized by this map.

## Owning components and observed remote defaults

| Component | Responsibility and actual connection | Remote main at observation |
| --- | --- | --- |
| [smn-data-graph](https://github.com/salmon-data-mobilization/smn-data-graph) | Graph construction/admission, provenance, decisions/views, local inspection/private assembly; canonical workbench documentation | `0c8927b7f5cc67a79bb6c735ba7ac7211527a96f` |
| [smn-data-gpt-app](https://github.com/Br-Johnson/smn-data-gpt-app) | Next.js research frontend, private project revisions, authorization/collaboration, reviewed public projection, thin SDK transport and bounded local graph tracer | `2a47c8a8c994d34d0701173458c7b24e367a4239` |
| [smn-sci-plgn](https://github.com/Br-Johnson/smn-sci-plgn) | Local-agent skills, package adapters, project-export inspection and pinned Commons checks | `50bffb92282039f52db48b94abe006d1a8f75f01` |
| [Salmon Knowledge Commons](https://github.com/salmon-data-mobilization/salmon-knowledge-commons) | Source-backed cards and evidence/verification governance; plugin calls explicit pinned tools | `4458fb9138ac60a4f0bc4195b32798a6fa649e4c` |
| [Salmon Data Package](https://github.com/salmon-data-mobilization/smn-data-pkg) | SDP schema, specification and reference validator; SDK/package boundary | `6806319c6e88d14064688be7f981e8735269c558` |
| [Salmon Domain Ontology](https://github.com/salmon-data-mobilization/salmon-domain-ontology) | Shared concepts/conventions and optional formal contribution pathway; graph vocabulary and SDK term search | `66571e05a49296688ac60fb6d007671fb06fccbd` |
| [Salmon data standards workshop](https://github.com/salmon-data-mobilization/salmon-data-standards-workshop) | Actual Day 1/Day 2 modelling and annotation exercises informing the workbench | `8e22db9e3ac3e4168bc1a60ea98e14c8ade8c8fe` |
| [MetaSalmon](https://github.com/salmon-data-mobilization/metasalmon) | R package engine and mirrored public preparation/validation APIs | `ae1f5d6507f0016479e1ca3e4e4607a5594f1793` |
| [MetaSalmonPy](https://github.com/salmon-data-mobilization/metasalmonpy) | Genuine Python package engine used by app and graph; thin plugin adapters | `943fe1f50d7ac5b88b8be81250dca2e7aeb0f632` |
| [DFO salmon ontology](https://github.com/dfo-pacific-science/dfo-salmon-ontology) | Separate method vocabulary/semantic authority and source version; used through graph/SDK vocabulary routes | `26d7c388a2c97b4098cf267eddca44857f81b36b` |
| [PSC vocabularies](https://gitlab.com/pacific-salmon-commission/psc-data-systems/psc-salmon-vocabularies) | Separate GitLab project 85011955 and governed PSC vocabulary route | `7d8de8d5e783c49f574f80c2cad9bddde9fc22e2` |
| [Tern](https://github.com/Symecology-Institute/tern) | Approved optional experiment-engine direction, separate from the first workbench release; artifact interface designed, no workbench experiment executed | `af7d814ae53c284e4e57dac175b18f1e24444143` |

Only demonstrably connected repositories were inventoried; no account-wide consolidation is implied. A separately named ontology-development-workshop repository was not verified. The actual learner repository above is linked by SDO and contains the relevant exercises.

## Current local candidates and preserved work

Local candidates are ahead of their published surfaces in capability; remote release is not established by a local commit.

| Purpose / checkout | Current local branch and head | Preserved boundary |
| --- | --- | --- |
| Graph integration: `/Users/brettjohnson/.codex/worktrees/workbench-graph-reconcile/smn-data-graph` | `feature/workbench-graph-reconcile`, `4fc51b719cc69da167293f867009b171c278fb36` | Reviewed source changes committed locally; operational documentation remains uncommitted/private. |
| App primary: `/Users/brettjohnson/code/smn-data-gpt-app` | `feature/research-workbench`, `4c9d711180ce47449c500dfd933c3516f829e56c` | Fifteen model/persistence/helper/ADR paths committed; 25 remaining dirty/untracked files, including earlier unrelated work, byte-preserved at commit. |
| Plugin integration: `/Users/brettjohnson/.codex/worktrees/workbench-plugin-reconcile/smn-sci-plgn` | `feature/workbench-plugin-reconcile`, `5b8ac476a0c9e883c45b5dd22f4dfb0773a3263c` | Documentation pointers remain dirty; newer v0.6 adapter surface must survive any old-PR reconciliation. |
| R corrections: `/Users/brettjohnson/code/hub-worktrees/workbench-metasalmon-consumer-fixes` | `feature/workbench-sdk-corrections`, source `50c9a93fd8f639752a850364f6b9fd11d9d78e55`, then generated docs `18120e59388352a768d983a952907a20f9dcaa2d` | Clean isolated candidate; not a released SDK or active consumer installation. |
| Python corrections: `/Users/brettjohnson/code/hub-worktrees/workbench-metasalmonpy-consumer-fixes` | `feature/workbench-sdk-corrections`, `9aed7953188ec38fda1757c8495b099a92321380` | Clean isolated candidate; not installed into app or graph. |

Graph primary `f4cc4e3`, source intake `b11d3bc`, frozen bridge `f5bf336` and SDK adapter candidate `8a52e4f` are preserved. Plugin primary `37a5e624` and pre-existing `thin-front-door` worktree remain separate. R primary `ab3c1b4` and Python primary `92df2ff` are older than their remote defaults and must not be used as assumed-current implementation bases. Earlier 0.5 preparation candidates remain historical evidence. The inventory records 65 worktrees across 13 local roots, including the alias clone; ten were dirty. No reset, fetch, cleanup or branch change occurred for the inventory.

## Executable boundaries

| Surface | Owning code / contract | Verified extent |
| --- | --- | --- |
| Research application | `ResearchWorkbench.tsx`, research server project routes and SQL revisions | Persistent private projects, owner/editor/viewer collaboration, owner-approved contribution policy and separately reviewed public projection. Synthetic hosted proof is bounded; real-owner ocean project acceptance remains open. |
| Metadata helper and private model | `sourceMetadata.ts`, `domainModel.ts`, `DomainModelEditor.tsx`, project persistence | Explicit selected-column metadata consent; private concepts/relationships/glossary and field bindings; synchronized form/diagram, layout-only movement, Undo/Redo and save/reload. One fictional source/model was browser-verified locally at revisions16/17. This is not formal SKOS/OWL authoring, scientific approval or an accepted graph. |
| Genuine draft package | `POST /api/research/package` → app `lib/salmonpy/` / Python export endpoint | Exact caller consent precedes transient processing; SDK owns package generation/validation. Hosted six-file synthetic export is verified. Raw/download CSV bytes can differ while parsed grid is preserved. |
| Local same-package tracer | App PrepareView/local child transport → graph-owned existing-package adapter | One fictional SDK package passes through actual graph compilation, native store, reviewed inspection and a private ZIP; original six files survive byte-for-byte. Isolated temporary execution is local, not a hosted graph service or general scientific operation. |
| Graph admission and inspection | `combine.py`, `review.py`, `identity.py`, `catalog.py`, `serve/`, `__main__.py` | Strict current and explicit-pinned legacy admission, pending assertions, decisions/views, structural catalog, reviewed/full local SELECT/ASK, four MCP tools and stdio startup. Full `combine()` remains current-format-only. Original/corrected unversioned legacy graphs cannot be silently merged together. |
| Table binding | Graph's explicit existing-build binding interface | Retains exact CSV/source and normalized Parquet projection distinction. Does not materialize full source tables, execute numerical SQL, normalize or pool observations. |
| Private release and preparation | `release.py`, `publish/schemaorg.py`, `publish/knb.py` | Private integrity/assembly, stated metadata and non-executable offline KNB review plans. Public assembly, live uploads, release-wide KNB and Zenodo remain separate. |
| Local-agent plugin | Workbench/framework skills and `scripts/workbench_project.py` | Project-export inspection and explicit disclosure-review preparation. No hosted API collaboration, decision application or enabled research assistant. |
| Package/term adapters | Plugin `_package_adapter.py`, MetaSalmon/MetaSalmonPy | SDK functions remain authoritative. Older PR request-error fixes are not fully present in local5b8; current bool coercions require a future scoped reconciliation, not wholesale replacement of v0.6 APIs. |

## Runtime and hosting identity

The graph's active isolated runtime is genuinely installed from local Git SDK **`3f5320abcc9cba653cee4bd78bae4c580d3b8477`**, version0.6.0. Its lock and installed-source checks bind that exact local repository; it is not a portable public release. App `web/requirements.txt` remains pinned to **`943fe1f50d7ac5b88b8be81250dca2e7aeb0f632`**. General plugin adapters pin **v0.6.0**. Equal version names do not prove exact code/API equivalence. New correction candidates above have not changed these active pins.

Hosting is **Vercel with Marketplace-backed Neon**, not Sites. The protected hosted app remains **`c313dce9e60b946e19e04ba89ce875328bc333b9`**. Its earlier synthetic authentication, collaboration, package and brief proofs are complete; later local tracer/model features have not been deployed. Existing protection/origins/aliases are unchanged. The in-app assistant is disabled and labelled **Coming soon**. Local Salmon Science skills are a separate route.

## Review and release boundaries

R17 in the roadmap owns the current read-only PR inventory/dispositions. Exact base/head/current-target/common-ancestor, changed-file, CI/review, effective-rule and workflow observations are in the private [inventory receipt](/Users/brettjohnson/code/smn-data-graph/runs/20261024T0300Z-codex-coordination/connected-repositories-20261025-current/inventory-receipt.json). Source reviews are separate from mechanical status: empty status contexts are not running CI, comments are not approvals, and green checks are not scientific acceptance. Workshop/DFO currently require one approving review, with none observed. Private-plan protection responses elsewhere do not prove absent governance.

The broad merge delegation was denied by automatic approval review. No merge, push, PR/issue change, review request, CI rerun, deploy or release follows from this map. Exact candidate evidence and action authorization must resolve before any such operation. Python/DFO/workshop/PSC merge workflows can deploy documentation; provider-side hooks are not exhaustively described by GitHub Actions metadata.

The single roadmap retains actual remaining work: general app/plugin graph wiring, full table/numerical operation contracts, hosted transport, deliberate namespace/key transitions preserving frozen identifiers, reviewed public release and a source-supported ocean result. The approved private conceptual editor does not decide formal authoring, bridge activation or research operations. Project/application/organization vocabularies remain useful independently of optional shared-SDO promotion.

Private raw sources, PDFs, packages, graphs, operational receipts and environment data stay local unless their exact disclosure is approved. Discovery metadata does not establish marine-entry age, first-winter survival, exposure or a continuous cohort. No automatic normalization, live unreviewed bridge, fabricated term/provenance/identity or MAX-to-Spawners substitution is authorized. The scheduled task remains deleted.
