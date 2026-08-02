import json

import pytest

from shared.polymarket_gamma import parse_clob_token_ids
from shared.polymarket_ws import _normalize_ws_message


def test_parse_clob_token_ids_from_string() -> None:
    market = {
        "clobTokenIds": json.dumps(
            [
                "111",
                "222",
            ]
        )
    }
    assert parse_clob_token_ids(market) == ["111", "222"]


def test_parse_clob_token_ids_missing() -> None:
    assert parse_clob_token_ids({}) == []


def test_normalize_ws_message_list_payload() -> None:
    raw = json.dumps([{"event_type": "book", "asset_id": "123"}])
    message = _normalize_ws_message(raw)
    assert message["event_type"] == "book"
    assert message["asset_id"] == "123"


def test_normalize_ws_message_dict_payload() -> None:
    raw = json.dumps({"event_type": "price_change", "asset_id": "123"})
    message = _normalize_ws_message(raw)
    assert message["event_type"] == "price_change"


def test_normalize_ws_message_empty_list_raises() -> None:
    with pytest.raises(ValueError, match="empty"):
        _normalize_ws_message("[]")
