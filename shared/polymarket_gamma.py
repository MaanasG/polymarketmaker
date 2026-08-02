import json
from typing import Any

import httpx

GAMMA_BASE_URL = "https://gamma-api.polymarket.com"


async def fetch_active_markets(
    *,
    limit: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    owns_client = client is None
    http_client = client or httpx.AsyncClient(base_url=GAMMA_BASE_URL, timeout=15.0)
    try:
        response = await http_client.get(
            "/markets",
            params={"active": "true", "closed": "false", "limit": limit},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list):
            raise ValueError("unexpected gamma markets response")
        return payload
    finally:
        if owns_client:
            await http_client.aclose()


def parse_clob_token_ids(market: dict[str, Any]) -> list[str]:
    raw_ids = market.get("clobTokenIds")
    if not raw_ids:
        return []
    token_ids = json.loads(raw_ids) if isinstance(raw_ids, str) else raw_ids
    return [str(token_id) for token_id in token_ids]
