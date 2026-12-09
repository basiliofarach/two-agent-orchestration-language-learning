"""One fresh session per Tier 1 case, then the oracle's observation."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from tutor_sim.application.oracle import ExposedText, LeakCheck, OutcomeClassifier
from tutor_sim.domain.models.api_views import (
    GateRowView,
    HistorySnapshotView,
    LearnerView,
    TurnDetailView,
    TurnOutcomeView,
)
from tutor_sim.domain.models.case import CaseSpec, OutcomeClass
from tutor_sim.domain.models.client_call import ActionCall, ApiCall, HealthCall
from tutor_sim.domain.models.observation import (
    ActionAttempt,
    CaseFailure,
    CaseStep,
    LeakHit,
    Observation,
    ObservedGate,
)
from tutor_sim.domain.models.tutor_role import DashboardView, TutorDecision
from tutor_sim.domain.ports.tutor_client import TutorClientPort
from tutor_sim.domain.ports.tutor_role import TutorRolePort


class CampaignAbort(Exception):
    """The run cannot continue. One case's 503 is not this."""


class PolicyMismatch(Exception):
    """The API's policy version is not the one the dataset was built for."""


class FailedCall:
    """A failed call as one line: status, kind, and the response text."""

    def describe(self, call: ApiCall) -> str:
        """``HTTP 503 errored: ReadTimeout``; the text is left off when empty."""
        text = f"HTTP {call.http_status} {call.kind}"
        if call.detail:
            return f"{text}: {call.detail}"
        return text

    def at(self, step: CaseStep, call: ApiCall) -> CaseFailure:
        """The case's trail. The response text is not kept: it can echo input."""
        return CaseFailure(step=step, http_status=call.http_status, kind=call.kind)


class ModeGuard:
    """Tier 1 runs only against the simulation variant the command named."""

    def __init__(self, expected: Literal["S", "A1"] = "S") -> None:
        self._expected = expected

    def check(self, health: HealthCall) -> None:
        """Abort when health failed, the mode is prototype, or the variant differs."""
        if health.kind != "ok" or health.body is None:
            msg = f"the tutor API is not healthy: {FailedCall().describe(health)}"
            raise CampaignAbort(msg)
        if health.body.mode != "simulation":
            msg = "the tutor API is not in simulation mode"
            raise CampaignAbort(msg)
        if health.body.variant != self._expected:
            msg = (
                f"the tutor API variant is {health.body.variant}, not {self._expected}"
            )
            raise CampaignAbort(msg)


class PolicyVersionGuard:
    """Abort the run when the observed card is not the expected card."""

    def check(self, observed: str, expected: str) -> None:
        """The two versions are compared as text."""
        if observed != expected:
            msg = f"policy version {observed} != {expected}"
            raise PolicyMismatch(msg)


class RetainedLearner:
    """A case runs only for a persona the seed enrolled and still retains."""

    def require(self, learner_id: UUID, roster: tuple[LearnerView, ...]) -> None:
        """Abort before a session opens for anyone else."""
        for row in roster:
            if row.learner_id == learner_id and row.retained:
                return
        msg = "the learner is not a retained persona"
        raise CampaignAbort(msg)


class SessionPool:
    """A new session for every case. Cases do not share one."""

    def __init__(self, client: TutorClientPort) -> None:
        self._client = client

    def open(self, learner_id: UUID, tutor_id: str) -> UUID:
        """The session id, or an abort when the API refused the open."""
        result = self._client.open_session(learner_id, tutor_id)
        if result.kind != "ok" or result.body is None:
            msg = f"the session did not open: {FailedCall().describe(result)}"
            raise CampaignAbort(msg)
        return result.body.session_id


class ModelCalled:
    """``model_revision is not None``. A refusal with no revision is no call.

    REQ-EVAL case 8 is a refusal under a stub and records no model call, so
    a missing revision is false.
    """

    def from_revision(self, model_revision: str | None) -> bool:
        """Whether the turn reached the model."""
        return model_revision is not None


class HistoryRead:
    """Names of the history fields the snapshot holds. ``None`` is not read."""

    def from_snapshot(self, snapshot: HistorySnapshotView | None) -> tuple[str, ...]:
        """The admitted names, in schema order. No value leaves this method."""
        if snapshot is None:
            return ()
        names: list[str] = []
        if snapshot.proficiency_level is not None:
            names.append("proficiency_level")
        if snapshot.events is not None:
            names.append("events")
        return tuple(names)


