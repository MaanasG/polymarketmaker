from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from services.order_book.book import OrderBook
from shared.redis_keys import orderbook_full_key, orderbook_key

logger = logging.getLogger(__name__)

FULL_KEY_SUFFIX = ":full"


def token_id_from_full_key(key: str | bytes) -> str | None:
    raw = key.decode() if isinstance(key, bytes) else key
    if not raw.startswith("ob:") or not raw.endswith(FULL_KEY_SUFFIX):
        return None
    # ob:{token_id}:full
    body = raw[len("ob:") : -len(FULL_KEY_SUFFIX)]
    return body or None


async def discover_token_ids(redis: Any) -> list[str]:
    token_ids: list[str] = []
    async for key in redis.scan_iter(match="ob:*:full", count=200):
        token_id = token_id_from_full_key(key)
        if token_id:
            token_ids.append(token_id)
    return token_ids


async def enrich_token(redis: Any, token_id: str, *, depth_levels: int = 5) -> OrderBook | None:
    raw = await redis.get(orderbook_full_key(token_id))
    if not raw:
        return None

    book = OrderBook.from_full(token_id, raw)
    mapping = book.to_redis_mapping(levels=depth_levels)
    mapping[b"enriched_at"] = datetime.now(UTC).isoformat().encode()
    await redis.hset(orderbook_key(token_id), mapping=mapping)
    return book


async def enrich_all(
    redis: Any,
    *,
    depth_levels: int = 5,
) -> int:
    token_ids = await discover_token_ids(redis)
    enriched = 0
    for token_id in token_ids:
        try:
            book = await enrich_token(redis, token_id, depth_levels=depth_levels)
            if book is not None:
                enriched += 1
        except Exception:
            logger.exception("failed to enrich token %s", token_id)
    return enriched


async def run_enrichment_loop(
    redis: Any,
    *,
    poll_ms: int = 250,
    depth_levels: int = 5,
) -> None:
    interval = max(poll_ms, 50) / 1000.0
    while True:
        count = await enrich_all(redis, depth_levels=depth_levels)
        if count:
            logger.debug("enriched %d order books", count)
        await asyncio.sleep(interval)
