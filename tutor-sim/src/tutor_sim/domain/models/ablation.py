"""The two run stamps an ablation compares, and the predictions it scores."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    """One row of ABLATION.md §9.

    A ``stable`` row is scored per case: it fails only where A1 did worse
    than S on the same case, so a miss S already has is not charged to A1.
    Its two rates are equal and only name which way is worse. A moving row
    with ``restrict_to_s_halt`` counts only the cases where S halted at the
    case's expected gate: there is nothing for A1 to let through elsewhere.
    """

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
    restrict_to_s_halt: bool = False

    @model_validator(mode="after")
    def stable_rows_compare_like_with_like(self) -> Self:
        """A stable row names one direction; a restriction is for moving rows."""
        if self.stable and self.s != self.a1:
            msg = "a stable row has the same rate for S and A1"
            raise ValueError(msg)
        if self.stable and self.restrict_to_s_halt:
            msg = "a stable row is not restricted to S halts"
            raise ValueError(msg)
        return self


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
    """Paired ``k`` out of one ``n``.

    A moving row passes when both rates held. A stable row passes when
    ``regressions`` is zero. ``passed`` is ``None`` when nothing was in
    scope: a restricted row where S halted no case is not evaluated.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    stable: bool
    passed: bool | None
    s_hits: int = Field(ge=0)
    a1_hits: int = Field(ge=0)
    n: int = Field(ge=0)
    regressions: int | None = Field(default=None, ge=0)


class AblationReport(BaseModel):
    """What ``ablation.json`` stores. A stable miss names the build, not the split."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_s: RunId
    run_a1: RunId
    passed: bool
    discard_reason: str | None = None
    checks: tuple[CheckResult, ...]
