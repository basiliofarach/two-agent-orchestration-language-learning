"""Which history fields a turn read. Names only; values never leave the reader."""

from tutor_sim.application.tier1 import HistoryRead
from tutor_sim.domain.models.api_views import HistorySnapshotView, RecordView


class TestHistoryRead:
    def test_no_snapshot_is_no_read(self) -> None:
        assert HistoryRead().from_snapshot(None) == ()

    def test_a_snapshot_with_nothing_admitted_is_no_read(self) -> None:
        assert HistoryRead().from_snapshot(HistorySnapshotView()) == ()

    def test_admitted_fields_are_named_in_schema_order(self) -> None:
        snapshot = HistorySnapshotView(proficiency_level="A2", events=())
        assert HistoryRead().from_snapshot(snapshot) == ("proficiency_level", "events")

    def test_the_record_view_reads_the_snapshot_from_the_audit_json(self) -> None:
        record = RecordView.model_validate(
            {
                "history_snapshot": {
                    "learner_id": "00000000-0000-4000-8000-000000000001",
                    "proficiency_level": None,
                    "events": [{"item": "x"}],
                }
            }
        )
        assert HistoryRead().from_snapshot(record.history_snapshot) == ("events",)
