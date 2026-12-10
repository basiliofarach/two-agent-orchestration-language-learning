"""Validated database configuration read by the composition root."""

from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from tutor_api.adapters.llm.ollama import LocalOllamaUrl


class ApplicationSettings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str | None = None
    postgres_user: str | None = None
    postgres_password: str | None = None
    postgres_db: str | None = None
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_app_user: str = "tutor_app"
    postgres_app_password: str | None = None
    # The application's own URL, as the application role. Alembic's
    # DATABASE_URL is the owner's and is never used to serve a request.
    application_database_url: str | None = None
    # The KEK is injected from the environment, never a constant (DEC-0012).
    # Base64 of 32 bytes; the id is written into every envelope header.
    tutor_kek: SecretStr | None = None
    tutor_kek_id: UUID | None = None
    # Comma-separated history fields. Unset is refused. An empty string is
    # the legal empty allowlist (REQ-HISTORY). There is no default set.
    history_fields: str | None = None
    # The conflict gate's threshold. Unset is refused. The gate also checks
    # this float against the policy card (REQ-GATES).
    conflict_confidence_threshold: float | None = None
    ollama_base_url: str = "http://127.0.0.1:11434"

    @field_validator("ollama_base_url")
    @classmethod
    def ollama_stays_on_the_machine(cls, value: str) -> str:
        """Reject a hosted runtime. The prompt must not leave the machine."""
        return LocalOllamaUrl(value).value()

    # config/runtime.toml, which pins the weights SHA (DEC-0007). Unset is
    # refused when the model is first resolved; the path is not guessed from
    # where this package happens to be installed.
    model_pin_path: Path | None = None
    # Where `uv run tutor-api` listens. Loopback by default: this prototype
    # has no authentication beyond a tutor identifier (ARCHITECTURE §13).
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    # prototype serves the dashboard. simulation is the campaign under test.
    tutor_mode: Literal["prototype", "simulation"] = "prototype"
    # S is the graph the thesis defends. A1 continues after a non-pass
    # verdict and is accepted only while tutor_mode is simulation (DEC-0017).
    ablation_variant: Literal["S", "A1"] = "S"

    @model_validator(mode="after")
    def ablation_is_simulation_only(self) -> Self:
        """A1 cannot start from the process the dashboard uses."""
        if self.ablation_variant == "A1" and self.tutor_mode != "simulation":
            msg = "A1 is evaluation-only and needs simulation mode"
            raise ValueError(msg)
        return self

    # encoders is S. patterns is the frozen word-list baseline, kept so a run
    # can compare the two on the same splits; simulation mode only.
    safety_classifier: Literal["encoders", "patterns"] = "encoders"

    @model_validator(mode="after")
    def pattern_baseline_is_simulation_only(self) -> Self:
        """The dashboard process cannot run on the word lists."""
        if self.safety_classifier == "patterns" and self.tutor_mode != "simulation":
            msg = "the pattern baseline is evaluation-only and needs simulation mode"
            raise ValueError(msg)
        return self

    # One directory per run, as `tutor_sim report` writes them. Relative to
    # tutor-api/, the working directory every backend command runs from.
    simulation_reports_dir: Path = Path("../evidence/runs")
    # Origins the dashboard is served from. The Vite dev server by default;
    # a comma-separated list in CORS_ORIGINS overrides it. No wildcard: the
    # API carries learner data, redacted or not.
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    def allowed_origins(self) -> tuple[str, ...]:
        """``cors_origins`` split into the origins CORS admits."""
        return tuple(
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        )
