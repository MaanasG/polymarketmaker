"""Verify Postgres and Redis connectivity. Run after `docker compose up -d`."""

import asyncio
import sys

from sqlalchemy import text

from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis


async def main() -> int:
    errors = 0

    try:
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(text("SELECT 1"))
            print(f"Postgres OK: SELECT 1 -> {result.scalar_one()}")
    except Exception as exc:
        print(f"Postgres FAILED: {exc}")
        errors += 1
    finally:
        await close_db()

    try:
        redis = await get_redis()
        pong = await redis.ping()
        print(f"Redis OK: PING -> {pong}")
    except Exception as exc:
        print(f"Redis FAILED: {exc}")
        errors += 1
    finally:
        await close_redis()

    if errors:
        print(f"\n{errors} check(s) failed. Is `docker compose up -d` running?")
        return 1

    print("\nAll infrastructure checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
