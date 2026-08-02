from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.routes import router as api_router
from api.schemas import HealthOut
from api.ws import router as ws_router
from shared.db.session import close_db
from shared.redis_client import close_redis, get_redis


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Warm Redis connection
    await get_redis()
    yield
    await close_redis()
    await close_db()


app = FastAPI(
    title="Polymarket Market Maker API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(api_router)
app.include_router(ws_router)


@app.get("/health", response_model=HealthOut)
async def health() -> HealthOut:
    redis_ok = False
    try:
        redis = await get_redis()
        redis_ok = bool(await redis.ping())
    except Exception:
        redis_ok = False
    return HealthOut(
        status="ok" if redis_ok else "degraded",
        detail={"redis": redis_ok},
    )
