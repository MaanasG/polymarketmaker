from datetime import UTC, datetime

import pytest

from shared.models import (
    MarketSnapshot,
    Opportunity,
    Order,
    PortfolioState,
    ReplayResult,
    TokenBook,
    TradeRecord,
)


def test_token_book_from_order_book(sample_book: dict) -> None:
    book = TokenBook.from_order_book("123", "Yes", sample_book)
    assert book.token_id == "123"
    assert book.outcome == "Yes"
    assert book.best_bid == 0.45
    assert book.best_ask == 0.55
    assert book.spread == pytest.approx(0.10)


def test_token_book_empty_sides() -> None:
    book = TokenBook.from_order_book("123", "Yes", {})
    assert book.best_bid == 0.0
    assert book.best_ask == 1.0
    assert book.spread == 1.0


def test_market_snapshot_from_market_and_books(
    sample_market: dict,
    sample_book: dict,
) -> None:
    snapshot = MarketSnapshot.from_market_and_books(
        sample_market,
        {"111": sample_book, "222": sample_book},
    )
    assert snapshot.market_id == "0xabc"
    assert snapshot.question == "Will it rain?"
    assert snapshot.yes.token_id == "111"
    assert snapshot.no.token_id == "222"
    assert snapshot.yes.best_bid == 0.45
    assert snapshot.no.best_ask == 0.55


def test_market_snapshot_requires_two_tokens(sample_market: dict) -> None:
    sample_market["tokens"] = [{"token_id": "111", "outcome": "Yes"}]
    with pytest.raises(ValueError, match="at least two"):
        MarketSnapshot.from_market_and_books(sample_market, {})


def test_opportunity_direction_literal() -> None:
    opp = Opportunity(
        market_id="0x1",
        fair_price=0.6,
        market_price=0.5,
        edge_pct=0.1,
        direction="BUY",
    )
    assert opp.direction == "BUY"


def test_portfolio_state() -> None:
    state = PortfolioState(
        cash=10_000.0,
        inventory={"0x1": 100},
        realized_pnl=50.0,
        unrealized_pnl=25.0,
    )
    assert state.inventory["0x1"] == 100


def test_replay_result() -> None:
    result = ReplayResult(
        final_pnl=120.5,
        trades=[
            TradeRecord(
                market_id="0x1",
                side="BUY",
                quantity=10,
                price=0.5,
                filled_at=datetime.now(UTC),
            )
        ],
        sharpe=1.2,
    )
    assert len(result.trades) == 1
    assert result.sharpe == 1.2


def test_order_defaults() -> None:
    order = Order(opportunity_id=1, side="SELL", quantity=5, price=0.7)
    assert order.status == "submitted"
