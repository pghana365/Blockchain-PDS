"""append-only FPS receipt amendments

Revision ID: 71e18c2a4f90
Revises: c4a8e1f6b2d9
Create Date: 2026-12-01 06:58:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = "71e18c2a4f90"
down_revision = "c4a8e1f6b2d9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "receipt_amendments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("bag_pk", sa.Integer(), nullable=False),
        sa.Column("weight_kg", sa.Numeric(precision=8, scale=3), nullable=False),
        sa.Column("salt", sa.String(length=64), nullable=False),
        sa.Column("commitment", sa.String(length=64), nullable=False),
        sa.Column("operator_id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("tx_id", sa.String(length=80), nullable=True),
        sa.Column("amended_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["bag_pk"], ["bags.id"]),
        sa.ForeignKeyConstraint(["operator_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id"),
        sa.UniqueConstraint("tx_id"),
    )
    op.create_index("ix_receipt_amendments_bag_pk", "receipt_amendments", ["bag_pk"])
    op.create_index("ix_receipt_amendments_operator_id", "receipt_amendments", ["operator_id"])


def downgrade():
    op.drop_index("ix_receipt_amendments_operator_id", table_name="receipt_amendments")
    op.drop_index("ix_receipt_amendments_bag_pk", table_name="receipt_amendments")
    op.drop_table("receipt_amendments")
