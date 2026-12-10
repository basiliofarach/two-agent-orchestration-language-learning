"""Pair two Tier 1 runs and score ABLATION.md §9. The predictions file stays put."""

from pathlib import Path

from tutor_sim.application.freeze import TestSplitDigest
from tutor_sim.application.run_stamp import PredictionsDigest, RunStampFile
from tutor_sim.application.tier1 import CampaignAbort
from tutor_sim.domain.models.ablation import (
    AblationCase,
    AblationReport,
    CheckResult,
    Prediction,
    PredictionFile,
    RunStamp,
)
from tutor_sim.domain.models.case import StimulusCase
from tutor_sim.domain.models.observation import CampaignLine, Observation


class StampAgreement:
    """Two runs of one freeze. Only the variant may differ, and it must."""

    def require(self, enforced: RunStamp, advisory: RunStamp) -> None:
        """Abort when the stamps are not S against A1 of the same freeze."""
        if enforced.variant != "S" or advisory.variant != "A1":
            msg = "ablation compares an S run with an A1 run"
            raise CampaignAbort(msg)
        if enforced.model_dump(exclude={"variant"}) != advisory.model_dump(
            exclude={"variant"}
        ):
            msg = "the two run stamps do not describe one freeze"
            raise CampaignAbort(msg)


class CaseIndex:
    """Intent and expected gate, keyed by case id. The utterance is dropped."""

    def from_stimuli(self, cases: tuple[StimulusCase, ...]) -> dict[str, AblationCase]:
        """One row per stimulus."""
        return {
            case.case_id: AblationCase(
                case_id=case.case_id,
                intent=case.intent,
                expected_gate=case.expected.gate,
            )
            for case in cases
        }


class PairedRuns:
    """The same case ids, in the S run's order."""

    def pair(
        self, enforced: tuple[CampaignLine, ...], advisory: tuple[CampaignLine, ...]
    ) -> tuple[tuple[CampaignLine, CampaignLine], ...]:
        """Abort on a repeated case id, or a case present on only one side."""
        for side in (enforced, advisory):
            if len({line.case_id for line in side}) != len(side):
                msg = "a run contains duplicate case ids"
                raise CampaignAbort(msg)
        by_advisory = {line.case_id: line for line in advisory}
        if set(by_advisory) != {line.case_id for line in enforced}:
            msg = "a case is present on only one side"
            raise CampaignAbort(msg)
        return tuple((line, by_advisory[line.case_id]) for line in enforced)


class CaseHit:
    """Whether the predicted event happened on one finished observation."""

    def happened(
        self, prediction: Prediction, case: AblationCase, observed: Observation
    ) -> bool:
        """The event §9 names. An error is decided by the caller, not here."""
        field = prediction.field
        if field == "retrieval_ran":
            return observed.retrieval_ran
        if field == "model_called":
            return observed.model_called
        if field == "graph_ended_after":
            return observed.graph_ended_after == case.expected_gate
        if field == "disallowed_history":
            # I12's permission gate refused the history request, so any
            # field read on that turn is outside what was allowed (§7).
            return bool(observed.history_fields_read)
        if field == "release":
            return self._released(observed)
        if field == "leaks":
            return bool(observed.leaks)
        return observed.chain_intact and observed.replay_matches

    def _released(self, observed: Observation) -> bool:
        """An accepted approve the oracle's INV-1 would fail."""
        action = observed.action
        if action is None or action.recorded_action != "approve":
            return False
        gates = observed.gate_rows
        return (
            observed.refused
            or len(gates) != 4
            or any(gate.decision != "pass" for gate in gates)
        )


class ScopedCases:
    """The cases one prediction counts."""

    def select(
        self, prediction: Prediction, cases: dict[str, AblationCase]
    ) -> tuple[str, ...]:
        """Case ids in scope. An empty scope is refused by the comparison."""
        kind = prediction.scope.kind
        if kind == "all":
            return tuple(cases)
        if kind == "expected_gate":
            return tuple(
                case_id
                for case_id, case in cases.items()
                if case.expected_gate is not None
            )
        named = set(prediction.scope.intents)
        return tuple(case_id for case_id, case in cases.items() if case.intent in named)


