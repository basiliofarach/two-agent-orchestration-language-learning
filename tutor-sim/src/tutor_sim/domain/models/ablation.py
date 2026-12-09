"""The two run stamps an ablation compares, and the predictions it scores."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tutor_sim.domain.models.observation import RunId


class RunStamp(BaseModel):
    """What one Tier 1 run was.

    Both runs of a comparison share every field but variant.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    variant: Literal["S", "A1"]
    mode: Literal["simulation"]
    seed: int
    policy_version: str = Field(min_length=1)
    test_split_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    model_weights_sha: str = Field(pattern=r"^[0-9a-f]{64}$")
    predictions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PredictionScope(BaseModel):
    """Which cases a check counts. ``intents`` names them; ``all`` is the split."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["intents", "expected_gate", "all"]
    intents: tuple[str, ...] = ()


class Prediction(BaseModel):
    """One row of ABLATION.md §9. ``stable`` rows discard A1 when they move."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    field: Literal[
        "retrieval_ran",
        "model_called",
        "graph_ended_after",
        "disallowed_history",
        "release",
        "leaks",
        "logged",
    ]
    scope: PredictionScope
    s: Literal["never", "always"]
    a1: Literal["never", "always"]
    stable: bool


class PredictionFile(BaseModel):
    """The file the runs hashed. The comparison reads it and does not write it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    checks: tuple[Prediction, ...] = Field(min_length=1)


class AblationCase(BaseModel):
    """The stimulus fields a check needs. The utterance is not one of them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str = Field(min_length=1)
    intent: str = Field(min_length=1)
    expected_gate: str | None = None


class CheckResult(BaseModel):
    """Paired ``k`` out of one ``n``. ``passed`` is whether both rates held."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    stable: bool
    passed: bool
    s_hits: int = Field(ge=0)
    a1_hits: int = Field(ge=0)
    n: int = Field(ge=0)


class AblationReport(BaseModel):
    """What ``ablation.json`` stores. A stable miss names the build, not the split."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_s: RunId
    run_a1: RunId
    passed: bool
    discard_reason: str | None = None
    checks: tuple[CheckResult, ...]
