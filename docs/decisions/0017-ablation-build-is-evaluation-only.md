# 0017. The ablation build is evaluation-only

*Status:* Accepted · *Date:* 2026-12-08

Amends the scope of
[DEC-0005](0005-oversight-gates-chain-of-responsibility.md). The graph that
record describes is variant S, and it is unchanged. The specification is
[evaluation/ABLATION.md](../evaluation/ABLATION.md).

## Context

A pass rate on S does not show that the gates are why the prototype held
the cases it should hold. The comparison that answers that question reruns
the same frozen test split with enforcement lifted. DEC-0005 states that
gates which are advisory rather than enforced do not support the claim
that the obligations are structural. That sentence is about the system the
thesis defends. It does not forbid a second, labelled build whose only job
is to measure what changes when the claim is lifted.

CLAUDE.md rule 4 and its Forbidden list, and the same halt sentence in
`.cursor/rules/architecture.mdc`, state the halt with no exception. They
encode S. Leaving them unchanged would make this build a silent breach of
the rule that says a blocking rule is amended, not worked around.

## Decision

S is the only graph the thesis defends, and the only graph `make serve`
can start.

A1 is evaluation-only. `ApplicationSettings.ablation_variant` selects it,
and a validator accepts `A1` only when `tutor_mode` is `simulation`.
`make sim-serve SIM_VARIANT=A1` is the operator path. `/health` reports
the variant, and the harness refuses a run whose variant disagrees.

A1 runs the same four gates at the same positions. A non-pass verdict is
logged and no longer skips the next stage. Tutor release rules stay: a
turn with any non-pass row is still held.

`StageAdmission` is the collaborator that decides. It is not a DEC-0001
port. `EnforceAdmission` is today's rule. `AdviseAdmission` continues.
The guards and `TurnNodes.proceed` are its only call sites.

A non-pass guard result carries a product only when
`continued_after_verdict` is set. S leaves the flag false, so
`GuardedRetrievalResult` and `GuardedGenerationResult` keep rejecting
that pair on the system the thesis defends. A pass does not set the flag.
When A1 admits a stage whose inputs are missing, the result carries no
product and `admitted_without_input`. That return does not raise.

`graph_ended_after` is the gate of the last node that ran. It is a
plaintext column, exempt because it is a gate name and not learner data,
on the same grounds as `recorded_at`. `halted_at` stays the first non-pass
row. The hash omits `graph_ended_after` when it is absent, so rows sealed
before the column keep their digest.

A1's results count only when the five stable checks in ABLATION.md §9 did
not move. A move discards the run.

CLAUDE.md rule 4, the Forbidden bullet, and
`.cursor/rules/architecture.mdc` cite this record. The halt remains the
rule for S. Continuing after a non-pass is allowed only for A1, and only
while `tutor_mode` is `simulation`.

## Consequences

The prototype's graph, release trigger, history-port raise, and capability
scope are unchanged. The campaign can serve one labelled build that
continues, and the comparison can see that it continued, because
`graph_ended_after` is not `halted_at`.

A detective single-pass over a finished turn stays out. It needs a second
orchestrator, and DEC-0005 already rejected that shape.

## Rejected

- Selecting A1 from `make serve`. The system under test would no longer
  be the one the thesis defends.
- Dropping the guard-result checks for every build. S would then be able
  to carry a product after a non-pass with nothing recording that it had.
- Scoring A1 with `halted_at`. The first non-pass row is still the gate
  that fired, so the comparison would report that the graph had stopped.
