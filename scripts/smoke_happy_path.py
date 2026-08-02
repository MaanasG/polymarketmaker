"""Pedantic Phase 3→4 happy-path smoke.

Requires Docker (Postgres + Redis) and network access to Polymarket.
"""

from __future__ import annotations

import asyncio
import json
import sys

from sqlalchemy import func, select, text

from services.market_data.bootstrap import bootstrap_markets
from services.market_data.handlers import handle_book_snapshot
from services.order_book.engine import discover_token_ids, enrich_all
from shared.config import get_settings
from shared.db.models import Market, OrderBookSnapshot
from shared.db.session import close_db, get_session_factory
from shared.polymarket_client import PolymarketClient
from shared.polymarket_ws import wait_for_ws_message
from shared.redis_client import close_redis, get_redis
from shared.redis_keys import orderbook_full_key, orderbook_key


class SmokeFailure(Exception):
    pass


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise SmokeFailure(msg)


async def check_infra(redis, session_factory) -> None:
    async with session_factory() as session:
        result = await session.execute(text("SELECT 1"))
        _require(result.scalar_one() == 1, "Postgres SELECT 1 failed")
    _require(bool(await redis.ping()), "Redis PING failed")
    print("OK  infra: Postgres + Redis")


async def check_bootstrap(redis, session_factory, settings) -> list[str]:
    registry = await bootstrap_markets(redis, session_factory, settings)
    _require(len(registry.token_ids) >= 2, "bootstrap returned <2 tokens")
    async with session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(Market))
    _require(count is not None and count >= 1, "markets table empty after bootstrap")
    print(f"OK  bootstrap: {count} markets, {len(registry.token_ids)} tokens")
    return registry.token_ids


async def check_rest_book_into_redis(redis, token_ids: list[str]) -> str:
    async with PolymarketClient() as client:
        last_err: Exception | None = None
        for token_id in token_ids[:10]:
            try:
                book = await client.get_order_book(token_id)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
            if not (book.get("bids") or book.get("asks")):
                continue
            await handle_book_snapshot(
                {
                    "asset_id": token_id,
                    "bids": book.get("bids") or [],
                    "asks": book.get("asks") or [],
                },
                redis,
            )
            raw = await redis.get(orderbook_full_key(token_id))
            _require(raw is not None, f"full book missing for {token_id}")
            hash_data = await redis.hgetall(orderbook_key(token_id))
            _require(b"best_bid" in hash_data, "best_bid missing after book write")
            _require(b"best_ask" in hash_data, "best_ask missing after book write")
            print(f"OK  REST book -> Redis for token {token_id[:16]}...")
            return token_id
    raise SmokeFailure(f"no live order book found via REST ({last_err})")


async def check_ws(token_id: str) -> None:
    msg = await wait_for_ws_message([token_id], timeout=20.0)
    _require(isinstance(msg, dict) and bool(msg), "WS message empty")
    print(f"OK  websocket message keys={sorted(msg.keys())[:8]}")


async def check_order_book_enrichment(redis) -> None:
    before = await discover_token_ids(redis)
    _require(len(before) >= 1, "no ob:*:full keys to enrich")
    n = await enrich_all(redis)
    _require(n >= 1, "enrich_all enriched 0 books")

    sample_id = before[0]
    data = await redis.hgetall(orderbook_key(sample_id))
    for field in (b"mid", b"depth", b"best_bid", b"best_ask", b"spread", b"enriched_at"):
        _require(field in data, f"missing enriched field {field.decode()}")

    mid = float(data[b"mid"])
    _require(0.0 <= mid <= 1.0, f"mid out of range: {mid}")
    depth = json.loads(data[b"depth"].decode())
    _require("bids" in depth and "asks" in depth, "depth JSON missing bids/asks")
    print(f"OK  order_book enrichment: enriched={n} mid={mid} depth_levels={len(depth['bids'])}")


async def check_db_state(session_factory) -> None:
    async with session_factory() as session:
        markets = await session.scalar(select(func.count()).select_from(Market))
        snaps = await session.scalar(select(func.count()).select_from(OrderBookSnapshot))
    _require(markets is not None and markets >= 1, "no markets in Postgres")
    print(f"OK  db state: markets={markets} snapshots={snaps}")


async def main() -> int:
    settings = get_settings()
    # Keep smoke fast but still real
    object.__setattr__(settings, "curated_market_limit", min(settings.curated_market_limit, 10))

    redis = await get_redis()
    session_factory = get_session_factory()
    try:
        await check_infra(redis, session_factory)
        token_ids = await check_bootstrap(redis, session_factory, settings)
        token_id = await check_rest_book_into_redis(redis, token_ids)
        await check_ws(token_id)
        await check_order_book_enrichment(redis)
        await check_db_state(session_factory)
    except SmokeFailure as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        await close_redis()
        await close_db()

    print("\nAll pedantic happy-path smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
