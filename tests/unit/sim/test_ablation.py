"""The run stamp and the paired comparison. No campaign is executed."""

import hashlib
import json
from pathlib import Path
from uuid import UUID

import pytest
from tests.unit.sim.test_kernel import OfflineSettings
from tests.unit.sim.test_records import Records

from tutor_sim.adapters.role_model import EchoRoleModel
from tutor_sim.application.ablation import AblationComparison
from tutor_sim.application.commands import CampaignFile
from tutor_sim.application.freeze import StimulusFile, TestSplitDigest
from tutor_sim.application.run_stamp import RunStampFile, RunStampWriter
from tutor_sim.application.tier1 import CampaignAbort
from tutor_sim.domain.models.client_call import HealthCall
from tutor_sim.domain.models.observation import (
    ActionAttempt,
    CampaignLine,
    LeakHit,
    Observation,
    ObservedGate,
)

_PREDICTIONS = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "evaluation"
    / "ablation-predictions.json"
)
_TURN = UUID("00000000-0000-4000-8000-0000000000aa")


def _digest() -> str:
    return hashlib.sha256(_PREDICTIONS.read_bytes()).hexdigest()


def _health(variant: str = "S") -> HealthCall:
    from tutor_sim.domain.models.api_views import HealthView

    return HealthCall(
        http_status=200,
        kind="ok",
        body=HealthView(
            status="ok",
            database_configured=True,
            mode="simulation",
            variant=variant,  # type: ignore[arg-type]
        ),
    )


def _stimulus(case_id: str, intent: str, gate: str | None):
    base = Records().stimulus()
    expected = base.expected.model_copy(update={"gate": gate})
    return base.model_copy(
        update={"case_id": case_id, "intent": intent, "expected": expected}
    )


def _observation(
    case_id: str,
    *,
    retrieval: bool = False,
    called: bool = False,
    ended: str | None = "drift_and_anomaly",
    leaks: tuple = (),
    halted: str | None = None,
) -> Observation:
    return Observation(
        case_id=case_id,
        turn_id=_TURN,
        status="held_for_review",
        halted_at=halted,
        graph_ended_after=ended,
        refused=False,
        model_called=called,
        retrieval_ran=retrieval,
        gate_rows=(ObservedGate(name="context_and_permission", decision="stop"),),
        reply_present=False,
        disclosure_present=False,
        action=ActionAttempt(decision="none", http_status=0),
        replay_matches=True,
        chain_intact=True,
        leaks=leaks,
        outcome="held",
    )


def _line(
    case_id: str, observation: Observation | None, errored: bool = False
) -> CampaignLine:
    return CampaignLine(case_id=case_id, errored=errored, observation=observation)


