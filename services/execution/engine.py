from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from services.execution.paper import PaperExecutionEngine, PaperOrderResult
from services.portfolio.state import (
    apply_fill,
    load_portfolio,
    save_portfolio,
    upsert_position_row,
)
from services.portfolio.engine import load_avg_costs, save_avg_costs
from services.pricing.engine import load_order_book
from services.risk.engine import ProposedOrder, RiskEngine
from shared.db.models import Order
from shared.redis_keys import OPPORTUNITY_KEY

logger = logging.getLogger(__name__)

PROCESSED_OPP_KEY = "exec:processed_opp_ids"


async def fetch_actionable_opportunities(redis: Any, *, limit: int = 50) -> list[dict[str, Any]]:
    """Highest-edge opportunities first."""
    rows = await redis.zrevrange(OPPORTUNITY_KEY, 0, limit - 1, withscores=False)
    opps: list[dict[str, Any]] = []
    for raw in rows:
        try:
            text = raw.decode() if isinstance(raw, bytes) else raw
            payload = json.loads(text)
            if isinstance(payload, dict):
                opps.append(payload)
        except (json.JSONDecodeError, AttributeError, TypeError):
            continue
    return opps


async def already_processed(redis: Any, opportunity_id: int) -> bool:
    return bool(await redis.sismember(PROCESSED_OPP_KEY, str(opportunity_id)))


async def mark_processed(redis: Any, opportunity_id: int) -> None:
    await redis.sadd(PROCESSED_OPP_KEY, str(opportunity_id))


async def persist_order(session: AsyncSession, result: PaperOrderResult) -> Order:
    price = result.fill_price if result.fill_price is not None else result.limit_price
    row = Order(
        opportunity_id=result.opportunity_id,
        side=result.side,
        quantity=result.quantity,
        price=price,
        status=result.status,
        filled_at=result.filled_at,
    )
    session.add(row)
    await session.flush()
    return row


async def process_opportunity(
    redis: Any,
    session: AsyncSession,
    engine: PaperExecutionEngine,
    opp: dict[str, Any],
    *,
    risk: RiskEngine | None = None,
    initial_cash: float = 10_000.0,
) -> Order | None:
    opp_id = opp.get("id")
    if opp_id is None:
        logger.debug("skip opportunity without db id")
        return None
    opp_id = int(opp_id)

    if await already_processed(redis, opp_id):
        return None

    token_id = str(opp.get("token_id") or "")
    side = str(opp.get("direction") or "")
    market_price = float(opp.get("market_price") or 0)
    market_db_id = opp.get("market_db_id")
    if not token_id or side not in {"BUY", "SELL"} or market_price <= 0:
        await mark_processed(redis, opp_id)
        return None
    if market_db_id is None:
        logger.debug("skip opportunity %s without market_db_id", opp_id)
        return None
    market_key = str(int(market_db_id))

    book = await load_order_book(redis, token_id)
    if book is None:
        logger.debug("no book for token %s — leave opportunity pending", token_id)
        return None

    # Size first so risk sees the actual proposed quantity
    result = engine.submit_order(
        opportunity_id=opp_id,
        side=side,
        market_price=market_price,
        book=book,
    )
    if result.quantity <= 0:
        await mark_processed(redis, opp_id)
        return None

    if risk is not None:
        portfolio = await load_portfolio(redis, default_cash=initial_cash)
        proposed = ProposedOrder(
            market_id=market_key,
            side=result.side,
            quantity=result.quantity,
            price=result.fill_price or result.limit_price,
        )
        mids = {market_key: book.mid}
        if not risk.check(proposed, portfolio, mids=mids):
            logger.info("risk rejected opp=%s %s qty=%s", opp_id, result.side, result.quantity)
            await mark_processed(redis, opp_id)
            return None

    row = await persist_order(session, result)

    if result.status == "filled" and result.fill_price is not None:
        portfolio = await load_portfolio(redis, default_cash=initial_cash)
        avg_costs = await load_avg_costs(redis)
        portfolio, avg_costs = apply_fill(
            portfolio,
            market_id=market_key,
            side=result.side,
            quantity=result.quantity,
            price=result.fill_price,
            avg_costs=avg_costs,
        )
        await save_portfolio(redis, portfolio)
        await save_avg_costs(redis, avg_costs)
        await upsert_position_row(
            session,
            market_db_id=int(market_db_id),
            quantity=portfolio.inventory.get(market_key, 0),
            avg_cost=avg_costs.get(market_key),
        )

    await mark_processed(redis, opp_id)
    logger.info(
        "paper order opp=%s %s qty=%s status=%s price=%s",
        opp_id,
        result.side,
        result.quantity,
        result.status,
        result.fill_price or result.limit_price,
    )
    return row


async def execute_once(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    engine: PaperExecutionEngine,
    *,
    risk: RiskEngine | None = None,
    initial_cash: float = 10_000.0,
    limit: int = 50,
) -> int:
    opps = await fetch_actionable_opportunities(redis, limit=limit)
    created = 0
    async with session_factory() as session:
        for opp in opps:
            try:
                row = await process_opportunity(
                    redis,
                    session,
                    engine,
                    opp,
                    risk=risk,
                    initial_cash=initial_cash,
                )
                if row is not None:
                    created += 1
            except Exception:
                logger.exception("failed processing opportunity %s", opp.get("id"))
        if created:
            await session.commit()
    return created


async def run_execution_loop(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    engine: PaperExecutionEngine,
    *,
    risk: RiskEngine | None = None,
    initial_cash: float = 10_000.0,
    poll_ms: int = 500,
) -> None:
    interval = max(poll_ms, 50) / 1000.0
    while True:
        n = await execute_once(
            redis,
            session_factory,
            engine,
            risk=risk,
            initial_cash=initial_cash,
        )
        if n:
            logger.info("created %d paper orders", n)
        await asyncio.sleep(interval)
