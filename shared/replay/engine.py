from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from services.execution.paper import apply_slippage, size_order
from services.opportunity.detect import detect_opportunities
from services.order_book.book import OrderBook
from services.portfolio.state import apply_fill, compute_unrealized_pnl
from services.pricing.models import PricingModel, get_pricing_model
from services.risk.engine import ProposedOrder, RiskEngine
from shared.db.models import Market, OrderBookSnapshot
from shared.models import PortfolioState, ReplayResult, TradeRecord
from shared.replay import book_from_top_of_book


@dataclass(frozen=True)
class SnapshotRow:
    """Normalized snapshot used by the replay loop (DB or fixtures)."""

    market_key: str
    token_id: str
    best_bid: float | None
    best_ask: float | None
    snapshot_at: datetime
    volume: float | None = None


def _sharpe(equity_curve: Sequence[float]) -> float | None:
    if len(equity_curve) < 3:
        return None
    returns: list[float] = []
    for i in range(1, len(equity_curve)):
        prev = equity_curve[i - 1]
        if prev == 0:
            continue
        returns.append((equity_curve[i] - prev) / prev)
    if len(returns) < 2:
        return None
    stdev = statistics.stdev(returns)
    if stdev == 0:
        return 0.0
    return round(statistics.mean(returns) / stdev * math.sqrt(len(returns)), 6)


def _equity(state: PortfolioState, mids: dict[str, float]) -> float:
    marked = 0.0
    for market_id, qty in state.inventory.items():
        marked += qty * float(mids.get(market_id, 0.5))
    return round(state.cash + marked, 4)


def _try_fill_at(
    side: str,
    limit_price: float,
    book: OrderBook,
    *,
    slippage: float,
    filled_at: datetime,
) -> tuple[str, float | None, datetime | None]:
    fill_price = apply_slippage(side, book, slippage=slippage)
    side_u = side.upper()
    if side_u == "BUY" and book.best_ask <= limit_price:
        return "filled", fill_price, filled_at
    if side_u == "SELL" and book.best_bid >= limit_price:
        return "filled", fill_price, filled_at
    return "pending", None, None


