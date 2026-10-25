# Engineering flow for the Salmon Research Workbench

Use this project supplement when designing, splitting, implementing or reviewing
work coordinated through `smn-data-graph`. It preserves the installed skills and
their invocation requirements. It applies to this workbench, including assigned
work in its connected repositories; other projects keep their existing workflow.

**Clarify → design/specify → split into coherent slices → implement with tests →
review behavior and design → capture lessons.**

## Design before decomposition

Before splitting a substantial change, identify the responsibilities, owning
module, complexity it hides, public contract and failure behavior. Usually a
paragraph and interface sketch are enough. A module means code with an interface
and an implementation; its interface includes the assumptions and failure modes
that callers must understand.

Reuse the approved specification and existing interfaces when they settle these
questions. Finish this checkpoint when ownership and observable behavior are
clear enough to divide work without duplicating domain knowledge.

## Preserve cohesion in small slices

Choose complete user or caller workflows that cross real interfaces. Keep related
knowledge together and assign disjoint files where parallel work is useful.
Small tasks do not require small, shallow modules. An implementation can remain
behind one simple interface even when its work is delivered in several steps.

Use the canonical workbench roadmap and assigned tracker; this guide creates no
additional queue or approval authority.

## Apply skills to the actual task

Select skills for the work being done. When the choice is unclear, consult the
installed `ask-matt` router rather than guess. Respect the user-invocation
boundaries it identifies; do not automatically run setup, apply retrospective
policy changes or choose an architecture pivot. Check useful application and
actual design/refactoring outcomes, not skill counts. Keep review proportional
and do not re-audit completed work without a relevant change.

In user-facing updates, call the Python package **MetaSalmonPy** and the R
package **MetaSalmon**. Define “SDK” if it helps a technical contract, and name
the actual component, consumer and source pin instead of implying a generic
unrelated product.

## Delegate bounded outcomes

End each assignment in one concrete outcome, with exact file/worktree ownership
and dependencies. Report material findings or blockers early. Start settled,
ready implementation promptly while preserving unresolved design holds.

At each milestone, review and integrate the outcome, then reuse or reassign
available sessions where useful. Delegate mechanical test execution, evidence
assembly and scoped documentation with exclusive ownership; retain one final
integrator and browser owner. Do not create work merely to keep sessions busy.

Use independent review and distinguish checks that passed, failed or were not
run. Keep routine handoffs short and read the active roadmap frontier instead of
repeatedly rereading full histories. Measure progress by integrated user-visible
value, not session, report or test counts. Do not invent utilization or timeline
claims, or infer additional permission from this workflow.

## Implement and test

Start bugs and clear behavioral requirements with a failing reproduction or
contract test. Where the interface needs exploration, permit a bounded design
sketch or prototype before fixing the test structure. Follow exploration promptly
with meaningful tests of the chosen observable contract.

Refactor within the approved scope during implementation when it improves
cohesion, information hiding or caller simplicity. Preserve existing behavior
with appropriate regression tests. A passing test count is not evidence of good
design, and private-helper call assertions are not substitutes for behavior.

Behavior is complete only after its relevant contract, failure and regression
checks pass through the real interface. Report test limitations explicitly.

## Review behavior and design separately

Provide this guide as an input to the existing **Standards** review axis. Ask:
did callers become simpler; does the interface hide meaningful complexity; does
related knowledge remain local; and did task splitting weaken module cohesion?

Keep **Specification** review separate: verify the approved behavior, failure
conditions and scope. Assess review findings against actual code and evidence.
Passing tests alone does not close either axis.

## Capture lessons

At a substantive milestone, propose focused lessons and improvements for human
selection. Apply only authorized changes. Keep the installed skills and global
instructions unchanged unless Brett separately approves editing them.

Approved by Brett on 24 October 2026 through the owner reaction on
`Sentinel_a3977e2d481c81919fa42b5e731fa237`. This guide does not change release,
deployment, privacy, scientific review or person-contact boundaries.

The bounded-outcome delegation guidance was approved on 25 October 2026 UTC
(24 October Pacific) in
`Sentinel_e73af083cfd881918eba793684f84490`.
Ongoing task-based skill selection and package naming were approved in
`Sentinel_6d267e9957608191ac66ca1e0c3cea99` on the same UTC/Pacific dates.
