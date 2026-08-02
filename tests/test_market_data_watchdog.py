import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from services.market_data.watchdog import staleness_watchdog
from shared.redis_keys import orderbook_key


class WatchRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[bytes, bytes]] = {}

    async def hget(self, key: str, field: bytes) -> bytes | None:
        return self.hashes.get(key, {}).get(field)

    async def hset(self, key: str, field: bytes | None = None, value: bytes | None = None, mapping: dict | None = None) -> int:
        bucket = self.hashes.setdefault(key, {})
        if mapping:
            bucket.update(mapping)
            return len(mapping)
        assert field is not None and value is not None
        bucket[field] = value
        return 1


@pytest.mark.asyncio
async def test_staleness_watchdog_marks_stale() -> None:
    redis = WatchRedis()
    old = (datetime.now(UTC) - timedelta(seconds=60)).isoformat().encode()
    redis.hashes[orderbook_key("tok")] = {b"updated_at": old}

    task = asyncio.create_task(
        staleness_watchdog(
            redis,
            ["tok"],
            threshold_seconds=30,
            interval_seconds=0.05,
        )
    )
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert redis.hashes[orderbook_key("tok")].get(b"stale") == b"1"
