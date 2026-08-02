from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from services.opportunity.detect import DetectedOpportunity, detect_opportunities
from services.pricing.engine import load_order_book
from shared.db.models import Opportunity
from shared.redis_keys import OPPORTUNITY_KEY, fair_price_key

logger = logging.getLogger(__name__)

REDIS_OPP_MAX_LEN = 200


async def discover_priced_tokens(redis: Any) -> list[str]:
    token_ids: list[str] = []
    async for key in redis.scan_iter(match="fair:*", count=200):
        raw = key.decode() if isinstance(key, bytes) else key
        token_id = raw[len("fair:") :]
        if token_id:
            token_ids.append(token_id)
    return token_ids


async def resolve_market_db_id(redis: Any, token_id: str) -> int | None:
    async for key in redis.scan_iter(match="market:*:meta", count=200):
        meta = await redis.hgetall(key)
        raw_ids = meta.get(b"token_ids")
        raw_db_id = meta.get(b"db_id")
        if not raw_ids or not raw_db_id:
            continue
        try:
            token_ids = json.loads(raw_ids.decode())
        except (json.JSONDecodeError, AttributeError):
            continue
        if token_id in token_ids:
            return int(raw_db_id)
    return None


async def read_fair_price(redis: Any, token_id: str) -> float | None:
    raw = await redis.hget(fair_price_key(token_id), b"fair_price")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


async def persist_opportunity(
    session: AsyncSession,
    market_db_id: int,
    opp: DetectedOpportunity,
) -> Opportunity:
    row = Opportunity(
        market_id=market_db_id,
        fair_price=round(opp.fair_price, 4),
        market_price=round(opp.market_price, 4),
        edge_pct=round(opp.edge_pct, 4),
        direction=opp.direction,
        detected_at=datetime.now(UTC),
    )
    session.add(row)
    await session.flush()
    return row


async def push_redis_opportunity(
    redis: Any,
    market_db_id: int,
    condition_id: str | None,
    opp: DetectedOpportunity,
    *,
    db_id: int | None = None,
) -> None:
    member = json.dumps(
        {
            "id": db_id,
            "market_db_id": market_db_id,
            "market_id": condition_id,
            "token_id": opp.token_id,
            "fair_price": opp.fair_price,
            "market_price": opp.market_price,
            "edge_pct": opp.edge_pct,
            "direction": opp.direction,
            "detected_at": datetime.now(UTC).isoformat(),
        }
    )
    pipe = redis.pipeline()
    pipe.zadd(OPPORTUNITY_KEY, {member: float(opp.edge_pct)})
    pipe.zremrangebyrank(OPPORTUNITY_KEY, 0, -(REDIS_OPP_MAX_LEN + 1))
    await pipe.execute()


async def condition_id_for_token(redis: Any, token_id: str) -> str | None:
    async for key in redis.scan_iter(match="market:*:meta", count=200):
        raw_key = key.decode() if isinstance(key, bytes) else key
        meta = await redis.hgetall(key)
        raw_ids = meta.get(b"token_ids")
        if not raw_ids:
            continue
        try:
            token_ids = json.loads(raw_ids.decode())
        except (json.JSONDecodeError, AttributeError):
            continue
        if token_id in token_ids:
            # market:{condition_id}:meta
            prefix = "market:"
            suffix = ":meta"
            if raw_key.startswith(prefix) and raw_key.endswith(suffix):
                return raw_key[len(prefix) : -len(suffix)]
    return None


async def scan_once(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    min_edge_pct: float,
    max_spread: float,
    min_liquidity: float,
    persist_all_edges: bool = True,
) -> int:
    """Scan priced tokens; persist edges; push actionable ones to Redis.

    Returns number of opportunities written to Postgres.
    """
    token_ids = await discover_priced_tokens(redis)
    written = 0

    async with session_factory() as session:
        for token_id in token_ids:
            try:
                fair = await read_fair_price(redis, token_id)
                if fair is None:
                    continue
                book = await load_order_book(redis, token_id)
                if book is None:
                    continue

                opps = detect_opportunities(
                    book,
                    fair,
                    max_spread=max_spread,
                    min_liquidity=min_liquidity,
                )
                if not opps:
                    continue

                market_db_id = await resolve_market_db_id(redis, token_id)
                if market_db_id is None:
                    logger.debug("no market db_id for token %s — skip persist", token_id)
                    continue

                condition_id = await condition_id_for_token(redis, token_id)

                for opp in opps:
                    should_persist = persist_all_edges or opp.edge_pct >= min_edge_pct
                    db_row_id: int | None = None
                    if should_persist:
                        row = await persist_opportunity(session, market_db_id, opp)
                        db_row_id = row.id
                        written += 1

                    if opp.edge_pct >= min_edge_pct:
                        await push_redis_opportunity(
                            redis,
                            market_db_id,
                            condition_id,
                            opp,
                            db_id=db_row_id,
                        )
            except Exception:
                logger.exception("opportunity scan failed for token %s", token_id)

        if written:
            await session.commit()

    return written


async def run_opportunity_loop(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    poll_ms: int = 500,
    min_edge_pct: float = 0.05,
    max_spread: float = 0.3,
    min_liquidity: float = 100.0,
    persist_all_edges: bool = True,
) -> None:
    interval = max(poll_ms, 50) / 1000.0
    while True:
        count = await scan_once(
            redis,
            session_factory,
            min_edge_pct=min_edge_pct,
            max_spread=max_spread,
            min_liquidity=min_liquidity,
            persist_all_edges=persist_all_edges,
        )
        if count:
            logger.info("persisted %d opportunities", count)
        await asyncio.sleep(interval)
