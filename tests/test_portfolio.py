import pytest

from services.portfolio.state import apply_fill, compute_unrealized_pnl
from shared.models import PortfolioState


def test_apply_fill_buy_updates_cash_and_inventory() -> None:
    state = PortfolioState(cash=10_000, inventory={}, realized_pnl=0.0, unrealized_pnl=0.0)
    new_state, avg = apply_fill(
        state,
        market_id="1",
        side="BUY",
        quantity=100,
        price=0.50,
    )
    assert new_state.cash == pytest.approx(9_950.0)
    assert new_state.inventory["1"] == 100
    assert avg["1"] == pytest.approx(0.50)


def test_apply_fill_sell_realizes_pnl() -> None:
    state = PortfolioState(
        cash=9_950,
        inventory={"1": 100},
        realized_pnl=0.0,
        unrealized_pnl=0.0,
    )
    new_state, avg = apply_fill(
        state,
        market_id="1",
        side="SELL",
        quantity=100,
        price=0.60,
        avg_costs={"1": 0.50},
    )
    assert new_state.cash == pytest.approx(10_010.0)
    assert "1" not in new_state.inventory
    assert new_state.realized_pnl == pytest.approx(10.0)
    assert "1" not in avg


def test_compute_unrealized_pnl() -> None:
    pnl = compute_unrealized_pnl(
        inventory={"1": 100, "2": 50},
        avg_costs={"1": 0.40, "2": 0.60},
        mids={"1": 0.50, "2": 0.55},
    )
    # 100*(0.5-0.4) + 50*(0.55-0.6) = 10 - 2.5 = 7.5
    assert pnl == pytest.approx(7.5)
