from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import websockets

from shared.config import Settings
from shared.polymarket_ws import WS_MARKET_URL
from services.market_data.handlers import process_ws_message

logger = logging.getLogger(__name__)


async def _dispatch_raw(raw_message: str | bytes, redis: Any) -> None:
    payload = json.loads(raw_message)
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                await process_ws_message(item, redis)
        return
    if isinstance(payload, dict):
        await process_ws_message(payload, redis)


async def managed_ws_connection(
    batch_id: int,
    token_ids: list[str],
    redis: Any,
    *,
    url: str = WS_MARKET_URL,
) -> None:
    """Supervised WS loop with exponential backoff."""
    backoff = 1.0
    while True:
        try:
            async with websockets.connect(
                url,
                ping_interval=20,
                ping_timeout=10,
                close_timeout=5,
            ) as ws:
                await ws.send(json.dumps({"assets_ids": token_ids}))
                backoff = 1.0
                logger.info(
                    "[batch-%s] connected, watching %d tokens",
                    batch_id,
                    len(token_ids),
                )
                async for raw_message in ws:
                    await _dispatch_raw(raw_message, redis)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "[batch-%s] disconnected: %s, retrying in %.1fs",
                batch_id,
                exc,
                backoff,
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)


async def run_subscription_pool(
    token_ids: list[str],
    redis: Any,
    settings: Settings,
    *,
    url: str = WS_MARKET_URL,
) -> None:
    batch_size = max(1, settings.markets_per_ws_connection)
    batches = [
        token_ids[i : i + batch_size] for i in range(0, len(token_ids), batch_size)
    ]
    if not batches:
        logger.warning("No token ids to subscribe — subscription pool idle")
        await asyncio.Event().wait()
        return

    tasks = [
        asyncio.create_task(managed_ws_connection(batch_id, batch, redis, url=url))
        for batch_id, batch in enumerate(batches)
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
