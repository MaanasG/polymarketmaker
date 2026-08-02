from unittest.mock import AsyncMock, MagicMock

import pytest

from services.execution.engine import (
    fetch_actionable_opportunities,
    process_opportunity,
)
from services.execution.paper import (
    PaperExecutionEngine,
    apply_slippage,
    size_order,
    try_fill,
)
from services.order_book.book import OrderBook


def _book(bid: float, ask: float, size: float = 100.0) -> OrderBook:
    return OrderBook.from_full(
        "tok",
        {
            "bids": [{"price": str(bid), "size": str(size)}],
            "asks": [{"price": str(ask), "size": str(size)}],
        },
    )


def test_size_order() -> None:
    assert size_order(0.50, position_size_usd=50, max_position_shares=500) == 100
    assert size_order(0.01, position_size_usd=50, max_position_shares=500) == 500
    assert size_order(0.0) == 0


def test_apply_slippage() -> None:
    book = _book(0.40, 0.45)
    assert apply_slippage("BUY", book, slippage=0.01) == pytest.approx(0.46)
    assert apply_slippage("SELL", book, slippage=0.01) == pytest.approx(0.39)


def test_try_fill_buy_success() -> None:
    book = _book(0.40, 0.45)
    status, fill_price, filled_at = try_fill("BUY", 0.45, book, slippage=0.01)
    assert status == "filled"
    assert fill_price == pytest.approx(0.46)
    assert filled_at is not None


def test_try_fill_buy_pending_when_ask_moved() -> None:
    book = _book(0.40, 0.50)
    status, fill_price, filled_at = try_fill("BUY", 0.45, book, slippage=0.01)
    assert status == "pending"
    assert fill_price is None
    assert filled_at is None


def test_try_fill_sell_success() -> None:
    book = _book(0.60, 0.65)
    status, fill_price, _ = try_fill("SELL", 0.60, book, slippage=0.01)
    assert status == "filled"
    assert fill_price == pytest.approx(0.59)


def test_paper_engine_submit_buy() -> None:
    engine = PaperExecutionEngine(position_size_usd=50, max_position_shares=500, slippage=0.01)
    result = engine.submit_order(
        opportunity_id=1,
        side="BUY",
        market_price=0.45,
        book=_book(0.40, 0.45),
    )
    assert result.quantity == 111  # int(50/0.45)
    assert result.status == "filled"
    assert result.fill_price == pytest.approx(0.46)


@pytest.mark.asyncio
async def test_fetch_actionable_opportunities() -> None:
    redis = AsyncMock()
    redis.zrevrange = AsyncMock(
        return_value=[
            b'{"id": 1, "direction": "BUY", "token_id": "t", "market_price": 0.4}',
            b"not-json",
        ]
    )
    opps = await fetch_actionable_opportunities(redis, limit=10)
    assert len(opps) == 1
    assert opps[0]["id"] == 1


@pytest.mark.asyncio
async def test_process_opportunity_skips_without_id() -> None:
    redis = AsyncMock()
    session = AsyncMock()
    engine = PaperExecutionEngine()
    assert await process_opportunity(redis, session, engine, {"direction": "BUY"}) is None


@pytest.mark.asyncio
async def test_process_opportunity_creates_filled_order(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = AsyncMock()
    redis.sismember = AsyncMock(return_value=False)
    redis.sadd = AsyncMock()

    book = _book(0.40, 0.45)
    monkeypatch.setattr(
        "services.execution.engine.load_order_book",
        AsyncMock(return_value=book),
    )
    monkeypatch.setattr(
        "services.execution.engine.load_portfolio",
        AsyncMock(
            return_value=__import__("shared.models", fromlist=["PortfolioState"]).PortfolioState(
                cash=10_000,
                inventory={},
                realized_pnl=0.0,
                unrealized_pnl=0.0,
            )
        ),
    )
    monkeypatch.setattr("services.execution.engine.save_portfolio", AsyncMock())
    monkeypatch.setattr("services.execution.engine.load_avg_costs", AsyncMock(return_value={}))
    monkeypatch.setattr("services.execution.engine.save_avg_costs", AsyncMock())
    monkeypatch.setattr("services.execution.engine.upsert_position_row", AsyncMock())

    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()

    engine = PaperExecutionEngine(position_size_usd=50, slippage=0.01)
    row = await process_opportunity(
        redis,
        session,
        engine,
        {
            "id": 42,
            "token_id": "tok",
            "direction": "BUY",
            "market_price": 0.45,
            "market_db_id": 7,
        },
    )
    assert row is not None
    assert row.status == "filled"
    assert row.opportunity_id == 42
    redis.sadd.assert_awaited()
    session.add.assert_called()
