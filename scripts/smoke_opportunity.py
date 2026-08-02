"""Seed a synthetic mispriced book and verify opportunity persistence."""

from __future__ import annotations

import asyncio
import json
import sys

from sqlalchemy import func, select, text

from services.market_data.bootstrap import bootstrap_markets
from services.opportunity.engine import scan_once
from services.order_book.book import OrderBook
from shared.config import get_settings
from shared.db.models import Opportunity
from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import OPPORTUNITY_KEY, fair_price_key, orderbook_full_key, orderbook_key


async def main() -> int:
    settings = get_settings()
    redis = await get_redis()
    session_factory = get_session_factory()

    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

        registry = await bootstrap_markets(redis, session_factory, settings)
        if not registry.token_ids:
            print("FAIL no tokens from bootstrap", file=sys.stderr)
            return 1

        token_id = registry.token_ids[0]
        market_db_id = registry.market_id_for(token_id)
        assert market_db_id is not None

        # Synthetic edge: fair=0.60, ask=0.45 → BUY ~25% edge
        book = OrderBook.from_full(
            token_id,
            {
                "bids": [{"price": "0.40", "size": "500"}],
                "asks": [{"price": "0.45", "size": "500"}],
            },
        )
        await redis.set(
            orderbook_full_key(token_id),
            json.dumps({"bids": [{"price": "0.40", "size": "500"}], "asks": [{"price": "0.45", "size": "500"}]}).encode(),
        )
        await redis.hset(orderbook_key(token_id), mapping=book.to_redis_mapping())
        await redis.hset(
            fair_price_key(token_id),
            mapping={
                b"fair_price": b"0.60",
                b"model": b"synthetic",
                b"mid": b"0.425",
            },
        )

        before = 0
        async with session_factory() as session:
            before = await session.scalar(select(func.count()).select_from(Opportunity)) or 0

        written = await scan_once(
            redis,
            session_factory,
            min_edge_pct=settings.min_edge_pct,
            max_spread=settings.max_spread,
            min_liquidity=settings.min_liquidity,
            persist_all_edges=True,
        )
        print(f"written={written}")

        async with session_factory() as session:
            after = await session.scalar(select(func.count()).select_from(Opportunity)) or 0
            latest = (
                await session.execute(
                    select(Opportunity).order_by(Opportunity.id.desc()).limit(1)
                )
            ).scalar_one_or_none()

        redis_count = await redis.zcard(OPPORTUNITY_KEY)
        print(f"opportunities_before={before} after={after} redis_zcard={redis_count}")
        if latest:
            print(
                f"latest direction={latest.direction} edge={latest.edge_pct} "
                f"fair={latest.fair_price} market={latest.market_price}"
            )

        if written < 1 or after <= before or redis_count < 1:
            print("FAIL expected persisted opportunity + redis entry", file=sys.stderr)
            return 1

        print("OK opportunity smoke passed")
        return 0
    finally:
        await close_redis()
        await close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
