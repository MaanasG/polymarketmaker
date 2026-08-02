from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from services.portfolio.state import (
    compute_unrealized_pnl,
    load_portfolio,
    save_portfolio,
)
from shared.config import Settings
from shared.db.models import PnlSnapshot
from shared.redis_keys import fair_price_key, orderbook_key

logger = logging.getLogger(__name__)

AVG_COST_KEY = "portfolio:avg_costs"


async def load_avg_costs(redis: Any) -> dict[str, float]:
    raw = await redis.hgetall(AVG_COST_KEY)
    result: dict[str, float] = {}
    for key, val in raw.items():
        k = key.decode() if isinstance(key, bytes) else str(key)
        v = val.decode() if isinstance(val, bytes) else str(val)
        try:
            result[k] = float(v)
        except ValueError:
            continue
    return result


async def save_avg_costs(redis: Any, avg_costs: dict[str, float]) -> None:
    if not avg_costs:
        await redis.delete(AVG_COST_KEY)
        return
    mapping = {k.encode(): str(v).encode() for k, v in avg_costs.items()}
    await redis.delete(AVG_COST_KEY)
    await redis.hset(AVG_COST_KEY, mapping=mapping)


async def mark_prices_for_inventory(redis: Any, inventory: dict[str, int]) -> dict[str, float]:
    mids: dict[str, float] = {}
    for market_id in inventory:
        # Prefer fair mid, then order book mid/best
        fair = await redis.hget(fair_price_key(market_id), b"mid")
        if fair is not None:
            mids[market_id] = float(fair)
            continue
        # inventory keys are market_db_id strings — mids may also come from token books
        # callers can pass token-based mids; here we only have market ids
        ob = await redis.hgetall(orderbook_key(market_id))
        mid = ob.get(b"mid")
        if mid is not None:
            mids[market_id] = float(mid)
            continue
        bid = ob.get(b"best_bid")
        ask = ob.get(b"best_ask")
        if bid is not None and ask is not None:
            mids[market_id] = (float(bid) + float(ask)) / 2
    return mids


async def refresh_unrealized(redis: Any, settings: Settings) -> None:
    state = await load_portfolio(redis, default_cash=settings.initial_cash)
    avg_costs = await load_avg_costs(redis)
    mids = await mark_prices_for_inventory(redis, state.inventory)
    unrealized = compute_unrealized_pnl(state.inventory, avg_costs, mids)
    updated = state.model_copy(update={"unrealized_pnl": unrealized})
    await save_portfolio(redis, updated)


async def write_pnl_snapshot(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    await refresh_unrealized(redis, settings)
    state = await load_portfolio(redis, default_cash=settings.initial_cash)
    async with session_factory() as session:
        session.add(
            PnlSnapshot(
                realized_pnl=state.realized_pnl,
                unrealized_pnl=state.unrealized_pnl,
                cash=state.cash,
                snapped_at=datetime.now(UTC),
            )
        )
        await session.commit()
    logger.info(
        "pnl snapshot cash=%.2f realized=%.2f unrealized=%.2f",
        state.cash,
        state.realized_pnl,
        state.unrealized_pnl,
    )


async def run_portfolio_loop(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    interval_seconds: int = 60,
) -> None:
    # Ensure portfolio key exists
    state = await load_portfolio(redis, default_cash=settings.initial_cash)
    await save_portfolio(redis, state)

    while True:
        try:
            await write_pnl_snapshot(redis, session_factory, settings)
        except Exception:
            logger.exception("portfolio snapshot failed")
        await asyncio.sleep(max(interval_seconds, 5))
