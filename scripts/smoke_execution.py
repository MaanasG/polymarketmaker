"""Seed opportunity + book, run one execution pass, verify orders table."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime

from sqlalchemy import func, select, text

from services.execution.engine import execute_once
from services.execution.paper import PaperExecutionEngine
from services.market_data.bootstrap import bootstrap_markets
from services.order_book.book import OrderBook
from shared.config import get_settings
from shared.db.models import Opportunity, Order
from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import OPPORTUNITY_KEY, orderbook_full_key, orderbook_key


async def main() -> int:
    settings = get_settings()
    redis = await get_redis()
    session_factory = get_session_factory()

    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

        registry = await bootstrap_markets(redis, session_factory, settings)
        token_id = registry.token_ids[0]
        market_db_id = registry.market_id_for(token_id)
        assert market_db_id is not None

        book = OrderBook.from_full(
            token_id,
            {
                "bids": [{"price": "0.40", "size": "500"}],
                "asks": [{"price": "0.45", "size": "500"}],
            },
        )
        await redis.set(
            orderbook_full_key(token_id),
            json.dumps(
                {
                    "bids": [{"price": "0.40", "size": "500"}],
                    "asks": [{"price": "0.45", "size": "500"}],
                }
            ).encode(),
        )
        await redis.hset(orderbook_key(token_id), mapping=book.to_redis_mapping())

        async with session_factory() as session:
            opp = Opportunity(
                market_id=market_db_id,
                fair_price=0.60,
                market_price=0.45,
                edge_pct=0.25,
                direction="BUY",
                detected_at=datetime.now(UTC),
            )
            session.add(opp)
            await session.commit()
            await session.refresh(opp)
            opp_id = opp.id

        member = json.dumps(
            {
                "id": opp_id,
                "market_db_id": market_db_id,
                "token_id": token_id,
                "fair_price": 0.60,
                "market_price": 0.45,
                "edge_pct": 0.25,
                "direction": "BUY",
            }
        )
        await redis.zadd(OPPORTUNITY_KEY, {member: 0.25})

        engine = PaperExecutionEngine(
            position_size_usd=settings.position_size_usd,
            max_position_shares=settings.max_position_shares,
            slippage=settings.paper_slippage,
        )
        created = await execute_once(redis, session_factory, engine)
        print(f"created={created}")

        async with session_factory() as session:
            count = await session.scalar(select(func.count()).select_from(Order)) or 0
            latest = (
                await session.execute(select(Order).order_by(Order.id.desc()).limit(1))
            ).scalar_one_or_none()

        if created < 1 or latest is None:
            print("FAIL no paper order created", file=sys.stderr)
            return 1

        print(
            f"orders={count} status={latest.status} side={latest.side} "
            f"qty={latest.quantity} price={latest.price}"
        )
        if latest.status != "filled" or latest.side != "BUY":
            print("FAIL expected filled BUY order", file=sys.stderr)
            return 1

        print("OK execution smoke passed")
        return 0
    finally:
        await close_redis()
        await close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
