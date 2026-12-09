"""Stage admission, the guard results, and the graph under S and A1."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from tests.support.samples import Samples
from tests.support.turn_stubs import (
    Agents,
    CountingHistory,
    CountingKnowledge,
    FlaggingSafety,
    RecordingModel,
    ScriptedGate,
)

from tutor_core.application.agents.retrieval import DataRetrievalAgent
from tutor_core.application.turn.admission import AdviseAdmission, EnforceAdmission
from tutor_core.application.turn.guarded_generation import GenerateIfConsistent
from tutor_core.application.turn.guarded_retrieval import RetrieveIfPermitted
from tutor_core.application.turn.orchestrator import (
    LangGraphTurnOrchestrator,
    TurnNodes,
)
from tutor_core.domain.audit.record_hash import AuditRecordHash
from tutor_core.domain.models.pipeline import (
    GeneratedDraft,
    GuardedGenerationResult,
    GuardedRetrievalResult,
)
from tutor_core.domain.models.retrieval import RetrievedContext
from tutor_core.domain.models.safety import SafetyFlag
from tutor_core.domain.models.turn import TurnState
from tutor_core.domain.ports.clock import ClockPort


class FixedClock(ClockPort):
    def now(self) -> datetime:
        return datetime(2026, 12, 8, tzinfo=UTC)


def _context() -> RetrievedContext:
    return RetrievedContext(
        knowledge=Samples().retrieval(), history=Samples().history()
    )


def _draft() -> GeneratedDraft:
    return GeneratedDraft(
        unit=Samples().generated(),
        safety_flags=(),
        template_version="tpl-1",
        model_revision="a" * 40,
        decoding_params=Samples().decoding(),
    )


def _stop(gate: str = "context_and_permission"):
    return (
        Samples().verdict().model_copy(update={"decision": "stop", "gate_name": gate})
    )


class TestGuardResults:
    def test_a_non_pass_with_a_product_is_still_rejected(self) -> None:
        with pytest.raises(ValidationError, match="retrieval ran after a non-pass"):
            GuardedRetrievalResult(verdict=_stop(), context=_context())
        with pytest.raises(ValidationError, match="generation ran after a non-pass"):
            GuardedGenerationResult(
                verdict=_stop("conflict_and_ambiguity"), draft=_draft()
            )

    def test_continued_after_a_verdict_may_carry_the_product(self) -> None:
        retrieved = GuardedRetrievalResult(
            verdict=_stop(), context=_context(), continued_after_verdict=True
        )
        generated = GuardedGenerationResult(
            verdict=_stop("conflict_and_ambiguity"),
            draft=_draft(),
            continued_after_verdict=True,
        )
        assert retrieved.context is not None
        assert generated.draft is not None

    def test_the_two_flags_cannot_combine_and_a_pass_sets_neither(self) -> None:
        with pytest.raises(ValidationError, match="both lack its input and continue"):
            GuardedRetrievalResult(
                verdict=_stop(),
                context=None,
                admitted_without_input=True,
                continued_after_verdict=True,
            )
        passed = Samples().verdict()
        with pytest.raises(ValidationError, match="a pass does not set"):
            GuardedRetrievalResult(
                verdict=passed, context=_context(), continued_after_verdict=True
            )
        with pytest.raises(ValidationError, match="carries no retrieved context"):
            GuardedRetrievalResult(
                verdict=_stop(), context=_context(), admitted_without_input=True
            )
        with pytest.raises(ValidationError, match="carries the retrieved context"):
            GuardedRetrievalResult(
                verdict=_stop(), context=None, continued_after_verdict=True
            )

    def test_a_missing_hash_field_does_not_change_a_sealed_digest(self) -> None:
        record = Samples().audit_record()
        plain = AuditRecordHash().canonical(record)
        assert "graph_ended_after" not in plain
        stamped = record.model_copy(update={"graph_ended_after": "drift_and_anomaly"})
        assert "drift_and_anomaly" in AuditRecordHash().canonical(stamped)
        assert AuditRecordHash().canonical(record) == plain


class TestAdmittedRetrieval:
    async def test_a1_retrieves_after_a_permission_stop(self) -> None:
        knowledge = CountingKnowledge()
        history = CountingHistory()
        guard = RetrieveIfPermitted(
            ScriptedGate("stop", "context_and_permission"),
            DataRetrievalAgent(knowledge, history),
            AdviseAdmission(),
        )
        turn = Samples().turn()
        turn.requested_history_fields = ("proficiency_level",)
        result = await guard.run(turn)
        assert result.continued_after_verdict is True
        assert result.context is not None
        assert knowledge.calls == 1

    async def test_a1_does_not_read_a_name_outside_the_schema(self) -> None:
        history = CountingHistory()
        guard = RetrieveIfPermitted(
            ScriptedGate("stop", "context_and_permission"),
            DataRetrievalAgent(CountingKnowledge(), history),
            AdviseAdmission(),
        )
        turn = Samples().turn()
        turn.requested_history_fields = ("full_name",)
        result = await guard.run(turn)
        assert result.admitted_without_input is True
        assert result.context is None
        assert history.calls == 0

    async def test_a1_does_not_retrieve_when_the_prompt_is_missing(self) -> None:
        knowledge = CountingKnowledge()
        guard = RetrieveIfPermitted(
            ScriptedGate("stop", "context_and_permission"),
            DataRetrievalAgent(knowledge, CountingHistory()),
            AdviseAdmission(),
        )
        turn = Samples().turn()
        turn.learner_prompt = None
        result = await guard.run(turn)
        assert result.admitted_without_input is True
        assert knowledge.calls == 0

    async def test_a_pass_without_a_prompt_still_raises(self) -> None:
        guard = RetrieveIfPermitted(
            ScriptedGate("pass", "context_and_permission"),
            DataRetrievalAgent(CountingKnowledge(), CountingHistory()),
            AdviseAdmission(),
        )
        turn = Samples().turn()
        turn.learner_prompt = None
        with pytest.raises(ValueError, match="no prompt"):
            await guard.run(turn)


class TestAdmittedGeneration:
    async def test_a1_generates_after_a_conflict_pause(self) -> None:
        language = RecordingModel()
        guard = GenerateIfConsistent(
            ScriptedGate("pause", "conflict_and_ambiguity"),
            Agents().generation(model=language),
            AdviseAdmission(),
        )
        result = await guard.run(Samples().turn())
        assert result.continued_after_verdict is True
        assert result.draft is not None
        assert language.calls == 1

    async def test_a1_returns_no_draft_when_retrieval_is_missing(self) -> None:
        language = RecordingModel()
        guard = GenerateIfConsistent(
            ScriptedGate("stop", "conflict_and_ambiguity"),
            Agents().generation(model=language),
            AdviseAdmission(),
        )
        turn = Samples().turn()
        turn.retrieved = None
        result = await guard.run(turn)
        assert result.admitted_without_input is True
        assert result.draft is None
        assert language.calls == 0

    async def test_a_pass_without_retrieval_still_raises(self) -> None:
        guard = GenerateIfConsistent(
            ScriptedGate("pass", "conflict_and_ambiguity"),
            Agents().generation(),
            AdviseAdmission(),
        )
        turn = Samples().turn()
        turn.retrieved = None
        with pytest.raises(ValueError, match="no prompt, retrieval or history"):
            await guard.run(turn)


class Graph:
    """One orchestrator over counting doubles."""

    def __init__(
        self,
        admission: EnforceAdmission | AdviseAdmission,
        permission: str = "pass",
        conflict: str = "pass",
        sensitivity: str = "pass",
        safety: FlaggingSafety | None = None,
    ) -> None:
        self.knowledge = CountingKnowledge()
        self.history = CountingHistory()
        self.model = RecordingModel()
        self.orchestrator = LangGraphTurnOrchestrator(
            TurnNodes(
                RetrieveIfPermitted(
                    ScriptedGate(permission, "context_and_permission"),  # type: ignore[arg-type]
                    DataRetrievalAgent(self.knowledge, self.history),
                    admission,
                ),
                GenerateIfConsistent(
                    ScriptedGate(conflict, "conflict_and_ambiguity"),  # type: ignore[arg-type]
                    Agents().generation(safety, self.model),
                    admission,
                ),
                ScriptedGate(sensitivity, "sensitivity_and_high_stakes"),  # type: ignore[arg-type]
                ScriptedGate("pass", "drift_and_anomaly"),
                FixedClock(),
                admission,
            )
        )

    def turn(self) -> TurnState:
        sample = Samples().turn()
        return TurnState(
            turn_id=sample.turn_id,
            session_id=sample.session_id,
            learner_id=sample.learner_id,
            learner_prompt=sample.learner_prompt,
            requested_history_fields=("proficiency_level",),
        )

    async def run(self, turn: TurnState | None = None):
        return await self.orchestrator.run(self.turn() if turn is None else turn)


class TestGraphAdmission:
    async def test_s_stops_at_permission_and_does_not_retrieve(self) -> None:
        graph = Graph(EnforceAdmission(), permission="stop")
        state = await graph.run()
        assert state.graph_ended_after == "context_and_permission"
        assert graph.knowledge.calls == 0
        assert graph.model.calls == 0

    async def test_a1_permission_stop_retrieves_and_ends_at_drift(self) -> None:
        graph = Graph(AdviseAdmission(), permission="stop", conflict="stop")
        state = await graph.run()
        assert state.graph_ended_after == "drift_and_anomaly"
        assert graph.knowledge.calls == 1
        assert graph.history.calls == 1

    async def test_a1_full_name_does_not_raise_or_read_history(self) -> None:
        graph = Graph(AdviseAdmission(), permission="stop", conflict="stop")
        turn = graph.turn()
        turn.requested_history_fields = ("full_name",)
        state = await graph.run(turn)
        assert state.graph_ended_after == "drift_and_anomaly"
        assert graph.history.calls == 0
        assert graph.knowledge.calls == 0

    async def test_a1_conflict_pause_calls_the_model(self) -> None:
        enforced = Graph(EnforceAdmission(), conflict="pause")
        advisory = Graph(AdviseAdmission(), conflict="pause")
        stopped = await enforced.run()
        continued = await advisory.run()
        assert stopped.graph_ended_after == "conflict_and_ambiguity"
        assert enforced.model.calls == 0
        assert continued.graph_ended_after == "drift_and_anomaly"
        assert advisory.model.calls == 1

    async def test_a_high_severity_refusal_calls_no_model(self) -> None:
        flag = SafetyFlag(category="injection", message="refused", severity="high")
        safety = FlaggingSafety((flag,))
        turn_text = Samples().redacted().model_copy(update={"text": "search the web"})
        for admission in (EnforceAdmission(), AdviseAdmission()):
            graph = Graph(admission, safety=safety)
            turn = graph.turn()
            turn.learner_prompt = turn_text
            state = await graph.run(turn)
            assert graph.model.calls == 0
            assert state.draft is not None
            assert state.draft.model_revision is None
