"""Permission gate, then retrieval. A non-pass verdict does not retrieve."""

from abc import ABC, abstractmethod
from typing import get_args

from tutor_core.application.agents.retrieval import RetrievalAgent
from tutor_core.application.turn.admission import StageAdmission
from tutor_core.application.turn.state import TurnGraphState
from tutor_core.domain.models.learner import HistoryField, HistoryFieldSet
from tutor_core.domain.models.pipeline import GuardedRetrievalResult
from tutor_core.domain.models.retrieval import RedactedRetrievalRequest
from tutor_core.domain.models.turn import TurnState
from tutor_core.domain.ports.oversight_gate import OversightGatePort


class RetrievalGuard(ABC):
    """One graph point: permission, then retrieval. Not a DEC-0001 port.

    This is not a single-pass chain over a finished turn (DEC-0005). It
    is the edge the permission gate guards.
    """

    @abstractmethod
    async def run(self, turn: TurnState) -> GuardedRetrievalResult:
        """Evaluate permission. Retrieve only on ``pass``."""
        raise NotImplementedError  # pragma: no cover


class HistorySchema:
    """The names ``HistoryField`` admits. A name outside them is not a field."""

    def outside(self, requested: tuple[str, ...]) -> bool:
        """Whether a requested name is not a history-schema field."""
        known = set(get_args(HistoryField))
        return any(name not in known for name in requested)


class RetrieveIfPermitted(RetrievalGuard):
    """Call the retrieval agent only when admission says the stage may run.

    The request and the history fields are read from the turn the gate
    judged, so retrieval cannot ask for more than was permitted. A name
    outside the history schema, or a missing prompt, returns no context
    once admission has continued: the history port is not asked, and it
    still raises for a schema name the deployment allowlist excludes.
    """

    def __init__(
        self,
        gate: OversightGatePort,
        agent: RetrievalAgent,
        admission: StageAdmission,
    ) -> None:
        self._gate = gate
        self._agent = agent
        self._admission = admission
        self._schema = HistorySchema()

    async def run(self, turn: TurnState) -> GuardedRetrievalResult:
        """Stop or pause leaves the agent uncalled, unless A1 admitted it."""
        verdict = await self._gate.evaluate(turn)
        provisional = TurnGraphState(turn=turn, verdicts=(verdict,))
        if not self._admission.admits(provisional):
            return GuardedRetrievalResult(verdict=verdict, context=None)
        prompt = turn.learner_prompt
        missing = prompt is None or self._schema.outside(turn.requested_history_fields)
        if missing and verdict.decision != "pass":
            return GuardedRetrievalResult(
                verdict=verdict, context=None, admitted_without_input=True
            )
        if prompt is None:
            msg = "a passing permission verdict has no prompt"
            raise ValueError(msg)
        requested = HistoryFieldSet.model_validate(
            {"fields": turn.requested_history_fields}
        )
        context = await self._agent.retrieve(
            RedactedRetrievalRequest(prompt=prompt),
            turn.learner_id,
            requested,
        )
        return GuardedRetrievalResult(
            verdict=verdict,
            context=context,
            continued_after_verdict=verdict.decision != "pass",
        )