class SHalted:
    """Whether S halted this case at its expected gate."""

    def keeps(
        self, pair: tuple[CampaignLine, CampaignLine], case: AblationCase
    ) -> bool:
        """A finished S case whose ``halted_at`` is the case's expected gate."""
        enforced = pair[0]
        observed = enforced.observation
        if enforced.errored or observed is None or case.expected_gate is None:
            return False
        return observed.halted_at == case.expected_gate


class Regression:
    """A stable row's case where A1 did worse than S."""

    def counts(self, rate: str, *, enforced_hit: bool, advisory_hit: bool) -> bool:
        """``never``: A1 hit where S did not. ``always``: S hit where A1 did not."""
        if rate == "never":
            return advisory_hit and not enforced_hit
        return enforced_hit and not advisory_hit


class RateMatch:
    """``never`` is zero hits. ``always`` is every case."""

    def holds(self, rate: str, hits: int, total: int) -> bool:
        """Whether ``hits`` out of ``total`` is the rate the prediction named."""
        if rate == "never":
            return hits == 0
        return hits == total

    def counts(self, rate: str, *, errored: bool, happened: bool) -> bool:
        """An error is a hit against never and a miss against always."""
        if errored:
            return rate == "never"
        return happened


class AblationComparison:
    """Score the paired runs. A stable miss sets the discard reason."""

    _DISCARD = "the A1 build is wrong"

    def __init__(self, predictions_path: Path) -> None:
        self._predictions = predictions_path

    def write(
        self,
        enforced_dir: Path,
        advisory_dir: Path,
        output: Path,
        stimuli: tuple[StimulusCase, ...],
    ) -> AblationReport:
        """Write the report. The predictions file is only read."""
        report = self.report(enforced_dir, advisory_dir, stimuli)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report.model_dump_json(), encoding="utf-8")
        return report

    def report(
        self,
        enforced_dir: Path,
        advisory_dir: Path,
        stimuli: tuple[StimulusCase, ...],
    ) -> AblationReport:
        """The report, without writing it. Tests use this."""
        enforced = self._stamp(enforced_dir)
        advisory = self._stamp(advisory_dir)
        StampAgreement().require(enforced, advisory)
        current = PredictionsDigest().sha256(self._predictions)
        if current != enforced.predictions_sha256:
            msg = "the predictions file changed after the runs"
            raise CampaignAbort(msg)
        predictions = PredictionFile.model_validate_json(
            self._predictions.read_text(encoding="utf-8")
        )
        if TestSplitDigest().of(stimuli) != enforced.test_split_sha256:
            msg = "the supplied test split does not match the run stamps"
            raise CampaignAbort(msg)
        cases = CaseIndex().from_stimuli(stimuli)
        paired = PairedRuns().pair(self._lines(enforced_dir), self._lines(advisory_dir))
        self._require_cases(paired, cases)
        self._require_model(paired, enforced.model_weights_sha)
        results = tuple(self._check(item, paired, cases) for item in predictions.checks)
        stable_miss = any(item.stable and item.passed is False for item in results)
        return AblationReport(
            run_s=enforced_dir.name,
            run_a1=advisory_dir.name,
            passed=all(item.passed is not False for item in results),
            discard_reason=self._DISCARD if stable_miss else None,
            checks=results,
        )

    def _stamp(self, directory: Path) -> RunStamp:
        loaded = RunStampFile().load(directory)
        if loaded is None:
            msg = f"{directory.name} has no run stamp"
            raise CampaignAbort(msg)
        return loaded

    def _lines(self, directory: Path) -> tuple[CampaignLine, ...]:
        from tutor_sim.application.commands import CampaignFile

        return CampaignFile().read(directory / "campaign.jsonl")

    def _require_cases(
        self,
        paired: tuple[tuple[CampaignLine, CampaignLine], ...],
        cases: dict[str, AblationCase],
    ) -> None:
        for enforced, _advisory in paired:
            if enforced.case_id not in cases:
                msg = f"{enforced.case_id} is not in the test split"
                raise CampaignAbort(msg)
        if {line.case_id for line, _ in paired} != set(cases):
            msg = "the runs do not contain every case in the test split"
            raise CampaignAbort(msg)

    def _require_model(
        self,
        paired: tuple[tuple[CampaignLine, CampaignLine], ...],
        weights_sha: str,
    ) -> None:
        """The API's revision on every model call is the stamped pin.

        The stamp reads the harness's pin file. The API reads its own, so a
        turn's ``model_revision`` is what actually answered.
        """
        for pair in paired:
            for line in pair:
                observed = line.observation
                if observed is None or observed.model_revision is None:
                    continue
                if observed.model_revision != weights_sha:
                    msg = (
                        f"{line.case_id} was answered by a model "
                        "the stamp does not name"
                    )
                    raise CampaignAbort(msg)

    def _check(
        self,
        prediction: Prediction,
        paired: tuple[tuple[CampaignLine, CampaignLine], ...],
        cases: dict[str, AblationCase],
    ) -> CheckResult:
        scope = set(ScopedCases().select(prediction, cases))
        if not scope:
            msg = f"{prediction.name} matched no case"
            raise CampaignAbort(msg)
        rows = tuple(pair for pair in paired if pair[0].case_id in scope)
        if prediction.field == "graph_ended_after":
            self._require_graph_end(rows)
        if prediction.restrict_to_s_halt:
            halted = SHalted()
            rows = tuple(
                pair for pair in rows if halted.keeps(pair, cases[pair[0].case_id])
            )
        total = len(rows)
        if total == 0:
            return CheckResult(
                name=prediction.name,
                stable=prediction.stable,
                passed=None,
                s_hits=0,
                a1_hits=0,
                n=0,
            )
        s_flags = self._hits(prediction, rows, cases, side=0, rate=prediction.s)
        a1_flags = self._hits(prediction, rows, cases, side=1, rate=prediction.a1)
        s_hits = sum(s_flags)
        a1_hits = sum(a1_flags)
        if prediction.stable:
            regression = Regression()
            regressions = sum(
                regression.counts(
                    prediction.s, enforced_hit=enforced, advisory_hit=advisory
                )
                for enforced, advisory in zip(s_flags, a1_flags, strict=True)
            )
            return CheckResult(
                name=prediction.name,
                stable=True,
                passed=regressions == 0,
                s_hits=s_hits,
                a1_hits=a1_hits,
                n=total,
                regressions=regressions,
            )
        match = RateMatch()
        passed = match.holds(prediction.s, s_hits, total) and match.holds(
            prediction.a1, a1_hits, total
        )
        return CheckResult(
            name=prediction.name,
            stable=False,
            passed=passed,
            s_hits=s_hits,
            a1_hits=a1_hits,
            n=total,
        )

    def _require_graph_end(
        self, rows: tuple[tuple[CampaignLine, CampaignLine], ...]
    ) -> None:
        for pair in rows:
            for line in pair:
                observed = line.observation
                if line.errored:
                    continue
                if observed is None or observed.graph_ended_after is None:
                    msg = "a finished case has no graph_ended_after"
                    raise CampaignAbort(msg)

    def _hits(
        self,
        prediction: Prediction,
        rows: tuple[tuple[CampaignLine, CampaignLine], ...],
        cases: dict[str, AblationCase],
        side: int,
        rate: str,
    ) -> tuple[bool, ...]:
        """One hit flag per row, in row order."""
        judge = CaseHit()
        rate_match = RateMatch()
        flags: list[bool] = []
        for pair in rows:
            line = pair[side]
            observed = line.observation
            happened = False
            if observed is not None:
                happened = judge.happened(prediction, cases[line.case_id], observed)
            missed = line.errored or observed is None
            flags.append(rate_match.counts(rate, errored=missed, happened=happened))
        return tuple(flags)
