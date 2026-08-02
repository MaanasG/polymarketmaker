from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared.db.base import Base


class Market(Base):
    __tablename__ = "markets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    polymarket_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    order_book_snapshots: Mapped[list["OrderBookSnapshot"]] = relationship(
        back_populates="market",
    )
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="market")
    position: Mapped["Position | None"] = relationship(back_populates="market")


class OrderBookSnapshot(Base):
    __tablename__ = "order_book_snapshots"
    __table_args__ = (Index("ix_order_book_snapshots_snapshot_at", "snapshot_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    market_id: Mapped[int] = mapped_column(ForeignKey("markets.id"), nullable=False, index=True)
    best_bid: Mapped[float | None] = mapped_column(Numeric(8, 4))
    best_ask: Mapped[float | None] = mapped_column(Numeric(8, 4))
    spread: Mapped[float | None] = mapped_column(Numeric(8, 4))
    volume: Mapped[float | None] = mapped_column(Numeric(12, 2))
    snapshot_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    market: Mapped["Market"] = relationship(back_populates="order_book_snapshots")


class Opportunity(Base):
    __tablename__ = "opportunities"
    __table_args__ = (Index("ix_opportunities_detected_at", "detected_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    market_id: Mapped[int] = mapped_column(ForeignKey("markets.id"), nullable=False, index=True)
    fair_price: Mapped[float | None] = mapped_column(Numeric(8, 4))
    market_price: Mapped[float | None] = mapped_column(Numeric(8, 4))
    edge_pct: Mapped[float | None] = mapped_column(Numeric(6, 4))
    direction: Mapped[str | None] = mapped_column(String(8))
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    market: Mapped["Market"] = relationship(back_populates="opportunities")
    orders: Mapped[list["Order"]] = relationship(back_populates="opportunity")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id"),
        nullable=False,
        index=True,
    )
    side: Mapped[str | None] = mapped_column(String(8))
    quantity: Mapped[int | None] = mapped_column(Integer)
    price: Mapped[float | None] = mapped_column(Numeric(8, 4))
    status: Mapped[str] = mapped_column(String(16), default="submitted", server_default="submitted")
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    filled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    opportunity: Mapped["Opportunity"] = relationship(back_populates="orders")


class Position(Base):
    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    market_id: Mapped[int] = mapped_column(
        ForeignKey("markets.id"),
        unique=True,
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    avg_cost: Mapped[float | None] = mapped_column(Numeric(8, 4))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    market: Mapped["Market"] = relationship(back_populates="position")


class PnlSnapshot(Base):
    __tablename__ = "pnl_snapshots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    realized_pnl: Mapped[float | None] = mapped_column(Numeric(12, 4))
    unrealized_pnl: Mapped[float | None] = mapped_column(Numeric(12, 4))
    cash: Mapped[float | None] = mapped_column(Numeric(12, 4))
    snapped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
