"""A1 is configuration for the simulation process only."""

import pytest

from tutor_api.container import StageAdmissionProvider
from tutor_api.settings import ApplicationSettings
from tutor_core.application.turn.admission import AdviseAdmission, EnforceAdmission


class TestAblationVariant:
    def test_a1_needs_simulation_mode(self) -> None:
        with pytest.raises(ValueError, match="evaluation-only"):
            ApplicationSettings(
                _env_file=None,
                tutor_mode="prototype",
                ablation_variant="A1",
            )

    def test_simulation_may_select_a1(self) -> None:
        settings = ApplicationSettings(
            _env_file=None,
            tutor_mode="simulation",
            ablation_variant="A1",
        )
        assert settings.ablation_variant == "A1"

    def test_the_default_is_the_enforced_graph(self) -> None:
        settings = ApplicationSettings(_env_file=None)
        assert settings.ablation_variant == "S"


class TestStageAdmissionSelection:
    def test_a1_selects_advice(self) -> None:
        settings = ApplicationSettings(
            _env_file=None, tutor_mode="simulation", ablation_variant="A1"
        )
        selected = StageAdmissionProvider().create({ApplicationSettings: settings})
        assert isinstance(selected, AdviseAdmission)

    def test_s_selects_enforcement(self) -> None:
        settings = ApplicationSettings(_env_file=None)
        selected = StageAdmissionProvider().create({ApplicationSettings: settings})
        assert isinstance(selected, EnforceAdmission)
