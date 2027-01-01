"""Save private reports and validated plans without copying result data."""
from alembic import op
from app.models import SavedReport, PlanCheckpoint

revision = "0004"
down_revision = "0003"
branch_labels = depends_on = None


def upgrade():
    for table in (SavedReport, PlanCheckpoint):
        table.__table__.create(op.get_bind(),checkfirst=True)


def downgrade():
    for table in (PlanCheckpoint, SavedReport):
        table.__table__.drop(op.get_bind(),checkfirst=True)
