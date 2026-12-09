"""Conflict gate, then generation. A non-pass verdict does not call the model."""

from abc import ABC, abstractmethod

from tutor_core.application.agents.generation import GenerationAgent
from tutor_core.application.turn.admission import StageAdmission
from tutor_core.application.turn.state import TurnGraphState
from tutor_core.domain.models.pipeline import GuardedGenerationResult
from tutor_core.domain.models.turn import TurnState
from tutor_core.domain.ports.oversight_gate import OversightGatePort


class GenerationGuard(ABC):
    """One graph point: conflict, then generation. Not a DEC-0001 port.

    This is not a single-pass chain over a finished turn (DEC-0005). It
    is the edge the conflict gate guards.
    """

    @abstractmethod
    async def run(self, turn: TurnState) -> GuardedGenerationResult:
        """Evaluate the retrieval. Generate only on ``pass``."""
        raise NotImplementedError  # pragma: no cover


class GenerateIfConsistent(GenerationGuard):
    """Call the generation agent only when admission says the stage may run.

    The task is the redacted prompt on the turn; the context and history
    are what the retrieval node wrote there. A continued stage whose
    prompt, retrieval, or history is missing returns no draft.
    """

    def __init__(
        self,
        gate: OversightGatePort,
        agent: GenerationAgent,
        admission: StageAdmission,
    ) -> None:
        self._gate = gate
        self._agent = agent
        self._admission = admission

    async def run(self, turn: TurnState) -> GuardedGenerationResult:
        """Pause or stop leaves the model uncalled, unless A1 admitted it."""
        verdict = await self._gate.evaluate(turn)
        provisional = TurnGraphState(turn=turn, verdicts=(verdict,))
        if not self._admission.admits(provisional):
            return GuardedGenerationResult(verdict=verdict, draft=None)
        prompt = turn.learner_prompt
        retrieved = turn.retrieved
        history = turn.history
        missing = prompt is None or retrieved is None or history is None
        if missing and verdict.decision != "pass":
            return GuardedGenerationResult(
                verdict=verdict, draft=None, admitted_without_input=True
            )
        if prompt is None or retrieved is None or history is None:
            msg = "a passing conflict verdict has no prompt, retrieval or history"
            raise ValueError(msg)
        draft = await self._agent.generate(prompt.text, retrieved, history)
        return GuardedGenerationResult(
            verdict=verdict,
            draft=draft,
            continued_after_verdict=verdict.decision != "pass",
        )
