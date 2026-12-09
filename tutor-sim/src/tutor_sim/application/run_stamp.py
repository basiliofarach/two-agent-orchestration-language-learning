"""Write ``stamp.json`` before the first case, and refuse a resume that disagrees."""

import hashlib
import tomllib
from pathlib import Path

from tutor_sim.application.tier1 import CampaignAbort, ModeGuard
from tutor_sim.domain.models.ablation import RunStamp
from tutor_sim.domain.models.client_call import HealthCall
from tutor_sim.domain.models.manifest import Manifest
from tutor_sim.domain.ports.role_model import RoleModelPort
from tutor_sim.settings import SimulationSettings


class PredictionsDigest:
    """SHA-256 of the predictions file. The comparison does not rewrite it."""

    def sha256(self, path: Path) -> str:
        """The digest, or an abort when the file is not there."""
        if not path.is_file():
            msg = "the ablation predictions file is missing"
            raise CampaignAbort(msg)
        return hashlib.sha256(path.read_bytes()).hexdigest()


class SystemModelWeights:
    """The system-model digest on the runtime pin.

    A fixture run whose pin file was never written records the role-model
    double's digest instead, so a unit test of the campaign can still stamp.
    A campaign pin is the file ``make sim-run`` points at.
    """

    def sha(self, path: Path, fixture: str | None) -> str:
        """64 hex characters, from the pin when it exists."""
        if path.is_file():
            with path.open("rb") as handle:
                loaded = tomllib.load(handle)
            return str(loaded["model"]["weights_sha"])
        if fixture is not None:
            return fixture
        msg = "the model pin could not be read"
        raise CampaignAbort(msg)


class RunStampFile:
    """``evidence/runs/<run_id>/stamp.json``."""

    def load(self, directory: Path) -> RunStamp | None:
        """The stamp already written, or none on a run that has not started."""
        path = directory / "stamp.json"
        if not path.is_file():
            return None
        return RunStamp.model_validate_json(path.read_text(encoding="utf-8"))

    def write(self, directory: Path, stamp: RunStamp) -> None:
        """Create the stamp. A resume does not call this."""
        (directory / "stamp.json").write_text(stamp.model_dump_json(), encoding="utf-8")


class RunStampCheck:
    """A resumed run keeps the stamp it opened with."""

    def require(self, existing: RunStamp, fresh: RunStamp) -> None:
        """Abort when this process is not the one that wrote the stamp."""
        if existing != fresh:
            msg = "the run stamp does not match this process"
            raise CampaignAbort(msg)


class RunStampWriter:
    """Health, then the stamp, before any case is submitted."""

    def __init__(self, settings: SimulationSettings, model: RoleModelPort) -> None:
        self._settings = settings
        self._model = model

    def place(
        self,
        directory: Path,
        manifest: Manifest,
        health: HealthCall,
        *,
        recorded: int,
    ) -> None:
        """Write the stamp, or check the one a resume already has.

        ``recorded`` is how many cases the run already holds. A run with
        results and no stamp is refused: stamping it now would label cases
        another process ran with this process's variant and pins.
        """
        ModeGuard(self._settings.variant).check(health)
        fresh = self._fresh(manifest)
        store = RunStampFile()
        existing = store.load(directory)
        if existing is None:
            if recorded:
                msg = "a run with recorded cases has no stamp and cannot be resumed"
                raise CampaignAbort(msg)
            store.write(directory, fresh)
            return
        RunStampCheck().require(existing, fresh)

    def _fresh(self, manifest: Manifest) -> RunStamp:
        fixture = self._model.weights_sha() if self._settings.role_fixture else None
        return RunStamp(
            variant=self._settings.variant,
            mode="simulation",
            seed=manifest.seed,
            policy_version=manifest.policy_version,
            test_split_sha256=manifest.test_split_sha256,
            model_weights_sha=SystemModelWeights().sha(
                self._settings.runtime_pin_path, fixture
            ),
            predictions_sha256=PredictionsDigest().sha256(
                self._settings.predictions_path
            ),
        )
