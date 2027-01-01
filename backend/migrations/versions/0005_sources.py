"""Record operator-verified reader bindings and workspace decisions."""
from alembic import op
from app.models import SourceCheck

revision = "0005"
down_revision = "0004"
branch_labels = depends_on = None


def upgrade():
    SourceCheck.__table__.create(op.get_bind(),checkfirst=True)


def downgrade():
    SourceCheck.__table__.drop(op.get_bind(),checkfirst=True)
