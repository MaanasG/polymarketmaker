from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from services.order_book.book import OrderBook


@dataclass
class PaperOrderResult:
    opportunity_id: int
    side: str
    quantity: int
    limit_price: float
    fill_price: float | None
    status: str  # submitted | filled | pending
    filled_at: datetime | None = None


def size_order(
    market_price: float,
    *,
    position_size_usd: float = 50.0,
    max_position_shares: int = 500,
) -> int:
    if market_price <= 0:
        return 0
    shares = int(position_size_usd / market_price)
    return max(0, min(shares, max_position_shares))


def apply_slippage(side: str, book: OrderBook, *, slippage: float = 0.01) -> float:
    """Paper fill price: BUY at ask+slip, SELL at bid-slip."""
    if side.upper() == "BUY":
        return round(min(book.best_ask + slippage, 1.0), 4)
    return round(max(book.best_bid - slippage, 0.0), 4)


def try_fill(
    side: str,
    limit_price: float,
    book: OrderBook,
    *,
    slippage: float = 0.01,
) -> tuple[str, float | None, datetime | None]:
    """Return (status, fill_price, filled_at)."""
    fill_price = apply_slippage(side, book, slippage=slippage)
    side_u = side.upper()

    if side_u == "BUY" and book.best_ask <= limit_price:
        return "filled", fill_price, datetime.now(UTC)
    if side_u == "SELL" and book.best_bid >= limit_price:
        return "filled", fill_price, datetime.now(UTC)
    return "pending", None, None


class PaperExecutionEngine:
    def __init__(
        self,
        *,
        position_size_usd: float = 50.0,
        max_position_shares: int = 500,
        slippage: float = 0.01,
    ) -> None:
        self.position_size_usd = position_size_usd
        self.max_position_shares = max_position_shares
        self.slippage = slippage

    def submit_order(
        self,
        *,
        opportunity_id: int,
        side: str,
        market_price: float,
        book: OrderBook,
    ) -> PaperOrderResult:
        qty = size_order(
            market_price,
            position_size_usd=self.position_size_usd,
            max_position_shares=self.max_position_shares,
        )
        if qty <= 0:
            return PaperOrderResult(
                opportunity_id=opportunity_id,
                side=side.upper(),
                quantity=0,
                limit_price=market_price,
                fill_price=None,
                status="pending",
            )

        status, fill_price, filled_at = try_fill(
            side,
            market_price,
            book,
            slippage=self.slippage,
        )
        return PaperOrderResult(
            opportunity_id=opportunity_id,
            side=side.upper(),
            quantity=qty,
            limit_price=round(market_price, 4),
            fill_price=fill_price,
            status=status,
            filled_at=filled_at,
        )
