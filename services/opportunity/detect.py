from __future__ import annotations

from dataclasses import dataclass

from services.order_book.book import OrderBook


@dataclass(frozen=True)
class DetectedOpportunity:
    token_id: str
    fair_price: float
    market_price: float
    edge_pct: float
    direction: str  # BUY | SELL


def top_of_book_liquidity_usd(book: OrderBook) -> float:
    """Approximate visible liquidity at best bid + best ask."""
    bid_liq = 0.0
    ask_liq = 0.0
    if book.bids:
        price, size = max(book.bids, key=lambda x: x[0])
        bid_liq = price * size
    if book.asks:
        price, size = min(book.asks, key=lambda x: x[0])
        ask_liq = price * size
    return bid_liq + ask_liq


def detect_opportunities(
    book: OrderBook,
    fair_price: float,
    *,
    max_spread: float = 0.3,
    min_liquidity: float = 100.0,
) -> list[DetectedOpportunity]:
    """Detect BUY/SELL edges vs fair value. Does not apply min_edge filter."""
    if fair_price <= 0:
        return []
    if book.spread > max_spread:
        return []
    if top_of_book_liquidity_usd(book) < min_liquidity:
        return []

    found: list[DetectedOpportunity] = []

    # BUY below fair
    if book.best_ask < fair_price:
        edge = (fair_price - book.best_ask) / fair_price
        found.append(
            DetectedOpportunity(
                token_id=book.token_id,
                fair_price=fair_price,
                market_price=book.best_ask,
                edge_pct=edge,
                direction="BUY",
            )
        )

    # SELL above fair
    if book.best_bid > fair_price:
        edge = (book.best_bid - fair_price) / fair_price
        found.append(
            DetectedOpportunity(
                token_id=book.token_id,
                fair_price=fair_price,
                market_price=book.best_bid,
                edge_pct=edge,
                direction="SELL",
            )
        )

    return found
