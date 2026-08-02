from __future__ import annotations

from dataclasses import dataclass

from shared.models import PortfolioState


@dataclass(frozen=True)
class ProposedOrder:
    market_id: str
    side: str
    quantity: int
    price: float


class RiskEngine:
    def __init__(
        self,
        *,
        max_single_position: int = 500,
        max_total_exposure: float = 5_000.0,
        max_concentration: float = 0.30,
    ) -> None:
        self.max_single_position = max_single_position
        self.max_total_exposure = max_total_exposure
        self.max_concentration = max_concentration

    def check(
        self,
        order: ProposedOrder,
        portfolio: PortfolioState,
        *,
        mids: dict[str, float] | None = None,
    ) -> bool:
        """Return True if order passes all risk guardrails."""
        mids = mids or {}
        side = order.side.upper()
        current = portfolio.inventory.get(order.market_id, 0)
        delta = order.quantity if side == "BUY" else -order.quantity
        new_pos = current + delta

        if abs(new_pos) > self.max_single_position:
            return False

        # Projected inventory after fill
        projected = dict(portfolio.inventory)
        if new_pos == 0:
            projected.pop(order.market_id, None)
        else:
            projected[order.market_id] = new_pos

        def _mark(market_id: str, fallback: float) -> float:
            return float(mids.get(market_id, fallback))

        total_exposure = 0.0
        for market_id, qty in projected.items():
            mark = _mark(market_id, order.price if market_id == order.market_id else 0.5)
            total_exposure += abs(qty) * mark

        if total_exposure > self.max_total_exposure:
            return False

        if projected:
            portfolio_value = max(portfolio.cash + total_exposure, 1e-9)
            order_exposure = abs(projected.get(order.market_id, 0)) * order.price
            if order_exposure / portfolio_value > self.max_concentration:
                return False

        # Cash check for buys
        if side == "BUY" and portfolio.cash < order.quantity * order.price:
            return False

        return True
