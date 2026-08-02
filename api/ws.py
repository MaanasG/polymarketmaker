from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.asyncio import Redis

from shared.redis_client import get_redis
from shared.redis_keys import OPPORTUNITY_KEY

router = APIRouter()


async def _top_opportunities(redis: Redis, *, limit: int = 20) -> list[dict[str, Any]]:
    rows = await redis.zrevrange(OPPORTUNITY_KEY, 0, limit - 1, withscores=True)
    out: list[dict[str, Any]] = []
    for member, score in rows:
        try:
            text = member.decode() if isinstance(member, bytes) else member
            payload = json.loads(text)
            if isinstance(payload, dict):
                payload["score"] = float(score)
                out.append(payload)
        except (json.JSONDecodeError, AttributeError, TypeError):
            continue
    return out


@router.websocket("/ws")
async def opportunity_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    redis = await get_redis()
    seen: set[str] = set()
    try:
        while True:
            opps = await _top_opportunities(redis)
            for opp in opps:
                key = json.dumps(opp, sort_keys=True, default=str)
                if key in seen:
                    continue
                seen.add(key)
                await websocket.send_json({"type": "opportunity", "data": opp})
            # Bound memory
            if len(seen) > 500:
                seen = set(list(seen)[-200:])
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        return
    except Exception:
        await websocket.close()
        raise
