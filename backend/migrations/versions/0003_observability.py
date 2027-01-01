"""Keep prior run history and audit records during deployment."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = depends_on = None
FIELDS = {"runs": ("trace_id",), "audit_logs": ("trace_id", "target_id", "code")}


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for table, names in FIELDS.items():
        existing = {c["name"] for c in inspector.get_columns(table)}
        for name in names:
            if name not in existing:
                op.add_column(table, sa.Column(name, sa.String(50 if name == "code" else 36)))
    if "audit_workspace_time" not in {i["name"] for i in inspector.get_indexes("audit_logs")}:
        op.create_index("audit_workspace_time", "audit_logs", ["workspace_id", "created_at"])


def downgrade():
    op.drop_index("audit_workspace_time", table_name="audit_logs")
    for table, names in FIELDS.items():
        for name in names:
            op.drop_column(table, name)