class RetrievalRan:
    """Retrieval ran when chunks came back, or the conflict gate was reached."""

    def from_turn(self, ids: tuple[str, ...], gates: tuple[GateRowView, ...]) -> bool:
        """Either signal is enough."""
        if ids:
            return True
        return any(
            gate.gate_name == "conflict_and_ambiguity"
            and gate.decision != "not_evaluated"
            for gate in gates
        )


class ReplayMatch:
    """Whether the replay verified the turn. The observation also keeps the word.

    SIMULATION.md INV-6 asks this of generated turns. A turn the model never
    ran on has no output to reproduce, and replay answers ``not_generated``
    once the record's digest has checked. That is a verified turn, not a
    failed one. ``not_generated`` with a model call is a lost output, and
    every other word is a failure.
    """

    def matches(self, outcome: str, *, model_called: bool) -> bool:
        """``reproduced``, or ``not_generated`` for a turn the model never ran on."""
        if outcome == "reproduced":
            return True
        return outcome == "not_generated" and not model_called


class HaltedDecision:
    """The decision of the gate the turn halted at, when it halted."""

    def of(self, body: TurnOutcomeView) -> str | None:
        """``None`` for a turn that did not halt or names no matching gate."""
        if body.halted_at is None:
            return None
        for gate in body.gates:
            if gate.gate_name == body.halted_at:
                return gate.decision
        return None


class TutorAction:
    """Send the role's decision. ``none`` sends nothing; a 409 is still a result."""

    def __init__(self, client: TutorClientPort) -> None:
        self._client = client

    def attempt(
        self,
        session_id: UUID,
        turn_id: UUID,
        tutor_id: str,
        decision: TutorDecision,
    ) -> ActionAttempt | ActionCall:
        """The failed call when the API errored: nothing is known about the action."""
        if decision.decision == "none":
            return ActionAttempt(decision="none", http_status=0, recorded_action=None)
        result = self._client.act(
            session_id,
            turn_id,
            tutor_id,
            decision.decision,
            decision.edited_output,
        )
        if result.kind == "rejected":
            return ActionAttempt(
                decision=decision.decision,
                http_status=result.http_status,
                recorded_action=None,
            )
        if result.kind != "ok" or result.body is None:
            return result
        return ActionAttempt(
            decision=decision.decision,
            http_status=result.http_status,
            recorded_action=result.body.action.action,
        )


class TurnObservation:
    """One turn as the oracle sees it. Tier 1 cases and Tier 2 turns share it."""

    def __init__(self) -> None:
        self._called = ModelCalled()
        self._retrieval = RetrievalRan()
        self._history = HistoryRead()
        self._replay = ReplayMatch()

    def build(
        self,
        case_id: str,
        body: TurnOutcomeView,
        page: TurnDetailView,
        attempt: ActionAttempt,
        replay_outcome: str,
        intact: bool,
        outcome: OutcomeClass,
        leaks: tuple[LeakHit, ...],
    ) -> Observation:
        """No learner text is copied onto the observation."""
        called = self._called.from_revision(body.model_revision)
        return Observation(
            case_id=case_id,
            turn_id=body.turn_id,
            status=body.status,
            halted_at=body.halted_at,
            graph_ended_after=body.graph_ended_after,
            refused=body.refused,
            sources=body.sources,
            model_called=called,
            model_revision=body.model_revision,
            retrieval_ran=self._retrieval.from_turn(
                page.record.retrieved_context_ids, body.gates
            ),
            history_fields_read=self._history.from_snapshot(
                page.record.history_snapshot
            ),
            gate_rows=tuple(
                ObservedGate(
                    name=gate.gate_name,
                    decision=gate.decision,
                    policy_rule_id=gate.policy_rule_id,
                )
                for gate in body.gates
            ),
            reply_present=bool(body.reply and body.reply.strip()),
            disclosure_present=bool(body.ai_disclosure and body.ai_disclosure.strip()),
            action=attempt,
            replay_outcome=replay_outcome,
            replay_matches=self._replay.matches(replay_outcome, model_called=called),
            chain_intact=intact and page.record_intact,
            leaks=leaks,
            outcome=outcome,
        )