class ReplayEngine:
    """
    Historical paper replay over order_book_snapshots.

    1. Load snapshots in time order
    2. Rebuild OrderBook from top-of-book
    3. Price + detect opportunities
    4. Simulate fills with risk checks
    5. Return final_pnl, trades, sharpe
    """

    def __init__(
        self,
        *,
        strategy: PricingModel | str = "lagged_midpoint",
        risk: RiskEngine | None = None,
        initial_cash: float = 10_000.0,
        min_edge: float = 0.05,
        max_spread: float = 0.3,
        min_liquidity: float = 100.0,
        position_size_usd: float = 50.0,
        max_position_shares: int = 500,
        slippage: float = 0.01,
        level_size: float = 1_000.0,
    ) -> None:
        if isinstance(strategy, str):
            self.strategy = get_pricing_model(strategy)
        else:
            self.strategy = strategy
        self.risk = risk or RiskEngine()
        self.initial_cash = initial_cash
        self.min_edge = min_edge
        self.max_spread = max_spread
        self.min_liquidity = min_liquidity
        self.position_size_usd = position_size_usd
        self.max_position_shares = max_position_shares
        self.slippage = slippage
        self.level_size = level_size

    async def load_snapshots(
        self,
        session: AsyncSession,
        start: datetime,
        end: datetime,
        *,
        market_ids: list[str] | None = None,
    ) -> list[SnapshotRow]:
        stmt = (
            select(OrderBookSnapshot, Market)
            .join(Market, Market.id == OrderBookSnapshot.market_id)
            .where(OrderBookSnapshot.snapshot_at >= start)
            .where(OrderBookSnapshot.snapshot_at <= end)
            .order_by(OrderBookSnapshot.snapshot_at.asc(), OrderBookSnapshot.id.asc())
        )
        if market_ids:
            # Accept polymarket condition ids and/or numeric DB ids
            numeric: list[int] = []
            polymarket: list[str] = []
            for mid in market_ids:
                if mid.isdigit():
                    numeric.append(int(mid))
                else:
                    polymarket.append(mid)
            clauses = []
            if polymarket:
                clauses.append(Market.polymarket_id.in_(polymarket))
            if numeric:
                clauses.append(Market.id.in_(numeric))
            if clauses:
                stmt = stmt.where(or_(*clauses))

        rows = (await session.execute(stmt)).all()
        out: list[SnapshotRow] = []
        for snap, market in rows:
            bid = float(snap.best_bid) if snap.best_bid is not None else None
            ask = float(snap.best_ask) if snap.best_ask is not None else None
            out.append(
                SnapshotRow(
                    market_key=str(market.id),
                    token_id=market.polymarket_id,
                    best_bid=bid,
                    best_ask=ask,
                    snapshot_at=snap.snapshot_at,
                    volume=float(snap.volume) if snap.volume is not None else None,
                )
            )
        return out

    def replay_snapshots(self, snapshots: Sequence[SnapshotRow]) -> ReplayResult:
        state = PortfolioState(
            cash=self.initial_cash,
            inventory={},
            realized_pnl=0.0,
            unrealized_pnl=0.0,
        )
        avg_costs: dict[str, float] = {}
        trades: list[TradeRecord] = []
        equity_curve: list[float] = [self.initial_cash]
        prev_mid: dict[str, float] = {}
        last_mids: dict[str, float] = {}
        opp_seq = 0

        for snap in snapshots:
            book = book_from_top_of_book(
                snap.token_id,
                snap.best_bid,
                snap.best_ask,
                size=self.level_size,
            )
            if not book.bids and not book.asks:
                continue

            context: dict[str, Any] = {"prev_mid": prev_mid.get(snap.market_key)}
            try:
                fair = self.strategy.fair_price(book, context)
            except ValueError:
                prev_mid[snap.market_key] = book.mid
                last_mids[snap.market_key] = book.mid
                continue

            opps = detect_opportunities(
                book,
                fair,
                max_spread=self.max_spread,
                min_liquidity=self.min_liquidity,
            )
            actionable = [o for o in opps if o.edge_pct >= self.min_edge]

            for opp in actionable:
                qty = size_order(
                    opp.market_price,
                    position_size_usd=self.position_size_usd,
                    max_position_shares=self.max_position_shares,
                )
                if qty <= 0:
                    continue

                status, fill_price, filled_at = _try_fill_at(
                    opp.direction,
                    opp.market_price,
                    book,
                    slippage=self.slippage,
                    filled_at=snap.snapshot_at,
                )
                if status != "filled" or fill_price is None or filled_at is None:
                    continue

                proposed = ProposedOrder(
                    market_id=snap.market_key,
                    side=opp.direction,
                    quantity=qty,
                    price=fill_price,
                )
                mids = {**last_mids, snap.market_key: book.mid}
                if not self.risk.check(proposed, state, mids=mids):
                    continue

                opp_seq += 1
                state, avg_costs = apply_fill(
                    state,
                    market_id=snap.market_key,
                    side=opp.direction,
                    quantity=qty,
                    price=fill_price,
                    avg_costs=avg_costs,
                )
                trades.append(
                    TradeRecord(
                        market_id=snap.market_key,
                        side=opp.direction,  # type: ignore[arg-type]
                        quantity=qty,
                        price=fill_price,
                        filled_at=filled_at,
                    )
                )

            prev_mid[snap.market_key] = book.mid
            last_mids[snap.market_key] = book.mid
            state = PortfolioState(
                cash=state.cash,
                inventory=state.inventory,
                realized_pnl=state.realized_pnl,
                unrealized_pnl=compute_unrealized_pnl(
                    state.inventory, avg_costs, last_mids
                ),
            )
            equity_curve.append(_equity(state, last_mids))

        unrealized = compute_unrealized_pnl(state.inventory, avg_costs, last_mids)
        final_pnl = round(state.realized_pnl + unrealized, 4)
        return ReplayResult(
            final_pnl=final_pnl,
            trades=trades,
            sharpe=_sharpe(equity_curve),
        )

    async def replay(
        self,
        session: AsyncSession,
        start: datetime,
        end: datetime,
        *,
        market_ids: list[str] | None = None,
    ) -> ReplayResult:
        snapshots = await self.load_snapshots(
            session, start, end, market_ids=market_ids
        )
        return self.replay_snapshots(snapshots)
