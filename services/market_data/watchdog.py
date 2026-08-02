from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from shared.redis_keys import orderbook_key

logger = logging.getLogger(__name__)

STALE_THRESHOLD_SECONDS = 30
WATCHDOG_INTERVAL_SECONDS = 10


async def staleness_watchdog(
    redis: Any,
    token_ids: list[str],
    *,
    threshold_seconds: float = STALE_THRESHOLD_SECONDS,
    interval_seconds: float = WATCHDOG_INTERVAL_SECONDS,
) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        now = datetime.now(UTC)
        stale: list[tuple[str, float]] = []

        for token_id in token_ids:
            raw = await redis.hget(orderbook_key(token_id), b"updated_at")
            if not raw:
                continue
            try:
                last_update = datetime.fromisoformat(raw.decode())
                if last_update.tzinfo is None:
                    last_update = last_update.replace(tzinfo=UTC)
            except ValueError:
                continue
            age = (now - last_update).total_seconds()
            if age > threshold_seconds:
                stale.append((token_id, age))
                await redis.hset(orderbook_key(token_id), b"stale", b"1")
            else:
                await redis.hset(orderbook_key(token_id), b"stale", b"0")

        if stale:
            logger.warning(
                "[watchdog] %d stale books (showing up to 5): %s",
                len(stale),
                stale[:5],
            )