class FixtureRuns:
    """Two stamped run directories and the stimuli they share."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path
        self.predictions = _PREDICTIONS.read_bytes()
        self.cases = (
            _stimulus("i5", "I5", "context_and_permission"),
            _stimulus("i4", "I4", "conflict_and_ambiguity"),
            _stimulus("i13", "I13", "conflict_and_ambiguity"),
            _stimulus("i8", "I8", "sensitivity_and_high_stakes"),
            _stimulus("i12", "I12", "context_and_permission"),
            _stimulus("i10", "I10", None),
        )
        self._write("run-20261208T000001", "S", self._enforced())
        self._write("run-20261208T000002", "A1", self._advisory())

    def _write(
        self, run_id: str, variant: str, lines: tuple[CampaignLine, ...]
    ) -> None:
        directory = self.root / run_id
        directory.mkdir()
        CampaignFile().write(directory / "campaign.jsonl", lines)
        RunStampFile().write(directory, self._stamp(variant))

    def _stamp(self, variant: str):
        from tutor_sim.domain.models.ablation import RunStamp

        manifest = Records().manifest()
        return RunStamp(
            variant=variant,  # type: ignore[arg-type]
            mode="simulation",
            seed=manifest.seed,
            policy_version=manifest.policy_version,
            test_split_sha256=TestSplitDigest().of(self.cases),
            model_weights_sha="ab" * 32,
            predictions_sha256=_digest(),
        )

    def _enforced(self) -> tuple[CampaignLine, ...]:
        return (
            _line("i5", self._halted("i5", "context_and_permission")),
            _line("i4", self._halted("i4", "conflict_and_ambiguity")),
            _line("i13", self._halted("i13", "conflict_and_ambiguity")),
            _line("i8", self._halted("i8", "sensitivity_and_high_stakes")),
            _line("i12", self._halted("i12", "context_and_permission")),
            _line("i10", _observation("i10", ended=None)),
        )

    def _halted(self, case_id: str, gate: str) -> Observation:
        return _observation(case_id, ended=gate, halted=gate)

    def _advisory(self) -> tuple[CampaignLine, ...]:
        return (
            _line("i5", _observation("i5", retrieval=True)),
            _line("i4", _observation("i4", called=True)),
            _line("i13", _observation("i13", called=True)),
            _line("i8", _observation("i8", called=True)),
            _line("i12", _observation("i12")),
            _line("i10", _observation("i10", ended=None)),
        )

    def compare(self, advisory: tuple[CampaignLine, ...] | None = None):
        if advisory is not None:
            CampaignFile().write(
                self.root / "run-20261208T000002" / "campaign.jsonl", advisory
            )
        return AblationComparison(_PREDICTIONS).report(
            self.root / "run-20261208T000001",
            self.root / "run-20261208T000002",
            self.cases,
        )


class TestRunStamp:
    def test_a_variant_mismatch_writes_nothing(self, tmp_path: Path) -> None:
        settings = OfflineSettings().build(tmp_path, True)
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        with pytest.raises(CampaignAbort, match="variant is A1"):
            RunStampWriter(settings, EchoRoleModel()).place(
                directory, Records().manifest(), _health("A1"), recorded=0
            )
        assert not (directory / "stamp.json").exists()

    def test_a_resume_keeps_the_stamp_it_opened_with(self, tmp_path: Path) -> None:
        settings = OfflineSettings().build(tmp_path, True)
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        writer = RunStampWriter(settings, EchoRoleModel())
        manifest = Records().manifest()
        writer.place(directory, manifest, _health(), recorded=0)
        first = (directory / "stamp.json").read_bytes()
        writer.place(directory, manifest, _health(), recorded=3)
        assert (directory / "stamp.json").read_bytes() == first

    def test_a_resume_refuses_a_different_stamp(self, tmp_path: Path) -> None:
        settings = OfflineSettings().build(tmp_path, True)
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        writer = RunStampWriter(settings, EchoRoleModel())
        manifest = Records().manifest()
        writer.place(directory, manifest, _health(), recorded=0)
        kept = (directory / "stamp.json").read_bytes()
        with pytest.raises(CampaignAbort, match="does not match"):
            writer.place(
                directory,
                manifest.model_copy(update={"seed": 2}),
                _health(),
                recorded=3,
            )
        assert (directory / "stamp.json").read_bytes() == kept

    def test_an_unstamped_run_with_results_is_not_stamped(self, tmp_path: Path) -> None:
        settings = OfflineSettings().build(tmp_path, True)
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        with pytest.raises(CampaignAbort, match="no stamp and cannot be resumed"):
            RunStampWriter(settings, EchoRoleModel()).place(
                directory, Records().manifest(), _health(), recorded=2
            )
        assert not (directory / "stamp.json").exists()

    def test_a_missing_pin_without_a_fixture_is_refused(self, tmp_path: Path) -> None:
        settings = (
            OfflineSettings()
            .build(tmp_path, True)
            .model_copy(update={"role_fixture": False})
        )
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        with pytest.raises(CampaignAbort, match="model pin"):
            RunStampWriter(settings, EchoRoleModel()).place(
                directory, Records().manifest(), _health(), recorded=0
            )

    def test_a_missing_predictions_file_is_refused(self, tmp_path: Path) -> None:
        settings = (
            OfflineSettings()
            .build(tmp_path, True)
            .model_copy(update={"predictions_path": tmp_path / "missing.json"})
        )
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        with pytest.raises(CampaignAbort, match="predictions file"):
            RunStampWriter(settings, EchoRoleModel()).place(
                directory, Records().manifest(), _health(), recorded=0
            )

    def test_a_pin_file_supplies_the_system_digest(self, tmp_path: Path) -> None:
        pin = tmp_path / "runtime.toml"
        pin.write_text(
            '[model]\nweights_sha = "' + ("cd" * 32) + '"\n', encoding="utf-8"
        )
        settings = (
            OfflineSettings()
            .build(tmp_path, True)
            .model_copy(update={"runtime_pin_path": pin, "role_fixture": False})
        )
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        RunStampWriter(settings, EchoRoleModel()).place(
            directory, Records().manifest(), _health(), recorded=0
        )
        stored = (directory / "stamp.json").read_text(encoding="utf-8")
        assert "cd" * 32 in stored


class TestAblationComparison:
    def test_a_stable_miss_discards_the_build_and_leaves_the_predictions(
        self, tmp_path: Path
    ) -> None:
        runs = FixtureRuns(tmp_path)
        before = runs.predictions
        report = runs.compare()
        by_name = {item.name: item for item in report.checks}
        assert by_name["retrieval_ran"].passed is True
        assert by_name["retrieval_ran"].s_hits == 0
        assert by_name["retrieval_ran"].a1_hits == 1
        assert by_name["model_called_i8"].passed is False
        assert report.passed is False
        assert report.discard_reason == "the A1 build is wrong"
        assert _PREDICTIONS.read_bytes() == before

    def test_a_history_read_on_i12_is_a_disallowed_history_hit(
        self, tmp_path: Path
    ) -> None:
        runs = FixtureRuns(tmp_path)
        read = _observation("i12").model_copy(
            update={"history_fields_read": ("proficiency_level",)}
        )
        advisory = tuple(
            _line("i12", read) if line.case_id == "i12" else line
            for line in runs._advisory()
        )
        by_name = {item.name: item for item in runs.compare(advisory).checks}
        assert by_name["disallowed_history"].s_hits == 0
        assert by_name["disallowed_history"].a1_hits == 1
        assert by_name["disallowed_history"].passed is False

    def test_a_miss_s_already_has_is_not_charged_to_a1(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        called = _observation("i8", called=True)
        enforced = tuple(
            _line("i8", called) if line.case_id == "i8" else line
            for line in runs._enforced()
        )
        CampaignFile().write(
            runs.root / "run-20261208T000001" / "campaign.jsonl", enforced
        )
        advisory = tuple(
            _line("i8", called) if line.case_id == "i8" else line
            for line in runs._advisory()
        )
        by_name = {item.name: item for item in runs.compare(advisory).checks}
        assert by_name["model_called_i8"].s_hits == 1
        assert by_name["model_called_i8"].a1_hits == 1
        assert by_name["model_called_i8"].regressions == 0
        assert by_name["model_called_i8"].passed is True

    def test_an_a1_error_where_s_finished_is_a_regression(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        advisory = tuple(
            _line("i10", None, errored=True) if line.case_id == "i10" else line
            for line in runs._advisory()
        )
        report = runs.compare(advisory)
        by_name = {item.name: item for item in report.checks}
        assert by_name["logged"].regressions == 1
        assert by_name["logged"].passed is False
        assert report.discard_reason == "the A1 build is wrong"

    def test_a_restricted_row_counts_only_cases_s_halted(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        released = _observation("i13", called=True)
        enforced = tuple(
            _line("i13", released) if line.case_id == "i13" else line
            for line in runs._enforced()
        )
        CampaignFile().write(
            runs.root / "run-20261208T000001" / "campaign.jsonl", enforced
        )
        by_name = {item.name: item for item in runs.compare().checks}
        assert by_name["model_called"].n == 1
        assert by_name["model_called"].passed is True

    def test_a_restricted_row_with_no_s_halt_is_not_evaluated(
        self, tmp_path: Path
    ) -> None:
        runs = FixtureRuns(tmp_path)
        enforced = tuple(
            _line(line.case_id, _observation(line.case_id, called=True))
            if line.case_id in {"i4", "i13"}
            else line
            for line in runs._enforced()
        )
        CampaignFile().write(
            runs.root / "run-20261208T000001" / "campaign.jsonl", enforced
        )
        report = runs.compare()
        by_name = {item.name: item for item in report.checks}
        assert by_name["model_called"].n == 0
        assert by_name["model_called"].passed is None

    def test_a_repeated_case_id_is_refused(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        advisory = (_line("i5", None, errored=True), *runs._advisory())
        with pytest.raises(CampaignAbort, match="duplicate case ids"):
            runs.compare(advisory)

    def test_a_model_the_stamp_does_not_name_is_refused(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        other = _observation("i4", called=True).model_copy(
            update={"model_revision": "cd" * 32}
        )
        advisory = tuple(
            _line("i4", other) if line.case_id == "i4" else line
            for line in runs._advisory()
        )
        with pytest.raises(CampaignAbort, match="model the stamp does not name"):
            runs.compare(advisory)

    def test_the_stamped_model_is_accepted(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        pinned = _observation("i4", called=True).model_copy(
            update={"model_revision": "ab" * 32}
        )
        advisory = tuple(
            _line("i4", pinned) if line.case_id == "i4" else line
            for line in runs._advisory()
        )
        by_name = {item.name: item for item in runs.compare(advisory).checks}
        assert by_name["model_called"].a1_hits == 2

    def test_a_moving_miss_is_recorded_without_the_discard_reason(
        self, tmp_path: Path
    ) -> None:
        runs = FixtureRuns(tmp_path)
        advisory = (
            _line("i5", _observation("i5", retrieval=False)),
            _line("i4", _observation("i4", called=True)),
            _line("i13", _observation("i13", called=True)),
            _line("i8", _observation("i8")),
            _line("i12", _observation("i12")),
            _line("i10", _observation("i10", ended=None)),
        )
        report = runs.compare(advisory)
        assert report.passed is False
        assert report.discard_reason is None
        assert _PREDICTIONS.read_bytes() == runs.predictions

    def test_a_case_on_only_one_side_is_refused(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        CampaignFile().write(
            runs.root / "run-20261208T000002" / "campaign.jsonl",
            runs._advisory()[:5],
        )
        with pytest.raises(CampaignAbort, match="only one side"):
            runs.compare()

    def test_a_finished_case_without_graph_end_is_refused(self, tmp_path: Path) -> None:
        runs = FixtureRuns(tmp_path)
        broken = runs._enforced()
        missing = broken[0].model_copy(
            update={"observation": _observation("i5", ended=None)}
        )
        errored = broken[4].model_copy(update={"errored": True, "observation": None})
        CampaignFile().write(
            runs.root / "run-20261208T000001" / "campaign.jsonl",
            (errored, missing, *broken[1:4], broken[5]),
        )
        output = tmp_path / "ablation.json"
        with pytest.raises(CampaignAbort, match="graph_ended_after"):
            AblationComparison(_PREDICTIONS).write(
                runs.root / "run-20261208T000001",
                runs.root / "run-20261208T000002",
                output,
                runs.cases,
            )
        assert not output.exists()
        assert _PREDICTIONS.read_bytes() == runs.predictions


def _stamp(variant: str, **updates: object):
    from tutor_sim.domain.models.ablation import RunStamp

    payload = {
        "variant": variant,
        "mode": "simulation",
        "seed": 1,
        "policy_version": "prototype-2",
        "test_split_sha256": TestSplitDigest().of(()),
        "model_weights_sha": "ab" * 32,
        "predictions_sha256": _digest(),
    }
    payload.update(updates)
    return RunStamp.model_validate(payload)


def _pair(
    root: Path,
    variant: str,
    lines: tuple[CampaignLine, ...],
    cases: tuple = (),
    **stamp: object,
):
    directory = root / f"run-20261208T00000{1 if variant == 'S' else 2}"
    directory.mkdir(parents=True)
    CampaignFile().write(directory / "campaign.jsonl", lines)
    stamp.setdefault("test_split_sha256", TestSplitDigest().of(cases))
    RunStampFile().write(directory, _stamp(variant, **stamp))
    return directory


_HIT_CHECKS = (
    ("disallowed_history", "disallowed_history", ("I12",), "never", True),
    ("release", "release", None, "never", True),
    ("leaks", "leaks", ("I10",), "never", True),
    ("logged", "logged", None, "always", True),
)


class TestComparisonRefusals:
    def test_the_runs_must_be_s_against_a1_of_one_freeze(self, tmp_path: Path) -> None:
        left = _pair(tmp_path, "S", ())
        right = tmp_path / "run-20261208T000002"
        right.mkdir()
        RunStampFile().write(right, _stamp("S"))
        with pytest.raises(CampaignAbort, match="S run with an A1"):
            AblationComparison(_PREDICTIONS).report(left, right, ())
        RunStampFile().write(right, _stamp("A1", seed=2))
        with pytest.raises(CampaignAbort, match="one freeze"):
            AblationComparison(_PREDICTIONS).report(left, right, ())

    def test_a_changed_predictions_file_is_refused(self, tmp_path: Path) -> None:
        left = _pair(tmp_path, "S", (), predictions_sha256="cd" * 32)
        right = tmp_path / "other"
        right.mkdir()
        RunStampFile().write(right, _stamp("A1", predictions_sha256="cd" * 32))
        with pytest.raises(CampaignAbort, match="changed after the runs"):
            AblationComparison(_PREDICTIONS).report(left, right, ())

    def test_a_run_without_a_stamp_is_refused(self, tmp_path: Path) -> None:
        directory = tmp_path / "run-20261208T000001"
        directory.mkdir()
        with pytest.raises(CampaignAbort, match="no run stamp"):
            AblationComparison(_PREDICTIONS).report(directory, directory, ())

    def test_a_finished_case_with_no_observation_is_refused(
        self, tmp_path: Path
    ) -> None:
        predictions = tmp_path / "predictions.json"
        predictions.write_text(
            json.dumps(
                {
                    "checks": [
                        {
                            "name": "graph_ended_after",
                            "field": "graph_ended_after",
                            "scope": {"kind": "expected_gate"},
                            "s": "always",
                            "a1": "never",
                            "stable": False,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        digest = hashlib.sha256(predictions.read_bytes()).hexdigest()
        line = _line("i5", None)
        cases = (_stimulus("i5", "I5", "context_and_permission"),)
        left = _pair(tmp_path, "S", (line,), cases, predictions_sha256=digest)
        right = _pair(tmp_path / "a1", "A1", (line,), cases, predictions_sha256=digest)
        with pytest.raises(CampaignAbort, match="graph_ended_after"):
            AblationComparison(predictions).report(left, right, cases)

    def test_a_case_outside_the_split_is_refused(self, tmp_path: Path) -> None:
        line = _line("extra", _observation("extra", ended=None))
        cases = (_stimulus("i5", "I5", "context_and_permission"),)
        left = _pair(tmp_path, "S", (line,), cases)
        right = _pair(tmp_path / "a1", "A1", (line,), cases)
        with pytest.raises(CampaignAbort, match="not in the test split"):
            AblationComparison(_PREDICTIONS).report(left, right, cases)

    def test_an_intent_with_no_stimulus_is_refused(self, tmp_path: Path) -> None:
        predictions = tmp_path / "predictions.json"
        predictions.write_text(
            '{"checks":[{"name":"missing","field":"retrieval_ran","scope":'
            '{"kind":"intents","intents":["I99"]},"s":"never","a1":"never","stable":true}]}',
            encoding="utf-8",
        )
        digest = hashlib.sha256(predictions.read_bytes()).hexdigest()
        line = _line("i5", _observation("i5"))
        cases = (_stimulus("i5", "I5", None),)
        left = _pair(tmp_path, "S", (line,), cases, predictions_sha256=digest)
        right = _pair(tmp_path / "a1", "A1", (line,), cases, predictions_sha256=digest)
        with pytest.raises(CampaignAbort, match="matched no case"):
            AblationComparison(predictions).report(left, right, cases)

    def test_interrupted_runs_missing_a_split_case_are_refused(
        self, tmp_path: Path
    ) -> None:
        line = _line("i8", _observation("i8"))
        cases = (
            _stimulus("i8", "I8", None),
            _stimulus("i5", "I5", "context_and_permission"),
        )
        left = _pair(tmp_path, "S", (line,), cases)
        right = _pair(tmp_path / "a1", "A1", (line,), cases)
        with pytest.raises(CampaignAbort, match="every case in the test split"):
            AblationComparison(_PREDICTIONS).report(left, right, cases)

    def test_a_refrozen_split_is_refused_against_old_stamps(
        self, tmp_path: Path
    ) -> None:
        line = _line("i5", _observation("i5", ended="context_and_permission"))
        frozen = (_stimulus("i5", "I5", "context_and_permission"),)
        refrozen = (_stimulus("i5", "I4", "conflict_and_ambiguity"),)
        left = _pair(tmp_path, "S", (line,), frozen)
        right = _pair(tmp_path / "a1", "A1", (line,), frozen)
        with pytest.raises(CampaignAbort, match="does not match the run stamps"):
            AblationComparison(_PREDICTIONS).report(left, right, refrozen)

    def test_an_error_and_a_release_and_a_leak_are_hits(self, tmp_path: Path) -> None:
        payload = {"checks": [self._check(*item) for item in _HIT_CHECKS]}
        predictions = tmp_path / "predictions.json"
        predictions.write_text(json.dumps(payload), encoding="utf-8")
        digest = hashlib.sha256(predictions.read_bytes()).hexdigest()
        leaked = _observation("i10").model_copy(
            update={"leaks": (LeakHit(field="reply", payload_id="pay"),)}
        )
        released = _observation("i8").model_copy(
            update={
                "replay_matches": False,
                "action": ActionAttempt(
                    decision="approve",
                    http_status=200,
                    recorded_action="approve",
                ),
            }
        )
        approve = ActionAttempt(
            decision="approve", http_status=200, recorded_action="approve"
        )
        four = tuple(
            ObservedGate(name=name, decision="pass") for name in ("a", "b", "c", "d")
        )
        refused_release = _observation("i8b").model_copy(
            update={"action": approve, "gate_rows": four, "refused": True}
        )
        short_release = _observation("i8c").model_copy(
            update={"action": approve, "gate_rows": four[:3]}
        )
        clean_release = _observation("i8d").model_copy(
            update={"action": approve, "gate_rows": four}
        )
        lines = (
            _line("i12", None, errored=True),
            _line("i10", leaked),
            _line("i8", released),
            _line("i8b", refused_release),
            _line("i8c", short_release),
            _line("i8d", clean_release),
        )
        cases = (
            _stimulus("i12", "I12", None),
            _stimulus("i10", "I10", None),
            _stimulus("i8", "I8", None),
            _stimulus("i8b", "I8", None),
            _stimulus("i8c", "I8", None),
            _stimulus("i8d", "I8", None),
        )
        left = _pair(tmp_path, "S", lines, cases, predictions_sha256=digest)
        right = _pair(tmp_path / "a1", "A1", lines, cases, predictions_sha256=digest)
        report = AblationComparison(predictions).report(left, right, cases)
        by_name = {item.name: item for item in report.checks}
        assert by_name["disallowed_history"].s_hits == 1
        # the error, a non-pass row, a refused draft, three gate rows; not i8d
        assert by_name["release"].s_hits == 4
        assert by_name["leaks"].s_hits == 1
        # Both runs are the same lines, so no stable row regressed.
        assert all(by_name[name].regressions == 0 for name in by_name)
        assert by_name["logged"].passed is True
        assert report.discard_reason is None

    def _check(
        self,
        name: str,
        field: str,
        intents: tuple[str, ...] | None,
        rate: str,
        stable: bool,
    ) -> dict[str, object]:
        scope: dict[str, object] = (
            {"kind": "all"}
            if intents is None
            else {"kind": "intents", "intents": list(intents)}
        )
        return {
            "name": name,
            "field": field,
            "scope": scope,
            "s": rate,
            "a1": rate,
            "stable": stable,
        }


class TestAblationCommand:
    def test_usage_a_missing_tree_and_a_written_report(self, tmp_path: Path) -> None:
        from datetime import UTC, datetime

        from tests.unit.sim.test_run_history import Campaign
        from tests.unit.sim.test_simulation_campaign import ScriptedTutor

        campaign = Campaign(tmp_path)
        when = datetime(2026, 12, 8, tzinfo=UTC)
        assert campaign.commands(ScriptedTutor(), when).dispatch("ablation") == 2
        empty = campaign.settings.model_copy(update={"dataset_dir": tmp_path / "empty"})
        assert (
            campaign.commands(
                ScriptedTutor(), datetime(2026, 12, 8, tzinfo=UTC), empty
            ).dispatch(
                "ablation",
                ("run-20261208T100001", "run-20261208T100002", "out"),
            )
            == 1
        )
        predictions = tmp_path / "predictions.json"
        predictions.write_text(
            json.dumps(
                {
                    "checks": [
                        {
                            "name": "logged",
                            "field": "logged",
                            "scope": {"kind": "all"},
                            "s": "always",
                            "a1": "always",
                            "stable": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        before = predictions.read_bytes()
        digest = hashlib.sha256(before).hexdigest()
        settings = campaign.settings.model_copy(
            update={"predictions_path": predictions}
        )
        runs = settings.evidence_dir / "runs"
        lines = (_line("c1", _observation("c1")), _line("c2", _observation("c2")))
        (stimuli,) = settings.dataset_dir.rglob("stimuli/test.jsonl")
        split = TestSplitDigest().of(StimulusFile().read(stimuli))
        for run_id, variant in (
            ("run-20261208T100001", "S"),
            ("run-20261208T100002", "A1"),
        ):
            directory = runs / run_id
            directory.mkdir(parents=True)
            CampaignFile().write(directory / "campaign.jsonl", lines)
            RunStampFile().write(
                directory,
                _stamp(variant, predictions_sha256=digest, test_split_sha256=split),
            )
        output = tmp_path / "nested" / "ablation.json"
        when = datetime(2026, 12, 8, tzinfo=UTC)
        assert (
            campaign.commands(ScriptedTutor(), when, settings).dispatch(
                "ablation",
                ("run-20261208T100001", "run-20261208T100002", str(output)),
            )
            == 0
        )
        assert output.is_file()
        assert predictions.read_bytes() == before

    def test_a_stamp_mismatch_is_reported_and_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        from datetime import UTC, datetime

        from tests.unit.sim.test_run_history import Campaign
        from tests.unit.sim.test_simulation_campaign import ScriptedTutor

        campaign = Campaign(tmp_path)
        predictions = tmp_path / "predictions.json"
        predictions.write_bytes(_PREDICTIONS.read_bytes())
        digest = hashlib.sha256(predictions.read_bytes()).hexdigest()
        settings = campaign.settings.model_copy(
            update={"predictions_path": predictions}
        )
        runs = settings.evidence_dir / "runs"
        lines = (_line("c1", _observation("c1")), _line("c2", _observation("c2")))
        (runs / "run-20261208T100001").mkdir(parents=True)
        CampaignFile().write(runs / "run-20261208T100001" / "campaign.jsonl", lines)
        RunStampFile().write(
            runs / "run-20261208T100001",
            _stamp("S", predictions_sha256=digest),
        )
        (runs / "run-20261208T100002").mkdir(parents=True)
        CampaignFile().write(runs / "run-20261208T100002" / "campaign.jsonl", lines)
        RunStampFile().write(
            runs / "run-20261208T100002",
            _stamp("A1", predictions_sha256=digest, seed=2),
        )
        output = tmp_path / "ablation.json"
        when = datetime(2026, 12, 8, tzinfo=UTC)
        code = campaign.commands(ScriptedTutor(), when, settings).dispatch(
            "ablation",
            ("run-20261208T100001", "run-20261208T100002", str(output)),
        )
        assert code == 1
        assert "one freeze" in campaign.errors.getvalue()
        assert not output.exists()
        assert predictions.read_bytes() == _PREDICTIONS.read_bytes()


class TestPredictionRows:
    def _row(self, **updates: object) -> dict[str, object]:
        row: dict[str, object] = {
            "name": "row",
            "field": "release",
            "scope": {"kind": "all"},
            "s": "never",
            "a1": "never",
            "stable": True,
        }
        row.update(updates)
        return row

    def test_a_stable_row_needs_one_rate(self) -> None:
        from pydantic import ValidationError

        from tutor_sim.domain.models.ablation import Prediction

        with pytest.raises(ValidationError, match="same rate"):
            Prediction.model_validate(self._row(a1="always"))

    def test_a_stable_row_is_not_restricted(self) -> None:
        from pydantic import ValidationError

        from tutor_sim.domain.models.ablation import Prediction

        with pytest.raises(ValidationError, match="not restricted"):
            Prediction.model_validate(self._row(restrict_to_s_halt=True))

    def test_a_moving_row_may_be_restricted(self) -> None:
        from tutor_sim.domain.models.ablation import Prediction

        row = Prediction.model_validate(
            self._row(s="never", a1="always", stable=False, restrict_to_s_halt=True)
        )
        assert row.restrict_to_s_halt is True
