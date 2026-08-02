from __future__ import annotations

from services.order_book.book import OrderBook


def book_from_top_of_book(
    token_id: str,
    best_bid: float | None,
    best_ask: float | None,
    *,
    size: float = 1_000.0,
) -> OrderBook:
    """Rebuild a minimal OrderBook from persisted top-of-book snapshot fields."""
    book = OrderBook(token_id)
    if best_bid is not None and best_bid > 0:
        book.bids = [(float(best_bid), float(size))]
    if best_ask is not None and best_ask > 0:
        book.asks = [(float(best_ask), float(size))]
    return book
