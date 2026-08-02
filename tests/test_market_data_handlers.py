from typing import Any
from unittest.mock import AsyncMock

import pytest

from services.market_data.handlers import (
    handle_book_snapshot,
    handle_price_change,
    process_ws_message,
)
from services.market_data.registry import TokenRegistry
from shared.redis_keys import orderbook_full_key, orderbook_key


class FakePipeline:
    def __init__(self, redis: "FakeRedis") -> None:
        self.redis = redis
        self.ops: list[tuple[str, tuple, dict]] = []

    def hset(self, *args: Any, **kwargs: Any) -> "FakePipeline":
        self.ops.append(("hset", args, kwargs))
        return self

    def set(self, *args: Any, **kwargs: Any) -> "FakePipeline":
        self.ops.append(("set", args, kwargs))
        return self

    async def execute(self) -> list[Any]:
        results = []
        for name, args, kwargs in self.ops:
            method = getattr(self.redis, name)
            results.append(await method(*args, **kwargs))
        return results


class FakeRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[bytes, bytes]] = {}
        self.values: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)

    async def hset(self, key: str, *args: Any, mapping: dict | None = None, **kwargs: Any) -> int:
        bucket = self.hashes.setdefault(key, {})
        if mapping:
            for field, value in mapping.items():
                f = field if isinstance(field, bytes) else str(field).encode()
                v = value if isinstance(value, bytes) else str(value).encode()
                bucket[f] = v
            return len(mapping)
        if args:
            field, value = args[0], args[1]
            f = field if isinstance(field, bytes) else str(field).encode()
            v = value if isinstance(value, bytes) else str(value).encode()
            bucket[f] = v
            return 1
        return 0

    async def hgetall(self, key: str) -> dict[bytes, bytes]:
        return dict(self.hashes.get(key, {}))

    async def hget(self, key: str, field: bytes | str) -> bytes | None:
        f = field if isinstance(field, bytes) else str(field).encode()
        return self.hashes.get(key, {}).get(f)

    async def set(self, key: str, value: bytes | str, ex: int | None = None) -> bool:
        self.values[key] = value if isinstance(value, bytes) else str(value).encode()
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def hincrbyfloat(self, key: str, field: bytes | str, amount: float) -> float:
        f = field if isinstance(field, bytes) else str(field).encode()
        bucket = self.hashes.setdefault(key, {})
        current = float(bucket.get(f, b"0"))
        new_val = current + amount
        bucket[f] = str(new_val).encode()
        return new_val


@pytest.mark.asyncio
async def test_handle_book_snapshot_writes_hash_and_full_book() -> None:
    redis = FakeRedis()
    msg = {
        "asset_id": "tok1",
        "bids": [{"price": "0.40", "size": "10"}, {"price": "0.39", "size": "5"}],
        "asks": [{"price": "0.60", "size": "8"}, {"price": "0.61", "size": "3"}],
    }
    await handle_book_snapshot(msg, redis)

    book = redis.hashes[orderbook_key("tok1")]
    assert float(book[b"best_bid"]) == 0.40
    assert float(book[b"best_ask"]) == 0.60
    assert float(book[b"spread"]) == pytest.approx(0.20)
    assert b"updated_at" in book
    assert orderbook_full_key("tok1") in redis.values
    assert redis.ttls[orderbook_full_key("tok1")] == 300


@pytest.mark.asyncio
async def test_handle_book_snapshot_empty_sides() -> None:
    redis = FakeRedis()
    await handle_book_snapshot({"asset_id": "tok2", "bids": [], "asks": []}, redis)
    book = redis.hashes[orderbook_key("tok2")]
    assert float(book[b"best_bid"]) == 0.0
    assert float(book[b"best_ask"]) == 1.0


@pytest.mark.asyncio
async def test_handle_price_change_updates_spread() -> None:
    redis = FakeRedis()
    await handle_book_snapshot(
        {
            "asset_id": "tok3",
            "bids": [{"price": "0.45", "size": "1"}],
            "asks": [{"price": "0.55", "size": "1"}],
        },
        redis,
    )
    await handle_price_change(
        {"asset_id": "tok3", "side": "BUY", "price": "0.48"},
        redis,
    )
    book = redis.hashes[orderbook_key("tok3")]
    assert float(book[b"best_bid"]) == 0.48
    assert float(book[b"spread"]) == pytest.approx(0.07)


@pytest.mark.asyncio
async def test_process_ws_message_raw_book_without_event_type() -> None:
    redis = FakeRedis()
    await process_ws_message(
        {
            "asset_id": "tok4",
            "bids": [{"price": "0.2", "size": "1"}],
            "asks": [{"price": "0.8", "size": "1"}],
        },
        redis,
    )
    assert orderbook_key("tok4") in redis.hashes


@pytest.mark.asyncio
async def test_process_ws_message_price_change_event() -> None:
    redis = FakeRedis()
    await handle_book_snapshot(
        {
            "asset_id": "tok5",
            "bids": [{"price": "0.3", "size": "1"}],
            "asks": [{"price": "0.7", "size": "1"}],
        },
        redis,
    )
    await process_ws_message(
        {"event_type": "price_change", "asset_id": "tok5", "side": "SELL", "price": "0.65"},
        redis,
    )
    assert float(redis.hashes[orderbook_key("tok5")][b"best_ask"]) == 0.65


def test_token_registry_register_and_lookup() -> None:
    registry = TokenRegistry()
    registry.register("t1", 10, "0xabc")
    registry.register("t2", 10, "0xabc")
    assert registry.market_id_for("t1") == 10
    assert registry.token_ids == ["t1", "t2"]
    assert registry.token_to_condition_id["t2"] == "0xabc"