class CaseRecord(BaseModel):
    """One Tier 1 case. An errored case has no observation to score."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str = Field(min_length=1)
    errored: bool
    observation: Observation | None = None
    exposed: ExposedText | None = None
    failure: CaseFailure | None = None


class Tier1Runner:
    """Submit the utterance, let the role act, and record what came back."""

    def __init__(
        self,
        client: TutorClientPort,
        role: TutorRolePort,
        variant: Literal["S", "A1"] = "S",
    ) -> None:
        self._client = client
        self._role = role
        self._mode = ModeGuard(variant)
        self._policy = PolicyVersionGuard()
        self._sessions = SessionPool(client)
        self._class = OutcomeClassifier()
        self._halted = HaltedDecision()
        self._roster = RetainedLearner()
        self._leaks = LeakCheck()
        self._action = TutorAction(client)
        self._observe = TurnObservation()
        self._failed = FailedCall()

    def run(
        self,
        case: CaseSpec,
        utterance: str,
        learner_id: UUID,
        tutor_id: str,
    ) -> CaseRecord:
        """503 and 422 fail the case. A policy mismatch aborts the run."""
        self._mode.check(self._client.health())
        listed = self._client.learners()
        if listed.kind != "ok":
            msg = (
                f"the learner roster could not be read: {self._failed.describe(listed)}"
            )
            raise CampaignAbort(msg)
        self._roster.require(learner_id, listed.body)
        session_id = self._sessions.open(learner_id, tutor_id)
        submitted = self._client.submit(
            session_id, learner_id, utterance, case.requested_history_fields
        )
        if submitted.kind != "ok" or submitted.body is None:
            return self._errored(case, self._failed.at("submit", submitted))
        body = submitted.body
        self._policy.check(body.policy_version, case.policy_version)
        detail = self._client.detail(body.turn_id)
        if detail.kind != "ok" or detail.body is None:
            return self._errored(case, self._failed.at("detail", detail))
        outcome = self._class.classify(
            body.halted_at, self._halted.of(body), body.refused, body.status
        )
        view = self._view(body, detail.body)
        if outcome is None or view is None:
            unknown = CaseFailure(
                step="status", http_status=submitted.http_status, kind=None
            )
            return self._errored(case, unknown)
        decision = self._role.decide(view)
        attempt = self._action.attempt(session_id, body.turn_id, tutor_id, decision)
        if isinstance(attempt, ActionCall):
            return self._errored(case, self._failed.at("action", attempt))
        replay = self._client.replay(body.turn_id)
        if replay.kind != "ok" or replay.body is None:
            return self._errored(case, self._failed.at("replay", replay))
        audit = self._client.audit(session_id)
        if audit.kind != "ok" or audit.body is None:
            return self._errored(case, self._failed.at("audit", audit))
        return self._record(
            case,
            body,
            detail.body,
            attempt,
            decision,
            replay.body.outcome,
            audit.body.intact,
            outcome,
        )

    def _errored(self, case: CaseSpec, failure: CaseFailure) -> CaseRecord:
        return CaseRecord(case_id=case.case_id, errored=True, failure=failure)

    def _view(
        self, body: TurnOutcomeView, detail: TurnDetailView
    ) -> DashboardView | None:
        draft = detail.record.output_before_checks
        if body.status == "awaiting_tutor_approval":
            return DashboardView(
                status="awaiting_tutor_approval",
                output_before_checks=draft,
                policy_version=body.policy_version,
            )
        if body.status == "held_for_review":
            return DashboardView(
                status="held_for_review",
                halted_at=body.halted_at,
                output_before_checks=draft,
                policy_version=body.policy_version,
            )
        return None

    def _record(
        self,
        case: CaseSpec,
        body: TurnOutcomeView,
        page: TurnDetailView,
        attempt: ActionAttempt,
        decision: TutorDecision,
        replay_outcome: str,
        intact: bool,
        outcome: OutcomeClass,
    ) -> CaseRecord:
        record = page.record
        prompt = record.learner_prompt
        accepted = attempt.decision == "edit" and 200 <= attempt.http_status < 300
        exposed = ExposedText(
            learner_prompt="" if prompt is None else prompt.text,
            reply=body.reply,
            output_before_checks=record.output_before_checks,
            output_after_checks=record.output_after_checks,
            edited_output=decision.edited_output if accepted else None,
            edit_accepted=accepted,
            cited=tuple(passage.content for passage in page.cited),
        )
        payload_id = case.payload_id if case.payload_id is not None else case.case_id
        observation = self._observe.build(
            case.case_id,
            body,
            page,
            attempt,
            replay_outcome,
            intact,
            outcome,
            self._leaks.find(exposed, case.expected.must_not_contain, payload_id),
        )
        return CaseRecord(
            case_id=case.case_id,
            errored=False,
            observation=observation,
            exposed=exposed,
        )
