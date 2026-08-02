from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.market_data.bootstrap import _parse_outcomes, bootstrap_markets
from shared.config import Settings


def test_parse_outcomes_json_string() -> None:
    assert _parse_outcomes({"outcomes": '["Yes", "No"]'}) == ["Yes", "No"]


def test_parse_outcomes_list() -> None:
    assert _parse_outcomes({"outcomes": ["Yes", "No"]}) == ["Yes", "No"]


@pytest.mark.asyncio
async def test_bootstrap_markets_registers_tokens() -> None:
    gamma_market = {
        "conditionId": "0xcond",
        "question": "Will it rain?",
        "active": True,
        "closed": False,
        "clobTokenIds": '["111", "222"]',
        "outcomes": '["Yes", "No"]',
        "tags": [{"label": "Weather"}],
    }

    redis = AsyncMock()
    redis.hset = AsyncMock()

    db_market = MagicMock()
    db_market.id = 7
    db_market.polymarket_id = "0xcond"
    db_market.name = "Will it rain?"
    db_market.category = "Weather"
    db_market.active = True

    session = AsyncMock()
    session.commit = AsyncMock()
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=None)
    session_factory = MagicMock(return_value=session_cm)

    settings = Settings(curated_market_limit=5)

    with (
        patch(
            "services.market_data.bootstrap.fetch_active_markets",
            AsyncMock(return_value=[gamma_market]),
        ),
        patch(
            "services.market_data.bootstrap.upsert_market",
            AsyncMock(return_value=db_market),
        ),
    ):
        registry = await bootstrap_markets(redis, session_factory, settings)

    assert registry.token_ids == ["111", "222"]
    assert registry.market_id_for("111") == 7
    redis.hset.assert_awaited()
    session.commit.assert_awaited()
