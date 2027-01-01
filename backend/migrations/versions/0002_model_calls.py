"""Persistent provider usage reservations."""
from alembic import op
from app.models import ModelCall
revision="0002"
down_revision="0001"
branch_labels=None
depends_on=None
def upgrade(): ModelCall.__table__.create(op.get_bind(),checkfirst=True)
def downgrade(): ModelCall.__table__.drop(op.get_bind(),checkfirst=True)

