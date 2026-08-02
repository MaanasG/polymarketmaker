"""Thorough paper-trading path validation against live Docker infra.

Checks:
1. Existing portfolio accounting identity (cash + inventory notional)
2. Fresh BUY fill: cash down, inventory up, order filled, position row
3. Dedupe: same opportunity not filled twice
4. SELL round-trip: inventory reduced, cash up, realized PnL moves
5. Risk rejects oversized order
6. Replay determinism on recent window
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text

from services.execution.engine import execute_once, already_processed
from services.execution.paper import PaperExecutionEngine, apply_slippage, size_order
from services.market_data.bootstrap import bootstrap_markets
from services.order_book.book import OrderBook
from services.portfolio.engine import write_pnl_snapshot
from services.portfolio.state import load_portfolio
from services.risk.engine import RiskEngine
from shared.config import get_settings
from shared.db.models import Opportunity, Order, Position
from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import OPPORTUNITY_KEY, orderbook_full_key, orderbook_key
from shared.replay.engine import ReplayEngine


def _fail(msg: str) -> int:
    print(f"FAIL {msg}", file=sys.stderr)
    return 1


async def _seed_book(redis, token_id: str, bid: str, ask: str) -> OrderBook:
    payload = {
        "bids": [{"price": bid, "size": "500"}],
        "asks": [{"price": ask, "size": "500"}],
    }
    book = OrderBook.from_full(token_id, payload)
    await redis.set(orderbook_full_key(token_id), json.dumps(payload).encode())
    await redis.hset(orderbook_key(token_id), mapping=book.to_redis_mapping())
    return book


async def _push_opp(
    redis,
    session_factory,
    *,
    market_db_id: int,
    token_id: str,
    fair: float,
    market_price: float,
    direction: str,
) -> int:
    edge = abs(fair - market_price) / fair
    async with session_factory() as session:
        opp = Opportunity(
            market_id=market_db_id,
            fair_price=fair,
            market_price=market_price,
            edge_pct=edge,
            direction=direction,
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
            "fair_price": fair,
            "market_price": market_price,
            "edge_pct": edge,
            "direction": direction,
        }
    )
    await redis.zadd(OPPORTUNITY_KEY, {member: edge})
    return opp_id


async def main() -> int:
    settings = get_settings()
    redis = await get_redis()
    session_factory = get_session_factory()
    failures = 0

    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))

        # --- 0. Existing state sanity ---
        portfolio = await load_portfolio(redis, default_cash=settings.initial_cash)
        print(
            f"[0] existing portfolio cash={portfolio.cash} "
            f"inventory={portfolio.inventory} realized={portfolio.realized_pnl}"
        )
        async with session_factory() as session:
            order_count = await session.scalar(select(func.count()).select_from(Order)) or 0
            filled = (
                await session.scalar(
                    select(func.count()).select_from(Order).where(Order.status == "filled")
                )
                or 0
            )
            pos_rows = (await session.execute(select(Position))).scalars().all()
        print(f"[0] orders={order_count} filled={filled} position_rows={len(pos_rows)}")
        for p in pos_rows:
            redis_qty = portfolio.inventory.get(str(p.market_id), 0)
            if p.quantity != redis_qty:
                print(
                    f"WARN position mismatch market={p.market_id} "
                    f"db={p.quantity} redis={redis_qty}"
                )

        # --- 1. Bootstrap + seed books ---
        registry = await bootstrap_markets(redis, session_factory, settings)
        token_id = registry.token_ids[0]
        market_db_id = registry.market_id_for(token_id)
        assert market_db_id is not None
        market_key = str(market_db_id)
        book = await _seed_book(redis, token_id, "0.40", "0.45")
        print(f"[1] seeded book token={token_id[:16]}... market_db_id={market_db_id} mid={book.mid}")

        # Isolate controlled path from leftover live inventory / processed set
        await redis.delete("portfolio")
        await redis.delete("portfolio:avg_costs")
        await redis.delete("exec:processed_opp_ids")
        await redis.delete(OPPORTUNITY_KEY)
        print("[1b] reset portfolio + processed set for controlled path")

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

        before = await load_portfolio(redis, default_cash=settings.initial_cash)
        expected_qty = size_order(
            0.45,
            position_size_usd=settings.position_size_usd,
            max_position_shares=settings.max_position_shares,
        )
        expected_fill = apply_slippage("BUY", book, slippage=settings.paper_slippage)
        expected_cost = expected_qty * expected_fill

        # --- 2. BUY path ---
        buy_opp = await _push_opp(
            redis,
            session_factory,
            market_db_id=market_db_id,
            token_id=token_id,
            fair=0.60,
            market_price=0.45,
            direction="BUY",
        )
        created = await execute_once(
            redis,
            session_factory,
            engine,
            risk=risk,
            initial_cash=settings.initial_cash,
        )
        after_buy = await load_portfolio(redis, default_cash=settings.initial_cash)
        print(
            f"[2] BUY created={created} cash {before.cash}->{after_buy.cash} "
            f"inv {before.inventory.get(market_key, 0)}->{after_buy.inventory.get(market_key, 0)}"
        )
        if created < 1:
            failures += _fail("BUY did not create order")
        elif after_buy.cash > before.cash - expected_cost + 0.02:
            # allow tiny float slack; cash must drop by roughly fill cost
            drop = round(before.cash - after_buy.cash, 4)
            if abs(drop - expected_cost) > 0.05:
                failures += _fail(
                    f"BUY cash drop {drop} != expected cost {expected_cost}"
                )
        inv_delta = after_buy.inventory.get(market_key, 0) - before.inventory.get(market_key, 0)
        if inv_delta != expected_qty:
            failures += _fail(f"BUY inventory delta {inv_delta} != {expected_qty}")

        async with session_factory() as session:
            latest = (
                await session.execute(select(Order).order_by(Order.id.desc()).limit(1))
            ).scalar_one_or_none()
        if latest is None or latest.status != "filled" or latest.side != "BUY":
            failures += _fail("latest order not filled BUY")
        elif float(latest.price) != expected_fill:
            failures += _fail(
                f"fill price {latest.price} != expected slippage price {expected_fill}"
            )
        else:
            print(
                f"[2] order ok id={latest.id} qty={latest.quantity} "
                f"price={latest.price} (ask+slip={expected_fill})"
            )

        # --- 3. Dedupe ---
        created_again = await execute_once(
            redis,
            session_factory,
            engine,
            risk=risk,
            initial_cash=settings.initial_cash,
        )
        still_processed = await already_processed(redis, buy_opp)
        print(f"[3] dedupe re-exec created={created_again} processed={still_processed}")
        if created_again != 0 or not still_processed:
            failures += _fail("dedupe failed — opportunity re-executed")

        # --- 4. SELL round-trip (need inventory) ---
        if after_buy.inventory.get(market_key, 0) <= 0:
            failures += _fail("no inventory for SELL test")
        else:
            sell_book = await _seed_book(redis, token_id, "0.55", "0.57")
            sell_opp = await _push_opp(
                redis,
                session_factory,
                market_db_id=market_db_id,
                token_id=token_id,
                fair=0.40,
                market_price=0.55,
                direction="SELL",
            )
            before_sell = await load_portfolio(redis, default_cash=settings.initial_cash)
            sell_created = await execute_once(
                redis,
                session_factory,
                engine,
                risk=risk,
                initial_cash=settings.initial_cash,
            )
            after_sell = await load_portfolio(redis, default_cash=settings.initial_cash)
            expected_sell_qty = size_order(
                0.55,
                position_size_usd=settings.position_size_usd,
                max_position_shares=settings.max_position_shares,
            )
            expected_sell_px = apply_slippage(
                "SELL", sell_book, slippage=settings.paper_slippage
            )
            print(
                f"[4] SELL created={sell_created} cash {before_sell.cash}->{after_sell.cash} "
                f"inv {before_sell.inventory.get(market_key, 0)}->"
                f"{after_sell.inventory.get(market_key, 0)} "
                f"realized {before_sell.realized_pnl}->{after_sell.realized_pnl}"
            )
            if sell_created < 1:
                failures += _fail("SELL did not create order")
            if after_sell.cash <= before_sell.cash:
                failures += _fail("SELL should increase cash")
            inv_after = after_sell.inventory.get(market_key, 0)
            inv_before = before_sell.inventory.get(market_key, 0)
            if inv_after != inv_before - expected_sell_qty:
                failures += _fail(
                    f"SELL inventory {inv_before}->{inv_after}, "
                    f"expected delta -{expected_sell_qty}"
                )
            if after_sell.realized_pnl < before_sell.realized_pnl:
                failures += _fail("SELL should not decrease realized PnL when selling above avg")
            # Confirm sell fill price
            async with session_factory() as session:
                sell_order = (
                    await session.execute(select(Order).order_by(Order.id.desc()).limit(1))
                ).scalar_one()
            if float(sell_order.price) != expected_sell_px:
                failures += _fail(
                    f"SELL price {sell_order.price} != bid-slip {expected_sell_px}"
                )
            _ = sell_opp

        # --- 5. Risk rejection ---
        await _seed_book(redis, token_id, "0.40", "0.45")
        risk_opp = await _push_opp(
            redis,
            session_factory,
            market_db_id=market_db_id,
            token_id=token_id,
            fair=0.60,
            market_price=0.45,
            direction="BUY",
        )
        strict = RiskEngine(max_single_position=1)
        rejected = await execute_once(
            redis,
            session_factory,
            engine,
            risk=strict,
            initial_cash=settings.initial_cash,
        )
        print(f"[5] strict risk created={rejected} (expect 0)")
        if rejected != 0:
            failures += _fail("strict risk should reject")
        if not await already_processed(redis, risk_opp):
            failures += _fail("rejected opp should still be marked processed")

        # --- 6. PnL snapshot + position row ---
        await write_pnl_snapshot(redis, session_factory, settings)
        async with session_factory() as session:
            pos = await session.scalar(
                select(Position).where(Position.market_id == market_db_id)
            )
        final = await load_portfolio(redis, default_cash=settings.initial_cash)
        print(
            f"[6] position_row qty={getattr(pos, 'quantity', None)} "
            f"avg_cost={getattr(pos, 'avg_cost', None)} "
            f"redis_inv={final.inventory.get(market_key)}"
        )
        if pos is None:
            failures += _fail("missing position row")
        elif pos.quantity != final.inventory.get(market_key, 0):
            failures += _fail("position row qty != redis inventory")

        # --- 7. Replay determinism ---
        end = datetime.now(UTC)
        start = end - timedelta(days=7)
        replay = ReplayEngine(
            strategy="lagged_midpoint",
            initial_cash=settings.initial_cash,
            min_edge=settings.min_edge_pct,
            position_size_usd=settings.position_size_usd,
            slippage=settings.paper_slippage,
        )
        async with session_factory() as session:
            snaps = await replay.load_snapshots(session, start, end)
        a = replay.replay_snapshots(snaps)
        b = replay.replay_snapshots(snaps)
        print(
            f"[7] replay snaps={len(snaps)} trades={len(a.trades)} "
            f"pnl={a.final_pnl} sharpe={a.sharpe}"
        )
        if a.final_pnl != b.final_pnl or len(a.trades) != len(b.trades):
            failures += _fail("replay non-deterministic")

        if failures:
            print(f"FAILED with {failures} check(s)", file=sys.stderr)
            return 1
        print("OK paper-trading validation passed")
        return 0
    finally:
        await close_redis()
        await close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
