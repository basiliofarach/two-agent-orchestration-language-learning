"""The graph-end column is an exempted name, and the revision does not edit the log."""

from tests.unit.adapters.test_audit_migration_text import AuditMigrationText

from tutor_api.adapters.persistence.schema import GraphEndedAfter


class TestGraphEndedAfterMigration:
    def test_the_column_is_exempt_and_named(self) -> None:
        source = "\n".join(GraphEndedAfter().statements())
        assert "DEC-0017" in source
        assert "graph_ended_after" in source
        assert "context_and_permission" in source
        assert "drift_and_anomaly" in source
        assert AuditMigrationText().mutations(source) == ()

    def test_downgrade_drops_the_column_and_its_exemption(self) -> None:
        source = "\n".join(GraphEndedAfter().downgrade_statements())
        assert "DROP COLUMN graph_ended_after" in source
        assert "protected_column_exemption" in source
        assert AuditMigrationText().mutations(source) == ()

    def test_downgrade_locks_and_refuses_while_a_value_is_stored(self) -> None:
        source = "\n".join(GraphEndedAfter().downgrade_statements())
        lock = source.index("LOCK TABLE turn_audit IN ACCESS EXCLUSIVE MODE")
        check = source.index("graph_ended_after IS NOT NULL")
        drop = source.index("DROP COLUMN graph_ended_after")
        assert lock < check < drop
        assert "RAISE EXCEPTION" in source
