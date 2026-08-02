from collections.abc import AsyncGenerator

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from shared.db.session import get_session_factory
from shared.redis_client import get_redis as get_redis_client


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def get_redis() -> Redis:
    return await get_redis_client()
