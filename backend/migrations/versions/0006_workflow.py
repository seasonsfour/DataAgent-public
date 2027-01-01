"""Durable graph state and per-owner subscriptions."""
from alembic import op
from app.models import GraphState,Subscription

revision="0006"
down_revision="0005"
branch_labels=None
depends_on=None

def upgrade():
    for model in (GraphState,Subscription):
        model.__table__.create(op.get_bind(),checkfirst=True)

def downgrade():
    for model in (Subscription,GraphState):
        model.__table__.drop(op.get_bind(),checkfirst=True)
