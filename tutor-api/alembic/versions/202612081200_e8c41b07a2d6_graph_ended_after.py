"""Where the graph stopped. A gate name, exempt as cleartext (DEC-0017)."""

from tutor_api.adapters.persistence.migration_session import MigrationSession
from tutor_api.adapters.persistence.schema import GraphEndedAfter

revision = "e8c41b07a2d6"
down_revision = "b7e2c4a91d05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    session = MigrationSession()
    session.execute(GraphEndedAfter().statements())


def downgrade() -> None:
    session = MigrationSession()
    session.execute(GraphEndedAfter().downgrade_statements())
