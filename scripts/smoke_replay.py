"""Run ReplayEngine against live Postgres snapshots (if any)."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime, timedelta

from shared.config import get_settings
from shared.db.session import close_db, get_session_factory
from shared.replay.engine import ReplayEngine


async def main() -> int:
    settings = get_settings()
    factory = get_session_factory()
    end = datetime.now(UTC)
    start = end - timedelta(days=7)

    engine = ReplayEngine(
        strategy="lagged_midpoint",
        initial_cash=settings.initial_cash,
        min_edge=settings.min_edge_pct,
        max_spread=settings.max_spread,
        min_liquidity=settings.min_liquidity,
        position_size_usd=settings.position_size_usd,
        max_position_shares=settings.max_position_shares,
        slippage=settings.paper_slippage,
    )

    async with factory() as session:
        snaps = await engine.load_snapshots(session, start, end)
        print(f"snapshots_loaded={len(snaps)} window={start.isoformat()}..{end.isoformat()}")
        result = engine.replay_snapshots(snaps)
        # Determinism check
        again = engine.replay_snapshots(snaps)
        if (
            again.final_pnl != result.final_pnl
            or len(again.trades) != len(result.trades)
        ):
            print("FAIL non-deterministic replay", file=sys.stderr)
            return 1

    print(
        f"OK replay trade_count={len(result.trades)} "
        f"final_pnl={result.final_pnl} sharpe={result.sharpe}"
    )
    await close_db()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
