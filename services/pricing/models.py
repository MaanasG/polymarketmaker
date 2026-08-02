from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from services.order_book.book import OrderBook


class PricingModel(ABC):
    """Pluggable fair-value model. Swap implementations without touching downstream."""

    name: str = "base"

    @abstractmethod
    def fair_price(self, book: OrderBook, context: dict[str, Any] | None = None) -> float:
        ...


class MidpointModel(PricingModel):
    """MVP: fair = mid = (best_bid + best_ask) / 2."""

    name = "midpoint"

    def fair_price(self, book: OrderBook, context: dict[str, Any] | None = None) -> float:
        return book.mid


class SportsbookModel(PricingModel):
    """Future: sportsbook-implied probability. Requires context['sportsbook_implied_prob']."""

    name = "sportsbook"

    def fair_price(self, book: OrderBook, context: dict[str, Any] | None = None) -> float:
        context = context or {}
        if "sportsbook_implied_prob" not in context:
            raise ValueError("SportsbookModel requires context['sportsbook_implied_prob']")
        return float(context["sportsbook_implied_prob"])


class LaggedMidpointModel(PricingModel):
    """Fair = previous snapshot mid. First tick raises until prev_mid is available."""

    name = "lagged_midpoint"

    def fair_price(self, book: OrderBook, context: dict[str, Any] | None = None) -> float:
        context = context or {}
        prev = context.get("prev_mid")
        if prev is None:
            raise ValueError("LaggedMidpointModel requires context['prev_mid']")
        return float(prev)


class FixedFairModel(PricingModel):
    """Constant fair (tests / controlled replay). Override via context['fair_price']."""

    name = "fixed"

    def __init__(self, fair: float = 0.5) -> None:
        self._fair = fair

    def fair_price(self, book: OrderBook, context: dict[str, Any] | None = None) -> float:
        context = context or {}
        if "fair_price" in context:
            return float(context["fair_price"])
        return float(self._fair)


def get_pricing_model(name: str) -> PricingModel:
    models: dict[str, type[PricingModel]] = {
        MidpointModel.name: MidpointModel,
        SportsbookModel.name: SportsbookModel,
        LaggedMidpointModel.name: LaggedMidpointModel,
        FixedFairModel.name: FixedFairModel,
    }
    key = name.strip().lower()
    if key not in models:
        raise ValueError(f"unknown pricing model '{name}'; choose from {sorted(models)}")
    return models[key]()
