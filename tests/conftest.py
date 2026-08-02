from typing import Any

import pytest

from shared.polymarket_gamma import fetch_active_markets, parse_clob_token_ids


@pytest.fixture
def sample_book() -> dict[str, Any]:
    return {
        "market": "0xabc",
        "asset_id": "123",
        "bids": [{"price": "0.45", "size": "100"}, {"price": "0.44", "size": "50"}],
        "asks": [{"price": "0.55", "size": "80"}, {"price": "0.56", "size": "40"}],
    }


@pytest.fixture
def sample_market() -> dict[str, Any]:
    return {
        "condition_id": "0xabc",
        "question": "Will it rain?",
        "active": True,
        "closed": False,
        "tokens": [
            {"token_id": "111", "outcome": "Yes"},
            {"token_id": "222", "outcome": "No"},
        ],
    }


@pytest.fixture
async def active_token_id() -> str:
    markets = await fetch_active_markets(limit=5)
    for market in markets:
        token_ids = parse_clob_token_ids(market)
        if token_ids:
            return token_ids[0]
    pytest.skip("no active token id available from gamma API")
