"""Verify risk rejection and portfolio update + pnl snapshot."""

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
from services.portfolio.engine import write_pnl_snapshot
from services.portfolio.state import load_portfolio
from services.risk.engine import RiskEngine
from shared.config import get_settings
from shared.db.models import Opportunity, Order, PnlSnapshot, Position
from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import OPPORTUNITY_KEY, PORTFOLIO_KEY, orderbook_full_key, orderbook_key


async def main() -> int:
    settings = get_settings()
    redis = await get_redis()
    session_factory = get_session_factory()

    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

        await redis.delete(PORTFOLIO_KEY)
        await redis.delete("portfolio:avg_costs")
        await redis.delete("exec:processed_opp_ids")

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
        risk = RiskEngine(
            max_single_position=settings.max_single_position,
            max_total_exposure=settings.max_total_exposure,
            max_concentration=settings.max_concentration,
        )

        created = await execute_once(
            redis,
            session_factory,
            engine,
            risk=risk,
            initial_cash=settings.initial_cash,
        )
        print(f"created={created}")

        portfolio = await load_portfolio(redis, default_cash=settings.initial_cash)
        print(
            f"portfolio cash={portfolio.cash} inventory={portfolio.inventory} "
            f"realized={portfolio.realized_pnl}"
        )

        await write_pnl_snapshot(redis, session_factory, settings)

        async with session_factory() as session:
            orders = await session.scalar(select(func.count()).select_from(Order)) or 0
            positions = await session.scalar(select(func.count()).select_from(Position)) or 0
            pnls = await session.scalar(select(func.count()).select_from(PnlSnapshot)) or 0

        print(f"orders={orders} positions={positions} pnl_snapshots={pnls}")

        if created < 1:
            print("FAIL expected filled order", file=sys.stderr)
            return 1
        if str(market_db_id) not in portfolio.inventory:
            print("FAIL inventory not updated", file=sys.stderr)
            return 1
        if portfolio.cash >= settings.initial_cash:
            print("FAIL cash should decrease after BUY", file=sys.stderr)
            return 1
        if positions < 1 or pnls < 1:
            print("FAIL expected position + pnl snapshot rows", file=sys.stderr)
            return 1

        # Risk rejection: oversized max_single_position=1 should block
        await redis.srem("exec:processed_opp_ids", str(opp_id))
        async with session_factory() as session:
            opp2 = Opportunity(
                market_id=market_db_id,
                fair_price=0.60,
                market_price=0.45,
                edge_pct=0.25,
                direction="BUY",
                detected_at=datetime.now(UTC),
            )
            session.add(opp2)
            await session.commit()
            await session.refresh(opp2)
            opp2_id = opp2.id
        member2 = json.dumps(
            {
                "id": opp2_id,
                "market_db_id": market_db_id,
                "token_id": token_id,
                "fair_price": 0.60,
                "market_price": 0.45,
                "edge_pct": 0.25,
                "direction": "BUY",
            }
        )
        await redis.zadd(OPPORTUNITY_KEY, {member2: 0.25})
        strict = RiskEngine(max_single_position=1)
        rejected = await execute_once(
            redis,
            session_factory,
            engine,
            risk=strict,
            initial_cash=settings.initial_cash,
        )
        print(f"strict_risk_created={rejected}")
        if rejected != 0:
            print("FAIL expected risk rejection", file=sys.stderr)
            return 1

        print("OK portfolio/risk smoke passed")
        return 0
    finally:
        await close_redis()
        await close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
