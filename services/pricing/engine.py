from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from services.order_book.book import OrderBook
from services.order_book.engine import discover_token_ids
from services.pricing.models import PricingModel
from shared.redis_keys import fair_price_key, orderbook_full_key, orderbook_key

logger = logging.getLogger(__name__)


async def load_order_book(redis: Any, token_id: str) -> OrderBook | None:
    """Prefer enriched hash mid/book; fall back to full JSON book."""
    raw_full = await redis.get(orderbook_full_key(token_id))
    if raw_full:
        return OrderBook.from_full(token_id, raw_full)

    hash_data = await redis.hgetall(orderbook_key(token_id))
    if not hash_data:
        return None

    book = OrderBook(token_id)
    best_bid = hash_data.get(b"best_bid")
    best_ask = hash_data.get(b"best_ask")
    if best_bid is not None:
        book.bids = [(float(best_bid), 1.0)]
    if best_ask is not None:
        book.asks = [(float(best_ask), 1.0)]
    if not book.bids and not book.asks:
        return None
    return book


async def price_token(
    redis: Any,
    token_id: str,
    model: PricingModel,
    *,
    context: dict[str, Any] | None = None,
) -> float | None:
    book = await load_order_book(redis, token_id)
    if book is None:
        return None

    fair = model.fair_price(book, context)
    await redis.hset(
        fair_price_key(token_id),
        mapping={
            b"fair_price": str(fair).encode(),
            b"model": model.name.encode(),
            b"best_bid": str(book.best_bid).encode(),
            b"best_ask": str(book.best_ask).encode(),
            b"mid": str(book.mid).encode(),
            b"updated_at": datetime.now(UTC).isoformat().encode(),
        },
    )
    return fair


async def price_all(
    redis: Any,
    model: PricingModel,
    *,
    context: dict[str, Any] | None = None,
) -> int:
    token_ids = await discover_token_ids(redis)
    if not token_ids:
        # Fallback: scan top-of-book hashes when full books expired
        async for key in redis.scan_iter(match="ob:*", count=200):
            raw = key.decode() if isinstance(key, bytes) else key
            if raw.endswith(":full"):
                continue
            # ob:{token_id}
            token_id = raw[len("ob:") :]
            if token_id and ":" not in token_id:
                token_ids.append(token_id)

    priced = 0
    for token_id in token_ids:
        try:
            fair = await price_token(redis, token_id, model, context=context)
            if fair is not None:
                priced += 1
        except Exception:
            logger.exception("failed to price token %s", token_id)
    return priced


async def run_pricing_loop(
    redis: Any,
    model: PricingModel,
    *,
    poll_ms: int = 250,
    context: dict[str, Any] | None = None,
) -> None:
    interval = max(poll_ms, 50) / 1000.0
    while True:
        count = await price_all(redis, model, context=context)
        if count:
            logger.debug("priced %d tokens with model=%s", count, model.name)
        await asyncio.sleep(interval)
