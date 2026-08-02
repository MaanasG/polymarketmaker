from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TokenBook(BaseModel):
    token_id: str
    outcome: str
    best_bid: float = 0.0
    best_ask: float = 1.0
    spread: float = 0.0
    volume_24h: float = 0.0

    @classmethod
    def from_order_book(
        cls,
        token_id: str,
        outcome: str,
        book: dict[str, Any],
        *,
        volume_24h: float = 0.0,
    ) -> "TokenBook":
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        best_bid = max((float(level["price"]) for level in bids), default=0.0)
        best_ask = min((float(level["price"]) for level in asks), default=1.0)
        return cls(
            token_id=token_id,
            outcome=outcome,
            best_bid=best_bid,
            best_ask=best_ask,
            spread=round(best_ask - best_bid, 4),
            volume_24h=volume_24h,
        )


class MarketSnapshot(BaseModel):
    market_id: str
    question: str
    yes: TokenBook
    no: TokenBook
    last_updated: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def from_market_and_books(
        cls,
        market: dict[str, Any],
        books: dict[str, dict[str, Any]],
    ) -> "MarketSnapshot":
        tokens = market.get("tokens") or []
        if len(tokens) < 2:
            raise ValueError("market must have at least two outcome tokens")

        yes_token = tokens[0]
        no_token = tokens[1]
        yes_id = str(yes_token["token_id"])
        no_id = str(no_token["token_id"])

        return cls(
            market_id=str(market["condition_id"]),
            question=str(market.get("question") or ""),
            yes=TokenBook.from_order_book(
                yes_id,
                str(yes_token.get("outcome") or "YES"),
                books.get(yes_id, {}),
            ),
            no=TokenBook.from_order_book(
                no_id,
                str(no_token.get("outcome") or "NO"),
                books.get(no_id, {}),
            ),
        )


class Opportunity(BaseModel):
    market_id: str
    fair_price: float
    market_price: float
    edge_pct: float
    direction: Literal["BUY", "SELL"]


class Order(BaseModel):
    opportunity_id: int
    side: Literal["BUY", "SELL"]
    quantity: int
    price: float
    status: str = "submitted"


class PortfolioState(BaseModel):
    cash: float
    inventory: dict[str, int]
    realized_pnl: float
    unrealized_pnl: float


class TradeRecord(BaseModel):
    market_id: str
    side: Literal["BUY", "SELL"]
    quantity: int
    price: float
    filled_at: datetime


class ReplayResult(BaseModel):
    final_pnl: float
    trades: list[TradeRecord]
    sharpe: float | None = None
