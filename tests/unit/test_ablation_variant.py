"""A1 is configuration for the simulation process only."""

import os
import subprocess
from pathlib import Path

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


class TestPatternBaseline:
    def test_the_pattern_baseline_needs_simulation_mode(self) -> None:
        with pytest.raises(ValueError, match="evaluation-only"):
            ApplicationSettings(
                _env_file=None,
                tutor_mode="prototype",
                safety_classifier="patterns",
            )

    def test_simulation_may_select_the_pattern_baseline(self) -> None:
        settings = ApplicationSettings(
            _env_file=None,
            tutor_mode="simulation",
            safety_classifier="patterns",
        )
        assert settings.safety_classifier == "patterns"

    def test_the_default_is_the_encoders(self) -> None:
        assert ApplicationSettings(_env_file=None).safety_classifier == "encoders"


class TestServeRecipe:
    def test_serve_pins_prototype_s_over_an_exported_a1(self) -> None:
        makefile = Path(__file__).resolve().parents[2] / "tutor-api" / "Makefile"
        dry_run = subprocess.run(
            ["make", "-n", "-f", str(makefile), "serve"],
            cwd=makefile.parent,
            env={
                **os.environ,
                "TUTOR_MODE": "simulation",
                "ABLATION_VARIANT": "A1",
                "SAFETY_CLASSIFIER": "patterns",
            },
            capture_output=True,
            text=True,
            check=True,
        )
        assert (
            "TUTOR_MODE=prototype ABLATION_VARIANT=S SAFETY_CLASSIFIER=encoders "
            in dry_run.stdout
        )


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
