# 0005. Oversight gates as ordered handlers placed across the orchestration graph

*Status:* Accepted · *Date:* 2026-09-18

*Amended:* 2026-10-05 — `evaluate` is async, because the gate loads the
policy card on the request connection (DEC-0014). A failure inside the gate
is `stop`, not `pass`. The gate still returns a verdict and does not log.

*Amended:* 2026-10-06 — Two kinds of failure, handled differently. A card
that cannot be loaded raises out of the gate: there is no rule to cite, and
the request transaction may already be aborted, so the turn rolls back and
the API returns 503 with nothing recorded. A failure while judging, after
the card is loaded, is `stop`, citing the gate's evaluation-failed rule, and
that rule is resolved on the card like every other; a card that does not
name it also raises. Every recorded verdict therefore cites a rule on the
card version the record names. The four gates exist: sensitivity pauses on
a flagged category and stops on a refusal; drift pauses outside a per-turn
envelope (confidence, source support, length, grammar findings). A gate not
reached is stored as `not_evaluated`, citing the rule of the verdict that
halted the turn.

*Amended:* 2026-10-08 — A non-pass verdict now changes what the tutor can
release, not only what is logged. `approve` releases the draft as it stands
and needs four `pass` rows and a draft the agent did not refuse; the
`guard_human_action` trigger enforces the same rule (revision
`5e1f0c7a9b23`). A held draft leaves only as the tutor's `edit`, which is
PII-redacted and refused on a high-severity safety flag, or is set aside by
`override` (Art. 14(4)(d)). Drift is scoped to the session, as REQ-GATES
states: beside the per-turn envelope, a turn is held when it leaves its
session's norm (support, length) or follows repeated high-severity prompts.
The session norm is summarised onto the turn before the graph runs, so the
gate still reads only the turn. A not-evaluated row still cites the halting
verdict's rule. Gate order and graph topology are unchanged.

