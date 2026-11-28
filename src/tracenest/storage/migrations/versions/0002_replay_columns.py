"""replay session result columns

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("replay_sessions") as batch_op:
        batch_op.add_column(sa.Column("replay_trace_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("result", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("error_message", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("replay_sessions") as batch_op:
        batch_op.drop_column("error_message")
        batch_op.drop_column("result")
        batch_op.drop_column("replay_trace_id")
