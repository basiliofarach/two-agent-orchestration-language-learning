"""The tutoring turn as a LangGraph state graph (DEC-0004, DEC-0005)."""

from abc import ABC, abstractmethod
from datetime import datetime

from langgraph.graph import END, START, StateGraph

from tutor_core.application.turn.admission import StageAdmission
from tutor_core.application.turn.guarded_generation import GenerationGuard
from tutor_core.application.turn.guarded_retrieval import RetrievalGuard
from tutor_core.application.turn.state import TurnGraphState
from tutor_core.domain.models.turn import TurnState
from tutor_core.domain.models.verdict import GateVerdict
from tutor_core.domain.ports.clock import ClockPort
from tutor_core.domain.ports.oversight_gate import OversightGatePort


class TurnOrchestrator(ABC):
    """Run one turn through the gates and agents. Not a DEC-0001 port.

    The ABC is the seam the execute stage holds, so that stage can be tested
    without LangGraph and the graph can be tested without a database.
    """

    @abstractmethod
    async def run(self, turn: TurnState) -> TurnGraphState:
        """Return the graph state after the last node that ran."""
        raise NotImplementedError  # pragma: no cover


class TurnNodes:
    """The graph's nodes and its one routing rule. Each node is thin.

    A node resolves nothing: it delegates to a guard or a gate it was given,
    writes the result onto the turn, and returns the fields it changed.
    Gates return verdicts; this class is what assigns to the turn
    (DEC-0010). Logging the verdicts is the execute stage's job, from the
    state this graph returns.
    """

    def __init__(
        self,
        retrieval: RetrievalGuard,
        generation: GenerationGuard,
        sensitivity: OversightGatePort,
        drift: OversightGatePort,
        clock: ClockPort,
        admission: StageAdmission,
    ) -> None:
        self._retrieval = retrieval
        self._generation = generation
        self._sensitivity = sensitivity
        self._drift = drift
        self._clock = clock
        self._admission = admission

    def _stamp(self, verdict: GateVerdict, consulted: datetime) -> GateVerdict:
        """Record when the gate was consulted. Recording is this class's job.

        A gate returns a decision, not a time (rule 4), so the clock read
        taken before the gate ran is the one the row carries.
        """
        return verdict.model_copy(update={"evaluated_at": consulted})

    async def permission_then_retrieval(
        self, state: TurnGraphState
    ) -> dict[str, object]:
        """Permission gate, then retrieval only on ``pass`` (REQ-GATES).

        The clock is read before the guard runs, so the gate's
        ``evaluated_at`` precedes retrieval, as the gate does.
        """
        consulted = self._clock.now()
        result = await self._retrieval.run(state.turn)
        if result.context is not None:
            state.turn.retrieved = result.context.knowledge
            state.turn.history = result.context.history
        return {
            "turn": state.turn,
            "verdicts": (*state.verdicts, self._stamp(result.verdict, consulted)),
            "graph_ended_after": "context_and_permission",
        }

    async def conflict_then_generation(
        self, state: TurnGraphState
    ) -> dict[str, object]:
        """Conflict gate, then generation only on ``pass`` (REQ-GATES).

        Stamped before the guard runs, so before the model is called.
        """
        consulted = self._clock.now()
        result = await self._generation.run(state.turn)
        draft = result.draft
        if draft is not None:
            state.turn.generated = draft.unit
            state.turn.safety_flags = draft.safety_flags
        return {
            "turn": state.turn,
            "verdicts": (*state.verdicts, self._stamp(result.verdict, consulted)),
            "draft": draft,
            "graph_ended_after": "conflict_and_ambiguity",
        }

    async def sensitivity(self, state: TurnGraphState) -> dict[str, object]:
        """Sensitivity gate, after generation."""
        consulted = self._clock.now()
        verdict = await self._sensitivity.evaluate(state.turn)
        return {
            "verdicts": (*state.verdicts, self._stamp(verdict, consulted)),
            "graph_ended_after": "sensitivity_and_high_stakes",
        }

    async def drift(self, state: TurnGraphState) -> dict[str, object]:
        """Drift gate, after generation."""
        consulted = self._clock.now()
        verdict = await self._drift.evaluate(state.turn)
        return {
            "verdicts": (*state.verdicts, self._stamp(verdict, consulted)),
            "graph_ended_after": "drift_and_anomaly",
        }

    def proceed(self, state: TurnGraphState) -> bool:
        """Continue when admission says so. S stops; A1 does not (DEC-0017)."""
        return self._admission.admits(state)


class LangGraphTurnOrchestrator(TurnOrchestrator):
    """permission → retrieval → conflict → generation → sensitivity → drift.

    The order is the graph's edges, not a list a loop walks (DEC-0005). A
    conditional edge after every gate asks ``StageAdmission``. On S a
    non-pass verdict ends the graph, so a permission ``stop`` means
    retrieval never runs. On A1 the same edge continues (DEC-0017). Human
    review still starts from a turn that carries any non-pass row.
    """

    def __init__(self, nodes: TurnNodes) -> None:
        graph = StateGraph(TurnGraphState)
        graph.add_node("permission_then_retrieval", nodes.permission_then_retrieval)
        graph.add_node("conflict_then_generation", nodes.conflict_then_generation)
        graph.add_node("sensitivity", nodes.sensitivity)
        graph.add_node("drift", nodes.drift)
        graph.add_edge(START, "permission_then_retrieval")
        graph.add_conditional_edges(
            "permission_then_retrieval",
            nodes.proceed,
            {True: "conflict_then_generation", False: END},
        )
        graph.add_conditional_edges(
            "conflict_then_generation",
            nodes.proceed,
            {True: "sensitivity", False: END},
        )
        graph.add_conditional_edges(
            "sensitivity",
            nodes.proceed,
            {True: "drift", False: END},
        )
        graph.add_edge("drift", END)
        self._compiled = graph.compile()

    async def run(self, turn: TurnState) -> TurnGraphState:
        """Invoke the compiled graph on one turn."""
        final = await self._compiled.ainvoke(TurnGraphState(turn=turn))
        return TurnGraphState.model_validate(final)
