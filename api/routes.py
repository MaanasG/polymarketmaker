from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import get_db, get_redis
from api.schemas import (
    MarketOut,
    OpportunityOut,
    OrderOut,
    PnlOut,
    PositionOut,
    ReplayOut,
    ReplayRequest,
    TradeRecordOut,
)
from services.portfolio.state import load_portfolio
from services.risk.engine import RiskEngine
from shared.config import get_settings
from shared.db.models import Opportunity, Order, PnlSnapshot
from shared.redis_keys import OPPORTUNITY_KEY
from shared.replay.engine import ReplayEngine

router = APIRouter()


def _decode_hash(raw: dict[bytes, bytes]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, val in raw.items():
        k = key.decode() if isinstance(key, bytes) else str(key)
        v = val.decode() if isinstance(val, bytes) else str(val)
        out[k] = v
    return out


@router.get("/markets", response_model=list[MarketOut])
async def list_markets(redis: Redis = Depends(get_redis)) -> list[MarketOut]:
    markets: list[MarketOut] = []
    async for key in redis.scan_iter(match="market:*:meta", count=200):
        raw_key = key.decode() if isinstance(key, bytes) else key
        meta = _decode_hash(await redis.hgetall(key))
        condition_id = raw_key[len("market:") : -len(":meta")]
        token_ids: list[str] = []
        if meta.get("token_ids"):
            try:
                token_ids = [str(t) for t in json.loads(meta["token_ids"])]
            except json.JSONDecodeError:
                token_ids = []
        db_id = int(meta["db_id"]) if meta.get("db_id") else None
        markets.append(
            MarketOut(
                condition_id=condition_id,
                question=meta.get("question"),
                category=meta.get("category") or None,
                active=meta.get("active", "1") in {"1", "true", "True"},
                db_id=db_id,
                token_ids=token_ids,
            )
        )
    markets.sort(key=lambda m: m.condition_id)
    return markets


@router.get("/opportunities", response_model=list[OpportunityOut])
async def list_opportunities(
    min_edge: float = Query(0.05, ge=0.0),
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
) -> list[OpportunityOut]:
    stmt = (
        select(Opportunity)
        .where(Opportunity.edge_pct >= min_edge)
        .order_by(Opportunity.detected_at.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [
        OpportunityOut(
            id=row.id,
            market_id=row.market_id,
            fair_price=float(row.fair_price) if row.fair_price is not None else None,
            market_price=float(row.market_price) if row.market_price is not None else None,
            edge_pct=float(row.edge_pct) if row.edge_pct is not None else None,
            direction=row.direction,
            detected_at=row.detected_at,
        )
        for row in rows
    ]


@router.get("/positions", response_model=PositionOut)
async def get_positions(redis: Redis = Depends(get_redis)) -> PositionOut:
    settings = get_settings()
    state = await load_portfolio(redis, default_cash=settings.initial_cash)
    return PositionOut(
        cash=state.cash,
        inventory=state.inventory,
        realized_pnl=state.realized_pnl,
        unrealized_pnl=state.unrealized_pnl,
    )


@router.get("/pnl", response_model=PnlOut)
async def get_pnl(db: AsyncSession = Depends(get_db)) -> PnlOut:
    stmt = select(PnlSnapshot).order_by(PnlSnapshot.snapped_at.desc()).limit(1)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        return PnlOut()
    return PnlOut(
        id=row.id,
        realized_pnl=float(row.realized_pnl) if row.realized_pnl is not None else None,
        unrealized_pnl=float(row.unrealized_pnl) if row.unrealized_pnl is not None else None,
        cash=float(row.cash) if row.cash is not None else None,
        snapped_at=row.snapped_at,
    )


@router.get("/orders", response_model=list[OrderOut])
async def list_orders(
    status: str = Query("filled"),
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
) -> list[OrderOut]:
    stmt = select(Order).order_by(Order.id.desc()).limit(limit)
    if status:
        stmt = stmt.where(Order.status == status)
    rows = (await db.execute(stmt)).scalars().all()
    return [
        OrderOut(
            id=row.id,
            opportunity_id=row.opportunity_id,
            side=row.side,
            quantity=row.quantity,
            price=float(row.price) if row.price is not None else None,
            status=row.status,
            submitted_at=row.submitted_at,
            filled_at=row.filled_at,
        )
        for row in rows
    ]


@router.get("/opportunities/live")
async def live_opportunities(
    min_edge: float = Query(0.05, ge=0.0),
    limit: int = Query(50, ge=1, le=200),
    redis: Redis = Depends(get_redis),
) -> list[dict[str, Any]]:
    """Actionable opportunities from Redis sorted set."""
    rows = await redis.zrevrange(OPPORTUNITY_KEY, 0, limit - 1, withscores=True)
    out: list[dict[str, Any]] = []
    for member, score in rows:
        if float(score) < min_edge:
            continue
        try:
            text = member.decode() if isinstance(member, bytes) else member
            payload = json.loads(text)
            if isinstance(payload, dict):
                payload["score"] = float(score)
                out.append(payload)
        except (json.JSONDecodeError, AttributeError, TypeError):
            continue
    return out


@router.post("/replay", response_model=ReplayOut)
async def replay(
    body: ReplayRequest,
    db: AsyncSession = Depends(get_db),
) -> ReplayOut:
    if body.end < body.start:
        raise HTTPException(status_code=400, detail="end must be >= start")

    settings = get_settings()
    try:
        engine = ReplayEngine(
            strategy=body.strategy,
            initial_cash=settings.initial_cash,
            min_edge=body.min_edge,
            max_spread=settings.max_spread,
            min_liquidity=settings.min_liquidity,
            position_size_usd=settings.position_size_usd,
            max_position_shares=settings.max_position_shares,
            slippage=settings.paper_slippage,
            risk=RiskEngine(
                max_single_position=settings.max_single_position,
                max_total_exposure=settings.max_total_exposure,
                max_concentration=settings.max_concentration,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    result = await engine.replay(
        db,
        body.start,
        body.end,
        market_ids=body.market_ids,
    )
    return ReplayOut(
        final_pnl=result.final_pnl,
        trade_count=len(result.trades),
        sharpe=result.sharpe,
        trades=[
            TradeRecordOut(
                market_id=t.market_id,
                side=t.side,
                quantity=t.quantity,
                price=t.price,
                filled_at=t.filled_at,
            )
            for t in result.trades
        ],
    )
