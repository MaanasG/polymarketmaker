from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from shared.config import Settings
from shared.db.models import Market
from shared.polymarket_gamma import fetch_active_markets, parse_clob_token_ids
from shared.redis_keys import market_cache_key
from services.market_data.registry import TokenRegistry

logger = logging.getLogger(__name__)


def _parse_outcomes(market: dict[str, Any]) -> list[str]:
    raw = market.get("outcomes")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except json.JSONDecodeError:
            return []
    if isinstance(raw, list):
        return [str(x) for x in raw]
    return []


def _category_from_market(market: dict[str, Any]) -> str | None:
    tags = market.get("tags")
    if isinstance(tags, list) and tags:
        first = tags[0]
        if isinstance(first, dict):
            return str(first.get("label") or first.get("slug") or "") or None
        return str(first)
    return None


async def upsert_market(session: AsyncSession, market: dict[str, Any]) -> Market:
    condition_id = str(market.get("conditionId") or market.get("condition_id") or "")
    if not condition_id:
        raise ValueError("market missing conditionId")

    question = str(market.get("question") or "")
    category = _category_from_market(market)
    active = bool(market.get("active", True)) and not bool(market.get("closed", False))

    stmt = (
        insert(Market)
        .values(
            polymarket_id=condition_id,
            name=question,
            category=category,
            active=active,
        )
        .on_conflict_do_update(
            index_elements=["polymarket_id"],
            set_={
                "name": question,
                "category": category,
                "active": active,
            },
        )
        .returning(Market)
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is not None:
        return row

    # Fallback for drivers that don't return on conflict
    existing = await session.scalar(
        select(Market).where(Market.polymarket_id == condition_id)
    )
    if existing is None:
        raise RuntimeError(f"failed to upsert market {condition_id}")
    return existing


async def bootstrap_markets(
    redis: Any,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> TokenRegistry:
    """Seed Postgres + Redis from Gamma active markets; return token registry."""
    limit = settings.curated_market_limit
    gamma_markets = await fetch_active_markets(limit=limit)
    registry = TokenRegistry()

    async with session_factory() as session:
        for market in gamma_markets:
            token_ids = parse_clob_token_ids(market)
            if len(token_ids) < 2:
                continue

            db_market = await upsert_market(session, market)
            condition_id = db_market.polymarket_id
            outcomes = _parse_outcomes(market)

            await redis.hset(
                market_cache_key(condition_id),
                mapping={
                    b"question": (db_market.name or "").encode(),
                    b"category": (db_market.category or "").encode(),
                    b"active": b"1" if db_market.active else b"0",
                    b"db_id": str(db_market.id).encode(),
                    b"token_ids": json.dumps(token_ids).encode(),
                    b"outcomes": json.dumps(outcomes).encode(),
                },
            )

            for token_id in token_ids:
                registry.register(token_id, db_market.id, condition_id)

        await session.commit()

    logger.info(
        "Bootstrapped %d markets / %d tokens (limit=%d)",
        len(set(registry.token_to_condition_id.values())),
        len(registry.token_ids),
        limit,
    )
    return registry
