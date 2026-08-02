import asyncio

from services.order_book.engine import discover_token_ids, enrich_all
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import orderbook_key


async def main() -> None:
    redis = await get_redis()
    tokens = await discover_token_ids(redis)
    print("discovered", len(tokens))
    n = await enrich_all(redis)
    print("enriched", n)
    if tokens:
        tid = tokens[0]
        data = await redis.hgetall(orderbook_key(tid))
        print("sample_token", tid[:24] + "...")
        for key in (b"mid", b"depth", b"best_bid", b"best_ask", b"spread", b"enriched_at"):
            print(key.decode(), data.get(key))
    await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