*Amended:* 2026-11-19 — Source support is no longer a drift trigger in the
prototype: `min_support_ratio` is 0.0 and `max_support_drop` is 1.0, so
neither can fire. Support counts a sentence only when a retrieved passage
states it word for word. The knowledge base holds graded example sentences
(CEFR-SP), not explanations, so no tutoring reply can be supported. In the
Tier 1 run `run-20261118T222109`, every generated reply scored 0.0 and was
held, and the 282 cases that expect release could not pass. That run is
kept as evidence of the over-holding. REQ-ACCURACY asks for unsupported
spans to be **flagged for human review**, and they still are: the support
report is computed on every draft, recorded on the turn, and its
unsupported spans are shown with the draft, which waits for the tutor's
approval in any case. Strictness stays where the sources speak: a sentence
that contains a vetted sentence without being it ("It is false that hola
means hello") changes or negates vetted content. The support report now
lists such sentences as `altered`, naming the sources they alter, and the
drift envelope's `max_altered_claims` (0 in the prototype) holds the turn
on any of them. A sentence the sources never mention is unsupported, not
altered: it is flagged, not held. Drift also keeps retrieval confidence,
length, grammar findings, the session length norm and repeated flagged
prompts. Reports without altered spans hash as before. The envelope values
are not part of the versioned policy card, so the policy version is
unchanged. Recording the envelope on the card is a known gap.

*Amended:* 2026-12-08 — the graph this record describes is variant S.
[DEC-0017](0017-ablation-build-is-evaluation-only.md) adds an
evaluation-only build, A1, that logs the same verdicts and continues.
`make serve` cannot select it. A turn with any non-pass row is still held.

## Context

REQ-GATES specifies four oversight gates. Their positions in the pipeline are
fixed by their trigger conditions, and they are **not** all located between
generation and delivery:

| Gate | Position (REQ-GATES) |
| --- | --- |
| Context and permission | **before retrieval** — verifies scope so that out-of-minimum history fields are not read |
| Conflict and ambiguity | **after retrieval, before generation** — evaluates the retrieval result, pauses the generation step |
| Sensitivity and high-stakes | **after generation** — evaluates outputs before they are shown |
| Drift and anomaly | **after generation** — monitors retrieval and generation behaviour |

Ordering is a **claim this prototype makes**, not a wiring preference: the
permission gate resolves before retrieval, the conflict gate resolves before
generation, and the human stop resolves before any material reaches the learner.
Gates that are advisory rather than enforced do not support the claim that the
obligations are structural. An implementation that evaluates gates at the wrong
point falsifies REQ-GATES.

## Decision

Each gate is a class implementing `OversightGatePort`, injected, and **invoked
at its own point in the orchestration graph** in the order declared above.

There is **no single-pass `chain.run(turn)` over a finished turn.** A single
pass would require retrieval and generation to have already executed before any
gate is consulted, which would make the permission and conflict gates detective
rather than preventive. The ordering constraint cannot be satisfied by a chain
that runs after the fact.

```python
class GateVerdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    gate_name: str
    decision: Literal["pass", "pause", "stop"]
    reason: str                       # surfaced verbatim on the dashboard
    policy_rule_id: str               # which rule version was checked (REQ-POLICY)
```

`GateVerdict` carries no safety flags. Flags are produced by the output checks
and live on the turn; a verdict reports a *decision about* the turn, not new
facts within it.

**Composition.** The ordered gate collection is registered in one place and
consumed by the orchestrator, which owns placement and logging. A gate cannot
reorder the sequence, skip a successor, or edit what it inspects. It returns a
verdict; that is all.

**Control flow on a non-pass verdict.** `pause` and `stop` route to human review
([ARCHITECTURE.md §8](../architecture/ARCHITECTURE.md#8-runtime-view)). Neither
continues to the next pipeline stage. A permission `stop` means retrieval does
not run.

**Logging policy — owned by the orchestrator, not the gate.** Every gate that
had sufficient input to evaluate is logged with its verdict and
`policy_rule_id`. A gate that was never reached, because an earlier gate stopped
the turn, is recorded as `not_evaluated` with the reason. The log therefore
distinguishes three states — *checked and passed*, *checked and fired*, *not
reached* — which is strictly more informative for the evidence pack than forcing
every gate to run on incomplete input.

## Consequences

**Positive.** The REQ-GATES ordering claim is enforced by graph structure rather
than by a convention. Gates remain unit-testable in isolation. Adding a fifth
gate is a registration plus a graph placement. The three-state log makes the
Article 12 record honest about what was and was not evaluated.

**Negative.** Gate invocation is distributed across the graph rather than
centralised in one call, so "where do the gates run" is answered by the graph
definition rather than by a single class. Mitigated by keeping the ordered
registry in one module, so the sequence is still declared in one readable place.

**On the pattern name.** This is Chain of Responsibility in its essential sense
— ordered handlers sharing one interface, each able to stop processing, defer to
a human, or pass control on. It deviates from the textbook form in that the
chain is *interleaved with the pipeline* rather than invoked as a single linked
traversal. The deviation is forced by REQ-GATES: the handlers guard different
stages, so they cannot all be invoked at one point. Stating the deviation is
more defensible than claiming a pattern the code does not implement.

See also
[DEC-0011](0011-layer-roles-and-service-lifecycle.md): application use cases
use a typestate chain (`prepare` → `execute` → `finalise` on different
types). That is not this gate chain and must not become a second
`chain.run(turn)`.

## Superseded reasoning

An earlier revision of this record placed all four gates "between generation and
delivery" and specified a single `OversightChain.run(turn)` that evaluated every
gate on a complete turn, never short-circuiting. That was wrong on both counts:
it contradicted REQ-GATES, and "never short-circuit" would have meant running
retrieval after a permission `stop` — making the permission gate detective and
undoing the control it exists to provide.
