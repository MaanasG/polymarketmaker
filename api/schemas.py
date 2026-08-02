from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class MarketOut(BaseModel):
    condition_id: str
    question: str | None = None
    category: str | None = None
    active: bool = True
    db_id: int | None = None
    token_ids: list[str] = Field(default_factory=list)


class OpportunityOut(BaseModel):
    id: int
    market_id: int
    fair_price: float | None = None
    market_price: float | None = None
    edge_pct: float | None = None
    direction: str | None = None
    detected_at: datetime | None = None


class PositionOut(BaseModel):
    cash: float
    inventory: dict[str, int]
    realized_pnl: float
    unrealized_pnl: float


class PnlOut(BaseModel):
    id: int | None = None
    realized_pnl: float | None = None
    unrealized_pnl: float | None = None
    cash: float | None = None
    snapped_at: datetime | None = None


class OrderOut(BaseModel):
    id: int
    opportunity_id: int
    side: str | None = None
    quantity: int | None = None
    price: float | None = None
    status: str
    submitted_at: datetime | None = None
    filled_at: datetime | None = None


class ReplayRequest(BaseModel):
    start: datetime
    end: datetime
    market_ids: list[str] | None = None
    strategy: str = "lagged_midpoint"
    min_edge: float = Field(0.05, ge=0.0)


class TradeRecordOut(BaseModel):
    market_id: str
    side: str
    quantity: int
    price: float
    filled_at: datetime


class ReplayOut(BaseModel):
    final_pnl: float
    trade_count: int
    sharpe: float | None = None
    trades: list[TradeRecordOut] = Field(default_factory=list)


class HealthOut(BaseModel):
    status: str
    detail: dict[str, Any] = Field(default_factory=dict)
