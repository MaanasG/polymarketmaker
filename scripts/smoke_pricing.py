"""One-shot pricing smoke against live Redis."""

import asyncio

from services.pricing.engine import price_all
from services.pricing.models import MidpointModel
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import fair_price_key


async def main() -> None:
    redis = await get_redis()
    n = await price_all(redis, MidpointModel())
    print("priced", n)

    sample_key = None
    async for key in redis.scan_iter(match="fair:*", count=50):
        sample_key = key.decode() if isinstance(key, bytes) else key
        break

    if sample_key:
        data = await redis.hgetall(sample_key)
        print("sample", sample_key)
        for field in (b"fair_price", b"model", b"mid", b"best_bid", b"best_ask", b"updated_at"):
            print(field.decode(), data.get(field))
    else:
        print("no fair:* keys found — run market_data (+ order_book) first")

    await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
