from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.models import Position
from shared.models import PortfolioState
from shared.redis_keys import PORTFOLIO_KEY, position_key


async def load_portfolio(redis: Any, *, default_cash: float = 10_000.0) -> PortfolioState:
    raw = await redis.hgetall(PORTFOLIO_KEY)
    if not raw:
        return PortfolioState(
            cash=default_cash,
            inventory={},
            realized_pnl=0.0,
            unrealized_pnl=0.0,
        )

    def _get(field: bytes, default: str = "0") -> str:
        val = raw.get(field)
        if val is None:
            return default
        return val.decode() if isinstance(val, bytes) else str(val)

    inventory_raw = _get(b"inventory", "{}")
    try:
        inventory = {str(k): int(v) for k, v in json.loads(inventory_raw).items()}
    except (json.JSONDecodeError, TypeError, ValueError):
        inventory = {}

    return PortfolioState(
        cash=float(_get(b"cash", str(default_cash))),
        inventory=inventory,
        realized_pnl=float(_get(b"realized_pnl", "0")),
        unrealized_pnl=float(_get(b"unrealized_pnl", "0")),
    )


async def save_portfolio(redis: Any, state: PortfolioState) -> None:
    await redis.hset(
        PORTFOLIO_KEY,
        mapping={
            b"cash": str(state.cash).encode(),
            b"inventory": json.dumps(state.inventory).encode(),
            b"realized_pnl": str(state.realized_pnl).encode(),
            b"unrealized_pnl": str(state.unrealized_pnl).encode(),
            b"updated_at": datetime.now(UTC).isoformat().encode(),
        },
    )
    # Mirror per-market position hashes
    for market_id, qty in state.inventory.items():
        await redis.hset(
            position_key(market_id),
            mapping={
                b"qty": str(qty).encode(),
                b"updated_at": datetime.now(UTC).isoformat().encode(),
            },
        )


def apply_fill(
    state: PortfolioState,
    *,
    market_id: str,
    side: str,
    quantity: int,
    price: float,
    avg_costs: dict[str, float] | None = None,
) -> tuple[PortfolioState, dict[str, float]]:
    """Apply a filled paper trade. Returns (new_state, updated avg_costs)."""
    avg_costs = dict(avg_costs or {})
    cash = state.cash
    inventory = dict(state.inventory)
    realized = state.realized_pnl
    current = inventory.get(market_id, 0)
    avg = avg_costs.get(market_id, 0.0)
    side_u = side.upper()

    if side_u == "BUY":
        cost = quantity * price
        cash -= cost
        new_qty = current + quantity
        if new_qty != 0:
            avg_costs[market_id] = ((avg * current) + cost) / new_qty if current else price
        inventory[market_id] = new_qty
    elif side_u == "SELL":
        proceeds = quantity * price
        cash += proceeds
        # Realize vs avg cost for closed portion
        closed = min(quantity, abs(current)) if current > 0 else 0
        if closed and current > 0:
            realized += (price - avg) * closed
        new_qty = current - quantity
        if new_qty == 0:
            inventory.pop(market_id, None)
            avg_costs.pop(market_id, None)
        else:
            inventory[market_id] = new_qty
    else:
        raise ValueError(f"invalid side {side}")

    return (
        PortfolioState(
            cash=round(cash, 4),
            inventory=inventory,
            realized_pnl=round(realized, 4),
            unrealized_pnl=state.unrealized_pnl,
        ),
        avg_costs,
    )


def compute_unrealized_pnl(
    inventory: dict[str, int],
    avg_costs: dict[str, float],
    mids: dict[str, float],
) -> float:
    total = 0.0
    for market_id, qty in inventory.items():
        mid = mids.get(market_id)
        avg = avg_costs.get(market_id)
        if mid is None or avg is None:
            continue
        total += qty * (mid - avg)
    return round(total, 4)


async def upsert_position_row(
    session: AsyncSession,
    *,
    market_db_id: int,
    quantity: int,
    avg_cost: float | None,
) -> None:
    existing = await session.scalar(
        select(Position).where(Position.market_id == market_db_id)
    )
    if existing is None:
        session.add(
            Position(
                market_id=market_db_id,
                quantity=quantity,
                avg_cost=avg_cost,
                updated_at=datetime.now(UTC),
            )
        )
    else:
        existing.quantity = quantity
        existing.avg_cost = avg_cost
        existing.updated_at = datetime.now(UTC)
