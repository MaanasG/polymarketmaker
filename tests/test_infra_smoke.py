"""Infrastructure smoke tests — skip if Docker services are not running."""

import pytest
from sqlalchemy import text

from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis


@pytest.mark.asyncio
async def test_postgres_connection() -> None:
    try:
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(text("SELECT 1"))
            assert result.scalar_one() == 1
    except Exception as exc:
        pytest.skip(f"Postgres unavailable (is docker compose up?): {exc}")
    finally:
        await close_db()


@pytest.mark.asyncio
async def test_redis_connection() -> None:
    try:
        redis = await get_redis()
        assert await redis.ping()
    except Exception as exc:
        pytest.skip(f"Redis unavailable (is docker compose up?): {exc}")
    finally:
        await close_redis()
