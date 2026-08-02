"""Deterministic ReplayEngine tests over fixture snapshots."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from services.pricing.models import FixedFairModel, LaggedMidpointModel, MidpointModel
from services.risk.engine import RiskEngine
from shared.replay.engine import ReplayEngine, SnapshotRow

FIXTURE = Path(__file__).parent / "fixtures" / "replay_snapshots.json"


def _load_fixture() -> list[SnapshotRow]:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rows: list[SnapshotRow] = []
    for item in raw:
        rows.append(
            SnapshotRow(
                market_key=str(item["market_key"]),
                token_id=str(item["token_id"]),
                best_bid=float(item["best_bid"]),
                best_ask=float(item["best_ask"]),
                snapshot_at=datetime.fromisoformat(
                    item["snapshot_at"].replace("Z", "+00:00")
                ),
                volume=float(item["volume"]) if item.get("volume") is not None else None,
            )
        )
    return rows


@pytest.fixture
def snapshots() -> list[SnapshotRow]:
    return _load_fixture()


def test_fixed_fair_replay_deterministic(snapshots: list[SnapshotRow]) -> None:
    engine = ReplayEngine(
        strategy=FixedFairModel(0.55),
        initial_cash=10_000.0,
        min_edge=0.05,
        position_size_usd=50.0,
        slippage=0.01,
        risk=RiskEngine(
            max_single_position=500,
            max_total_exposure=50_000.0,
            max_concentration=1.0,
        ),
    )
    a = engine.replay_snapshots(snapshots)
    b = engine.replay_snapshots(snapshots)
    assert a.final_pnl == b.final_pnl
    assert len(a.trades) == len(b.trades)
    assert len(a.trades) >= 1
    assert a.trades[0].side == "BUY"
    # ask 0.50 < fair 0.55 on first tick
    assert a.trades[0].price == pytest.approx(0.51)  # ask + slip
    assert a.trades[0].filled_at == snapshots[0].snapshot_at


def test_lagged_midpoint_fixture_trade_count(snapshots: list[SnapshotRow]) -> None:
    """
    t0 mid=0.49 (seed)
    t1 ask=0.40 < fair 0.49 → BUY
    t2 bid=0.58 > fair 0.39 → SELL
    """
    engine = ReplayEngine(
        strategy=LaggedMidpointModel(),
        initial_cash=10_000.0,
        min_edge=0.05,
        position_size_usd=50.0,
        slippage=0.01,
        risk=RiskEngine(
            max_single_position=500,
            max_total_exposure=50_000.0,
            max_concentration=1.0,
        ),
    )
    result = engine.replay_snapshots(snapshots)
    assert len(result.trades) == 2
    assert result.trades[0].side == "BUY"
    assert result.trades[1].side == "SELL"
    assert result.final_pnl != 0.0
    # Re-run for determinism
    again = engine.replay_snapshots(snapshots)
    assert again.final_pnl == result.final_pnl
    assert [(t.side, t.quantity, t.price) for t in again.trades] == [
        (t.side, t.quantity, t.price) for t in result.trades
    ]


def test_midpoint_model_finds_no_edges(snapshots: list[SnapshotRow]) -> None:
    engine = ReplayEngine(strategy=MidpointModel(), min_edge=0.01)
    result = engine.replay_snapshots(snapshots)
    assert result.trades == []
    assert result.final_pnl == 0.0


def test_risk_blocks_oversized_replay(snapshots: list[SnapshotRow]) -> None:
    engine = ReplayEngine(
        strategy=FixedFairModel(0.55),
        position_size_usd=50.0,
        risk=RiskEngine(
            max_single_position=1,  # tiny
            max_total_exposure=50_000.0,
            max_concentration=1.0,
        ),
    )
    result = engine.replay_snapshots(snapshots)
    assert result.trades == []


def test_empty_snapshots() -> None:
    engine = ReplayEngine(strategy=FixedFairModel(0.5))
    result = engine.replay_snapshots([])
    assert result.trades == []
    assert result.final_pnl == 0.0
    assert result.sharpe is None


def test_snapshot_at_timezone_aware(snapshots: list[SnapshotRow]) -> None:
    assert snapshots[0].snapshot_at.tzinfo is not None
    assert snapshots[0].snapshot_at.astimezone(UTC).hour == 12
