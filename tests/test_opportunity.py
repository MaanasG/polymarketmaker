import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.opportunity.detect import detect_opportunities, top_of_book_liquidity_usd
from services.opportunity.engine import (
    push_redis_opportunity,
    read_fair_price,
    resolve_market_db_id,
    scan_once,
)
from services.order_book.book import OrderBook
from shared.redis_keys import OPPORTUNITY_KEY, fair_price_key


def _book(token_id: str, bid: float, ask: float, size: float = 500.0) -> OrderBook:
    return OrderBook.from_full(
        token_id,
        {
            "bids": [{"price": str(bid), "size": str(size)}],
            "asks": [{"price": str(ask), "size": str(size)}],
        },
    )


def test_top_of_book_liquidity() -> None:
    book = _book("t", 0.4, 0.6, size=100)
    assert top_of_book_liquidity_usd(book) == pytest.approx(0.4 * 100 + 0.6 * 100)


def test_detect_buy_below_fair() -> None:
    book = _book("t1", 0.40, 0.45, size=300)
    opps = detect_opportunities(book, fair_price=0.55, max_spread=0.3, min_liquidity=100)
    assert len(opps) == 1
    assert opps[0].direction == "BUY"
    assert opps[0].market_price == 0.45
    assert opps[0].edge_pct == pytest.approx((0.55 - 0.45) / 0.55)


def test_detect_sell_above_fair() -> None:
    book = _book("t2", 0.60, 0.65, size=300)
    opps = detect_opportunities(book, fair_price=0.50, max_spread=0.3, min_liquidity=100)
    assert len(opps) == 1
    assert opps[0].direction == "SELL"
    assert opps[0].market_price == 0.60


def test_detect_skips_wide_spread() -> None:
    book = _book("t3", 0.20, 0.80, size=1000)
    assert detect_opportunities(book, 0.55, max_spread=0.3, min_liquidity=100) == []


def test_detect_skips_low_liquidity() -> None:
    book = _book("t4", 0.40, 0.45, size=1)
    assert detect_opportunities(book, 0.55, max_spread=0.3, min_liquidity=100) == []


def test_midpoint_fair_produces_no_edge() -> None:
    """Same-book mid cannot be crossed by bid/ask — expected for MidpointModel."""
    book = _book("t5", 0.40, 0.60, size=500)
    mid = book.mid
    assert detect_opportunities(book, mid, max_spread=0.3, min_liquidity=100) == []


class FakeRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[bytes, bytes]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self._scan_keys: list[str] = []

    async def hget(self, key: str, field: bytes) -> bytes | None:
        return self.hashes.get(key, {}).get(field)

    async def hgetall(self, key: str) -> dict[bytes, bytes]:
        return dict(self.hashes.get(key, {}))

    async def scan_iter(self, match: str = "*", count: int = 10):
        for key in self._scan_keys:
            if match.endswith("*"):
                prefix = match[:-1]
                if key.startswith(prefix.replace("*", "")) or True:
                    # simple glob: fair:* or market:*:meta
                    if match == "fair:*" and key.startswith("fair:"):
                        yield key
                    elif match == "market:*:meta" and key.startswith("market:") and key.endswith(":meta"):
                        yield key
            else:
                yield key

    def pipeline(self) -> "FakePipeline":
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self.redis = redis
        self.ops: list = []

    def zadd(self, key: str, mapping: dict[str, float]) -> "FakePipeline":
        self.ops.append(("zadd", key, mapping))
        return self

    def zremrangebyrank(self, key: str, start: int, end: int) -> "FakePipeline":
        self.ops.append(("zremrangebyrank", key, start, end))
        return self

    async def execute(self) -> list:
        for op in self.ops:
            if op[0] == "zadd":
                _, key, mapping = op
                bucket = self.redis.zsets.setdefault(key, {})
                bucket.update(mapping)
        return []


@pytest.mark.asyncio
async def test_read_fair_price() -> None:
    redis = FakeRedis()
    redis.hashes[fair_price_key("tok")] = {b"fair_price": b"0.55"}
    assert await read_fair_price(redis, "tok") == 0.55


@pytest.mark.asyncio
async def test_resolve_market_db_id() -> None:
    redis = FakeRedis()
    redis._scan_keys = ["market:0xabc:meta"]
    redis.hashes["market:0xabc:meta"] = {
        b"db_id": b"42",
        b"token_ids": json.dumps(["tokA", "tokB"]).encode(),
    }
    assert await resolve_market_db_id(redis, "tokA") == 42
    assert await resolve_market_db_id(redis, "missing") is None


@pytest.mark.asyncio
async def test_push_redis_opportunity() -> None:
    redis = FakeRedis()
    from services.opportunity.detect import DetectedOpportunity

    opp = DetectedOpportunity("tok", 0.55, 0.45, 0.1818, "BUY")
    await push_redis_opportunity(redis, 7, "0xabc", opp, db_id=99)
    assert OPPORTUNITY_KEY in redis.zsets
    members = list(redis.zsets[OPPORTUNITY_KEY].keys())
    assert len(members) == 1
    payload = json.loads(members[0])
    assert payload["direction"] == "BUY"
    assert payload["id"] == 99


@pytest.mark.asyncio
async def test_scan_once_persists_and_pushes(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = FakeRedis()
    redis._scan_keys = ["fair:tok1", "market:0xabc:meta"]
    redis.hashes[fair_price_key("tok1")] = {b"fair_price": b"0.60"}
    redis.hashes["market:0xabc:meta"] = {
        b"db_id": b"11",
        b"token_ids": json.dumps(["tok1"]).encode(),
    }

    book = _book("tok1", 0.40, 0.45, size=400)

    async def fake_load(_redis: FakeRedis, token_id: str) -> OrderBook:
        return book

    monkeypatch.setattr("services.opportunity.engine.load_order_book", fake_load)

    row = MagicMock()
    row.id = 123
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()

    # persist_opportunity is async and returns Opportunity — patch it
    async def fake_persist(_session: AsyncMock, _mid: int, _opp: object) -> MagicMock:
        return row

    monkeypatch.setattr("services.opportunity.engine.persist_opportunity", fake_persist)

    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=None)
    session_factory = MagicMock(return_value=session_cm)

    written = await scan_once(
        redis,
        session_factory,
        min_edge_pct=0.05,
        max_spread=0.3,
        min_liquidity=100,
        persist_all_edges=True,
    )
    assert written == 1
    session.commit.assert_awaited()
    assert OPPORTUNITY_KEY in redis.zsets
