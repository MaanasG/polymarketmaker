import json

import pytest

from services.order_book.book import OrderBook
from services.pricing.engine import load_order_book, price_all, price_token
from services.pricing.models import (
    FixedFairModel,
    LaggedMidpointModel,
    MidpointModel,
    SportsbookModel,
    get_pricing_model,
)
from shared.redis_keys import fair_price_key, orderbook_full_key, orderbook_key


def test_midpoint_model() -> None:
    book = OrderBook.from_full(
        "t1",
        {
            "bids": [{"price": "0.40", "size": "1"}],
            "asks": [{"price": "0.60", "size": "1"}],
        },
    )
    assert MidpointModel().fair_price(book) == pytest.approx(0.50)


def test_sportsbook_model_requires_context() -> None:
    book = OrderBook("t2")
    with pytest.raises(ValueError, match="sportsbook_implied_prob"):
        SportsbookModel().fair_price(book, {})


def test_sportsbook_model_uses_context() -> None:
    book = OrderBook("t3")
    assert SportsbookModel().fair_price(book, {"sportsbook_implied_prob": 0.62}) == 0.62


def test_get_pricing_model() -> None:
    assert get_pricing_model("midpoint").name == "midpoint"
    assert get_pricing_model("Sportsbook").name == "sportsbook"
    assert get_pricing_model("lagged_midpoint").name == "lagged_midpoint"
    assert get_pricing_model("fixed").name == "fixed"
    with pytest.raises(ValueError, match="unknown pricing model"):
        get_pricing_model("ml")


def test_lagged_midpoint_requires_prev() -> None:
    book = OrderBook("t")
    with pytest.raises(ValueError, match="prev_mid"):
        LaggedMidpointModel().fair_price(book, {})


def test_lagged_midpoint_uses_prev() -> None:
    book = OrderBook.from_full(
        "t",
        {"bids": [{"price": "0.4", "size": "1"}], "asks": [{"price": "0.6", "size": "1"}]},
    )
    assert LaggedMidpointModel().fair_price(book, {"prev_mid": 0.42}) == 0.42


def test_fixed_fair_model() -> None:
    book = OrderBook("t")
    assert FixedFairModel(0.55).fair_price(book) == 0.55
    assert FixedFairModel(0.55).fair_price(book, {"fair_price": 0.7}) == 0.7


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}
        self.hashes: dict[str, dict[bytes, bytes]] = {}

    async def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    async def hgetall(self, key: str) -> dict[bytes, bytes]:
        return dict(self.hashes.get(key, {}))

    async def hset(self, key: str, mapping: dict[bytes, bytes] | None = None) -> int:
        bucket = self.hashes.setdefault(key, {})
        assert mapping is not None
        bucket.update(mapping)
        return len(mapping)

    async def scan_iter(self, match: str = "*", count: int = 10):
        # Minimal stub — tests inject discover results via patched discover_token_ids
        if False:
            yield match


@pytest.mark.asyncio
async def test_load_order_book_from_full() -> None:
    redis = FakeRedis()
    redis.values[orderbook_full_key("tok")] = json.dumps(
        {
            "bids": [{"price": "0.3", "size": "1"}],
            "asks": [{"price": "0.7", "size": "1"}],
        }
    ).encode()
    book = await load_order_book(redis, "tok")
    assert book is not None
    assert book.mid == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_load_order_book_from_hash_fallback() -> None:
    redis = FakeRedis()
    redis.hashes[orderbook_key("tok")] = {
        b"best_bid": b"0.41",
        b"best_ask": b"0.59",
    }
    book = await load_order_book(redis, "tok")
    assert book is not None
    assert book.best_bid == 0.41
    assert book.best_ask == 0.59
    assert book.mid == pytest.approx(0.50)


@pytest.mark.asyncio
async def test_price_token_writes_fair_hash() -> None:
    redis = FakeRedis()
    redis.values[orderbook_full_key("tok")] = json.dumps(
        {
            "bids": [{"price": "0.44", "size": "2"}],
            "asks": [{"price": "0.56", "size": "2"}],
        }
    ).encode()

    fair = await price_token(redis, "tok", MidpointModel())
    assert fair == pytest.approx(0.50)
    stored = redis.hashes[fair_price_key("tok")]
    assert float(stored[b"fair_price"]) == pytest.approx(0.50)
    assert stored[b"model"] == b"midpoint"
    assert b"updated_at" in stored


@pytest.mark.asyncio
async def test_price_all_counts_priced_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = FakeRedis()
    redis.values[orderbook_full_key("a")] = json.dumps(
        {"bids": [{"price": "0.4", "size": "1"}], "asks": [{"price": "0.6", "size": "1"}]}
    ).encode()
    redis.values[orderbook_full_key("b")] = json.dumps(
        {"bids": [{"price": "0.2", "size": "1"}], "asks": [{"price": "0.8", "size": "1"}]}
    ).encode()

    async def fake_discover(_redis: FakeRedis) -> list[str]:
        return ["a", "b"]

    monkeypatch.setattr("services.pricing.engine.discover_token_ids", fake_discover)
    count = await price_all(redis, MidpointModel())
    assert count == 2
    assert fair_price_key("a") in redis.hashes
    assert fair_price_key("b") in redis.hashes
