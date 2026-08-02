import json

import pytest

from services.order_book.book import OrderBook
from services.order_book.engine import enrich_token, token_id_from_full_key
from shared.redis_keys import orderbook_full_key, orderbook_key


def test_order_book_best_bid_ask_spread_mid() -> None:
    book = OrderBook.from_full(
        "tok1",
        {
            "bids": [{"price": "0.40", "size": "10"}, {"price": "0.39", "size": "5"}],
            "asks": [{"price": "0.60", "size": "8"}, {"price": "0.61", "size": "3"}],
        },
    )
    assert book.best_bid == 0.40
    assert book.best_ask == 0.60
    assert book.spread == pytest.approx(0.20)
    assert book.mid == pytest.approx(0.50)


def test_order_book_empty_sides() -> None:
    book = OrderBook.from_full("tok2", {"bids": [], "asks": []})
    assert book.best_bid == 0.0
    assert book.best_ask == 1.0
    assert book.spread == 1.0
    assert book.mid == 0.5


def test_order_book_one_sided_mid() -> None:
    bids_only = OrderBook.from_full("tok3", {"bids": [{"price": "0.42", "size": "1"}], "asks": []})
    asks_only = OrderBook.from_full("tok4", {"bids": [], "asks": [{"price": "0.58", "size": "1"}]})
    assert bids_only.mid == 0.42
    assert asks_only.mid == 0.58


def test_order_book_depth_sorted_and_truncated() -> None:
    book = OrderBook.from_full(
        "tok5",
        {
            "bids": [
                {"price": "0.41", "size": "1"},
                {"price": "0.45", "size": "2"},
                {"price": "0.43", "size": "3"},
            ],
            "asks": [
                {"price": "0.55", "size": "4"},
                {"price": "0.52", "size": "5"},
                {"price": "0.58", "size": "6"},
            ],
        },
    )
    depth = book.depth(levels=2)
    assert depth["bids"] == [[0.45, 2.0], [0.43, 3.0]]
    assert depth["asks"] == [[0.52, 5.0], [0.55, 4.0]]


def test_to_redis_mapping_includes_mid_and_depth() -> None:
    book = OrderBook.from_full(
        "tok6",
        {
            "bids": [{"price": "0.44", "size": "1"}],
            "asks": [{"price": "0.56", "size": "1"}],
        },
    )
    mapping = book.to_redis_mapping(levels=5)
    assert float(mapping[b"mid"]) == pytest.approx(0.50)
    depth = json.loads(mapping[b"depth"].decode())
    assert depth["bids"][0] == [0.44, 1.0]
    assert depth["asks"][0] == [0.56, 1.0]


def test_token_id_from_full_key() -> None:
    assert token_id_from_full_key("ob:abc123:full") == "abc123"
    assert token_id_from_full_key(b"ob:xyz:full") == "xyz"
    assert token_id_from_full_key("ob:abc") is None
    assert token_id_from_full_key("market:abc:meta") is None


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}
        self.hashes: dict[str, dict[bytes, bytes]] = {}

    async def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    async def hset(self, key: str, mapping: dict[bytes, bytes] | None = None) -> int:
        bucket = self.hashes.setdefault(key, {})
        assert mapping is not None
        bucket.update(mapping)
        return len(mapping)


@pytest.mark.asyncio
async def test_enrich_token_writes_mid_and_depth() -> None:
    redis = FakeRedis()
    token_id = "tok7"
    redis.values[orderbook_full_key(token_id)] = json.dumps(
        {
            "bids": [{"price": "0.30", "size": "10"}],
            "asks": [{"price": "0.70", "size": "12"}],
        }
    ).encode()

    book = await enrich_token(redis, token_id, depth_levels=5)
    assert book is not None
    enriched = redis.hashes[orderbook_key(token_id)]
    assert float(enriched[b"mid"]) == pytest.approx(0.50)
    assert float(enriched[b"best_bid"]) == 0.30
    assert float(enriched[b"best_ask"]) == 0.70
    assert b"depth" in enriched
    assert b"enriched_at" in enriched


@pytest.mark.asyncio
async def test_enrich_token_missing_full_returns_none() -> None:
    redis = FakeRedis()
    assert await enrich_token(redis, "missing") is None
