"""Whether a stage runs after the verdict it just received (DEC-0017)."""

from abc import ABC, abstractmethod

from tutor_core.application.turn.state import TurnGraphState


class StageAdmission(ABC):
    """One answer: may the next stage run. Not a DEC-0001 port.

    S and A1 share the guards and the graph. This collaborator is the
    only difference between them (DEC-0017).
    """

    @abstractmethod
    def admits(self, state: TurnGraphState) -> bool:
        """Whether the stage that just judged ``state`` may continue."""
        raise NotImplementedError  # pragma: no cover


class EnforceAdmission(StageAdmission):
    """Today's rule. A non-pass verdict ends the stage."""

    def admits(self, state: TurnGraphState) -> bool:
        """A pass continues. A pause or a stop does not."""
        return not state.halted()


class AdviseAdmission(StageAdmission):
    """Evaluation-only. The verdict is logged and the stage continues."""

    def admits(self, state: TurnGraphState) -> bool:
        """Continue. The gates still return the verdict they returned."""
        return True
