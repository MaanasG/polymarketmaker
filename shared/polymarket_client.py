import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from shared.polymarket_gamma import fetch_active_markets, parse_clob_token_ids
CLOB_BASE_URL = "https://clob.polymarket.com"
DEFAULT_TIMEOUT = 15.0
DEFAULT_PAGE_SIZE = 100
EOF_CURSOR = "LTE="


class PolymarketClient:
    def __init__(
        self,
        base_url: str = CLOB_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout)

    async def __aenter__(self) -> "PolymarketClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get_markets(
        self,
        next_cursor: str = "",
        *,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if next_cursor:
            params["next_cursor"] = next_cursor
        response = await self._client.get("/markets", params=params)
        response.raise_for_status()
        return response.json()

    async def iter_markets(
        self,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        max_pages: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        cursor = ""
        pages = 0
        while True:
            payload = await self.get_markets(cursor, limit=limit)
            for market in payload.get("data", []):
                yield market

            cursor = str(payload.get("next_cursor") or "")
            pages += 1
            if not cursor or cursor == EOF_CURSOR:
                break
            if max_pages is not None and pages >= max_pages:
                break

    async def get_order_book(self, token_id: str) -> dict[str, Any]:
        response = await self._client.get("/book", params={"token_id": token_id})
        response.raise_for_status()
        return response.json()

    async def find_market_with_order_book(
        self,
        *,
        max_pages: int = 20,
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        """Return the first active market whose token has a live order book."""
        gamma_markets = await fetch_active_markets(limit=25)
        for gamma_market in gamma_markets:
            for token_id in parse_clob_token_ids(gamma_market):
                try:
                    book = await self.get_order_book(token_id)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 404:
                        continue
                    raise
                if book.get("bids") or book.get("asks"):
                    market = {
                        "condition_id": gamma_market.get("conditionId"),
                        "question": gamma_market.get("question"),
                        "active": gamma_market.get("active"),
                        "closed": gamma_market.get("closed"),
                        "tokens": [
                            {"token_id": token_id, "outcome": outcome}
                            for token_id, outcome in zip(
                                parse_clob_token_ids(gamma_market),
                                json.loads(gamma_market.get("outcomes", "[]"))
                                if isinstance(gamma_market.get("outcomes"), str)
                                else gamma_market.get("outcomes", []),
                                strict=False,
                            )
                        ],
                    }
                    return market, token_id, book

        async for market in self.iter_markets(max_pages=max_pages):
            if not market.get("active") or market.get("closed"):
                continue
            tokens = market.get("tokens") or []
            if not tokens:
                continue
            token_id = str(tokens[0]["token_id"])
            try:
                book = await self.get_order_book(token_id)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    continue
                raise
            if book.get("bids") or book.get("asks"):
                return market, token_id, book
        raise RuntimeError("no market with a live order book found within page limit")
