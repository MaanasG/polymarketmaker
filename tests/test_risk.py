import pytest

from services.risk.engine import ProposedOrder, RiskEngine
from shared.models import PortfolioState


def _portfolio(**kwargs: object) -> PortfolioState:
    base = dict(
        cash=10_000.0,
        inventory={},
        realized_pnl=0.0,
        unrealized_pnl=0.0,
    )
    base.update(kwargs)
    return PortfolioState(**base)  # type: ignore[arg-type]


def test_risk_allows_small_buy() -> None:
    risk = RiskEngine()
    order = ProposedOrder(market_id="1", side="BUY", quantity=100, price=0.5)
    assert risk.check(order, _portfolio()) is True


def test_risk_rejects_oversized_position() -> None:
    risk = RiskEngine(max_single_position=500)
    order = ProposedOrder(market_id="1", side="BUY", quantity=100, price=0.5)
    portfolio = _portfolio(inventory={"1": 450})
    assert risk.check(order, portfolio) is False


def test_risk_rejects_total_exposure() -> None:
    risk = RiskEngine(max_total_exposure=100.0)
    order = ProposedOrder(market_id="1", side="BUY", quantity=300, price=0.5)
    assert risk.check(order, _portfolio()) is False


def test_risk_rejects_concentration() -> None:
    risk = RiskEngine(max_concentration=0.10, max_total_exposure=50_000)
    # $50 order into nearly empty portfolio of cash 100 -> high concentration
    order = ProposedOrder(market_id="1", side="BUY", quantity=100, price=0.5)
    portfolio = _portfolio(cash=100.0)
    assert risk.check(order, portfolio) is False


def test_risk_rejects_insufficient_cash() -> None:
    risk = RiskEngine()
    order = ProposedOrder(market_id="1", side="BUY", quantity=100, price=0.5)
    assert risk.check(order, _portfolio(cash=10.0)) is False
