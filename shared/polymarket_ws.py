import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

import websockets

WS_MARKET_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
DEFAULT_PING_INTERVAL = 20
DEFAULT_PING_TIMEOUT = 10


def _normalize_ws_message(raw_message: str | bytes) -> dict[str, Any]:
    payload = json.loads(raw_message)
    if isinstance(payload, list):
        if not payload:
            raise ValueError("websocket returned empty message list")
        first = payload[0]
        if not isinstance(first, dict):
            raise ValueError("websocket list item was not an object")
        return first
    if isinstance(payload, dict):
        return payload
    raise ValueError("unexpected websocket payload type")


async def subscribe_market(
    token_ids: list[str],
    callback: Callable[[dict[str, Any]], Awaitable[None]],
    *,
    url: str = WS_MARKET_URL,
    ping_interval: int = DEFAULT_PING_INTERVAL,
    ping_timeout: int = DEFAULT_PING_TIMEOUT,
) -> None:
    """Subscribe to market channel updates until the connection closes."""
    async with websockets.connect(
        url,
        ping_interval=ping_interval,
        ping_timeout=ping_timeout,
        close_timeout=5,
    ) as ws:
        await ws.send(json.dumps({"assets_ids": token_ids}))
        async for raw_message in ws:
            await callback(_normalize_ws_message(raw_message))


async def wait_for_ws_message(
    token_ids: list[str],
    *,
    timeout: float = 15.0,
    url: str = WS_MARKET_URL,
) -> dict[str, Any]:
    """Connect, subscribe, and return the first message within timeout."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    message: dict[str, Any] | None = None

    async def capture(msg: dict[str, Any]) -> None:
        nonlocal message
        if message is None:
            message = msg

    async def runner() -> None:
        await subscribe_market(token_ids, capture, url=url)

    task = asyncio.create_task(runner())
    try:
        while loop.time() < deadline:
            if message is not None:
                return message
            await asyncio.sleep(0.1)
        raise TimeoutError(f"no websocket message within {timeout}s")
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
