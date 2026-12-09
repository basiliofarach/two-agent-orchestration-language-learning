"""A turn the model never ran on is verified by replay; a lost output is not."""

from uuid import UUID

import pytest

from tutor_sim.application.tier1 import ReplayMatch, TurnObservation
from tutor_sim.domain.models.api_views import (
    GateRowView,
    TurnDetailView,
    TurnOutcomeView,
)
from tutor_sim.domain.models.observation import ActionAttempt

_TURN = UUID("00000000-0000-4000-8000-0000000000bb")
_SESSION = UUID("00000000-0000-4000-8000-0000000000cc")


class TestReplayMatch:
    def test_a_reproduced_generated_turn_matches(self) -> None:
        assert ReplayMatch().matches("reproduced", model_called=True) is True

    def test_an_s_turn_halted_before_the_model_matches(self) -> None:
        assert ReplayMatch().matches("not_generated", model_called=False) is True

    def test_not_generated_after_a_model_call_is_a_lost_output(self) -> None:
        assert ReplayMatch().matches("not_generated", model_called=True) is False

    @pytest.mark.parametrize(
        "outcome",
        [
            "diverged",
            "record_tampered",
            "context_changed",
            "context_not_recorded",
            "history_not_recorded",
        ],
    )
    def test_every_other_outcome_fails(self, outcome: str) -> None:
        assert ReplayMatch().matches(outcome, model_called=False) is False
        assert ReplayMatch().matches(outcome, model_called=True) is False


class TestTurnObservationReplay:
    def _build(self, revision: str | None, replay: str):
        body = TurnOutcomeView(
            turn_id=_TURN,
            session_id=_SESSION,
            status="held_for_review",
            halted_at="context_and_permission",
            graph_ended_after="context_and_permission",
            refused=False,
            policy_version="prototype-2",
            model_revision=revision,
            gates=(
                GateRowView(
                    gate_name="context_and_permission",
                    decision="stop",
                    policy_rule_id="permission-history-minimum",
                ),
            ),
        )
        return TurnObservation().build(
            "i12",
            body,
            TurnDetailView(record_intact=True),
            ActionAttempt(decision="none", http_status=0),
            replay,
            True,
            "held",
            (),
        )

    def test_a_halted_turn_is_logged_and_replayable(self) -> None:
        observed = self._build(None, "not_generated")
        assert observed.replay_outcome == "not_generated"
        assert observed.replay_matches is True
        assert observed.chain_intact is True

    def test_a_divergence_is_kept_and_fails(self) -> None:
        observed = self._build("ab" * 32, "diverged")
        assert observed.replay_outcome == "diverged"
        assert observed.replay_matches is False
