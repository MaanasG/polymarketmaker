from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from shared.redis_keys import orderbook_full_key, orderbook_key

logger = logging.getLogger(__name__)

FULL_BOOK_TTL_SECONDS = 300


def _best_bid(bids: list[dict[str, Any]]) -> float:
    return max((float(level["price"]) for level in bids), default=0.0)


def _best_ask(asks: list[dict[str, Any]]) -> float:
    return min((float(level["price"]) for level in asks), default=1.0)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def handle_book_snapshot(msg: dict[str, Any], redis: Any) -> None:
    token_id = str(msg.get("asset_id") or msg.get("token_id") or "")
    if not token_id:
        return

    bids = msg.get("bids") or []
    asks = msg.get("asks") or []
    best_bid = _best_bid(bids)
    best_ask = _best_ask(asks)
    spread = round(best_ask - best_bid, 4)
    updated_at = _now_iso()

    pipe = redis.pipeline()
    pipe.hset(
        orderbook_key(token_id),
        mapping={
            b"best_bid": str(best_bid).encode(),
            b"best_ask": str(best_ask).encode(),
            b"spread": str(spread).encode(),
            b"updated_at": updated_at.encode(),
        },
    )
    pipe.set(
        orderbook_full_key(token_id),
        json.dumps({"bids": bids, "asks": asks}).encode(),
        ex=FULL_BOOK_TTL_SECONDS,
    )
    await pipe.execute()


async def handle_price_change(msg: dict[str, Any], redis: Any) -> None:
    token_id = str(msg.get("asset_id") or msg.get("token_id") or "")
    if not token_id:
        return

    # Polymarket price_change may include price+side or nested changes
    changes = msg.get("price_changes") or msg.get("changes")
    key = orderbook_key(token_id)

    if isinstance(changes, list) and changes:
        for change in changes:
            price = change.get("price")
            side = str(change.get("side") or "").upper()
            if price is None:
                continue
            if side in {"BUY", "BID"}:
                await redis.hset(key, b"best_bid", str(float(price)).encode())
            elif side in {"SELL", "ASK"}:
                await redis.hset(key, b"best_ask", str(float(price)).encode())
    else:
        price = msg.get("price")
        side = str(msg.get("side") or "").upper()
        if price is None:
            return
        if side in {"BUY", "BID"}:
            await redis.hset(key, b"best_bid", str(float(price)).encode())
        elif side in {"SELL", "ASK"}:
            await redis.hset(key, b"best_ask", str(float(price)).encode())
        else:
            return

    book = await redis.hgetall(key)
    best_bid_raw = book.get(b"best_bid")
    best_ask_raw = book.get(b"best_ask")
    if best_bid_raw is None or best_ask_raw is None:
        return

    best_bid = float(best_bid_raw)
    best_ask = float(best_ask_raw)
    await redis.hset(
        key,
        mapping={
            b"spread": str(round(best_ask - best_bid, 4)).encode(),
            b"updated_at": _now_iso().encode(),
        },
    )


async def handle_trade(msg: dict[str, Any], redis: Any) -> None:
    """Optional volume bump — best-effort, never raises."""
    token_id = str(msg.get("asset_id") or msg.get("token_id") or "")
    if not token_id:
        return
    size = msg.get("size") or msg.get("quantity")
    if size is None:
        return
    try:
        await redis.hincrbyfloat(orderbook_key(token_id), b"volume_24h", float(size))
        await redis.hset(orderbook_key(token_id), b"updated_at", _now_iso().encode())
    except Exception:
        logger.debug("trade handler skipped for %s", token_id, exc_info=True)


async def process_ws_message(msg: dict[str, Any], redis: Any) -> None:
    event_type = str(msg.get("event_type") or msg.get("type") or "").lower()

    # Initial subscribe often returns a raw book without event_type
    if not event_type and ("bids" in msg or "asks" in msg) and (
        "asset_id" in msg or "token_id" in msg
    ):
        await handle_book_snapshot(msg, redis)
        return

    if event_type in {"book", "orderbook", "book_snapshot"}:
        await handle_book_snapshot(msg, redis)
    elif event_type in {"price_change", "price_changes", "best_bid_ask"}:
        await handle_price_change(msg, redis)
    elif event_type in {"trade", "last_trade_price"}:
        await handle_trade(msg, redis)
