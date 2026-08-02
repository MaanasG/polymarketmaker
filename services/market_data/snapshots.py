from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from shared.db.models import OrderBookSnapshot
from shared.redis_keys import orderbook_key
from services.market_data.registry import TokenRegistry

logger = logging.getLogger(__name__)


def _decode_float(raw: bytes | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw.decode())
    except (ValueError, AttributeError):
        return None


async def snapshot_loop(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    registry: TokenRegistry,
    *,
    interval: int = 60,
) -> None:
    while True:
        await asyncio.sleep(interval)
        rows: list[OrderBookSnapshot] = []

        for token_id in registry.token_ids:
            market_id = registry.market_id_for(token_id)
            if market_id is None:
                continue
            book = await redis.hgetall(orderbook_key(token_id))
            if not book:
                continue
            best_bid = _decode_float(book.get(b"best_bid"))
            best_ask = _decode_float(book.get(b"best_ask"))
            spread = _decode_float(book.get(b"spread"))
            volume = _decode_float(book.get(b"volume_24h"))
            rows.append(
                OrderBookSnapshot(
                    market_id=market_id,
                    best_bid=best_bid,
                    best_ask=best_ask,
                    spread=spread,
                    volume=volume,
                    snapshot_at=datetime.now(UTC),
                )
            )

        if not rows:
            continue

        try:
            async with session_factory() as session:
                session.add_all(rows)
                await session.commit()
            logger.info("[snapshots] wrote %d order_book_snapshots", len(rows))
        except Exception:
            logger.exception("[snapshots] failed to write %d rows", len(rows))
