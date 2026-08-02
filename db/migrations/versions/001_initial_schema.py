"""initial schema

Revision ID: 001
Revises:
Create Date: 2026-07-05

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "markets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("polymarket_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("polymarket_id"),
    )
    op.create_table(
        "pnl_snapshots",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("realized_pnl", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("unrealized_pnl", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("cash", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("snapped_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "order_book_snapshots",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("market_id", sa.Integer(), nullable=False),
        sa.Column("best_bid", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("best_ask", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("spread", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("volume", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("snapshot_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["market_id"], ["markets.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_order_book_snapshots_market_id", "order_book_snapshots", ["market_id"])
    op.create_index("ix_order_book_snapshots_snapshot_at", "order_book_snapshots", ["snapshot_at"])
    op.create_table(
        "opportunities",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("market_id", sa.Integer(), nullable=False),
        sa.Column("fair_price", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("market_price", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("edge_pct", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("direction", sa.String(length=8), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["market_id"], ["markets.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_opportunities_market_id", "opportunities", ["market_id"])
    op.create_index("ix_opportunities_detected_at", "opportunities", ["detected_at"])
    op.create_table(
        "positions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("market_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("avg_cost", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["market_id"], ["markets.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("market_id"),
    )
    op.create_index("ix_positions_market_id", "positions", ["market_id"])
    op.create_table(
        "orders",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("opportunity_id", sa.BigInteger(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("price", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="submitted", nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("filled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["opportunity_id"], ["opportunities.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_orders_opportunity_id", "orders", ["opportunity_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_opportunity_id", table_name="orders")
    op.drop_table("orders")
    op.drop_index("ix_positions_market_id", table_name="positions")
    op.drop_table("positions")
    op.drop_index("ix_opportunities_detected_at", table_name="opportunities")
    op.drop_index("ix_opportunities_market_id", table_name="opportunities")
    op.drop_table("opportunities")
    op.drop_index("ix_order_book_snapshots_snapshot_at", table_name="order_book_snapshots")
    op.drop_index("ix_order_book_snapshots_market_id", table_name="order_book_snapshots")
    op.drop_table("order_book_snapshots")
    op.drop_table("pnl_snapshots")
    op.drop_table("markets")
