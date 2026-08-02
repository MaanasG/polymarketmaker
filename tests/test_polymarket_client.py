import json
from typing import Any

import httpx
import pytest

from shared.polymarket_client import EOF_CURSOR, PolymarketClient


@pytest.fixture
def markets_payload() -> dict[str, Any]:
    return {
        "data": [
            {
                "condition_id": "0xabc",
                "question": "Test market?",
                "active": True,
                "closed": False,
                "tokens": [
                    {"token_id": "111", "outcome": "Yes"},
                    {"token_id": "222", "outcome": "No"},
                ],
            }
        ],
        "next_cursor": EOF_CURSOR,
        "limit": 100,
        "count": 1,
    }


@pytest.fixture
def order_book_payload() -> dict[str, Any]:
    return {
        "market": "0xabc",
        "asset_id": "111",
        "bids": [{"price": "0.40", "size": "10"}],
        "asks": [{"price": "0.60", "size": "12"}],
    }


@pytest.mark.asyncio
async def test_get_markets_parses_response(markets_payload: dict[str, Any]) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=markets_payload)
    )
    async with httpx.AsyncClient(
        transport=transport,
        base_url="https://clob.polymarket.com",
    ) as http_client:
        client = PolymarketClient(client=http_client)
        payload = await client.get_markets()

    assert len(payload["data"]) == 1
    assert payload["data"][0]["condition_id"] == "0xabc"
    assert payload["next_cursor"] == EOF_CURSOR


@pytest.mark.asyncio
async def test_get_order_book_parses_response(order_book_payload: dict[str, Any]) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=order_book_payload)
    )
    async with httpx.AsyncClient(
        transport=transport,
        base_url="https://clob.polymarket.com",
    ) as http_client:
        client = PolymarketClient(client=http_client)
        book = await client.get_order_book("111")

    assert book["asset_id"] == "111"
    assert book["bids"][0]["price"] == "0.40"


@pytest.mark.asyncio
async def test_iter_markets_yields_all_pages() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("next_cursor")
        calls.append(cursor or "")
        if not cursor:
            return httpx.Response(200, json={"data": [{"condition_id": "page1"}], "next_cursor": "cursor2"})
        return httpx.Response(200, json={"data": [{"condition_id": "page2"}], "next_cursor": EOF_CURSOR})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="https://clob.polymarket.com") as http_client:
        client = PolymarketClient(client=http_client)
        markets = [market async for market in client.iter_markets()]

    assert calls == ["", "cursor2"]
    assert [m["condition_id"] for m in markets] == ["page1", "page2"]


@pytest.mark.asyncio
async def test_get_markets_raises_on_http_error() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(500, json={"error": "boom"}))
    async with httpx.AsyncClient(transport=transport, base_url="https://clob.polymarket.com") as http_client:
        client = PolymarketClient(client=http_client)
        with pytest.raises(httpx.HTTPStatusError):
            await client.get_markets()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_get_markets() -> None:
    async with PolymarketClient() as client:
        payload = await client.get_markets(limit=5)

    assert "data" in payload
    assert isinstance(payload["data"], list)
    assert len(payload["data"]) > 0
    market = payload["data"][0]
    assert "condition_id" in market
    assert "tokens" in market
    assert len(market["tokens"]) >= 2


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_get_order_book(active_token_id: str) -> None:
    async with PolymarketClient() as client:
        book = await client.get_order_book(active_token_id)

    assert book["asset_id"] == active_token_id
    assert "bids" in book
    assert "asks" in book
    assert isinstance(book["bids"], list)
    assert isinstance(book["asks"], list)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_find_market_with_order_book() -> None:
    async with PolymarketClient() as client:
        market, token_id, book = await client.find_market_with_order_book(max_pages=30)

    assert market["condition_id"]
    assert token_id
    assert book.get("bids") or book.get("asks")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_market_snapshot_from_api(active_token_id: str) -> None:
    from shared.models import MarketSnapshot, TokenBook
    from shared.polymarket_gamma import fetch_active_markets, parse_clob_token_ids

    async with PolymarketClient() as client:
        gamma_markets = await fetch_active_markets(limit=10)
        market = next(
            (
                gm
                for gm in gamma_markets
                if active_token_id in parse_clob_token_ids(gm)
            ),
            None,
        )
        assert market is not None
        book = await client.get_order_book(active_token_id)
        clob_market = {
            "condition_id": market["conditionId"],
            "question": market.get("question"),
            "tokens": [
                {"token_id": token_id, "outcome": outcome}
                for token_id, outcome in zip(
                    parse_clob_token_ids(market),
                    json.loads(market.get("outcomes", "[]"))
                    if isinstance(market.get("outcomes"), str)
                    else market.get("outcomes", []),
                    strict=False,
                )
            ],
        }
        yes_book = TokenBook.from_order_book(
            active_token_id,
            clob_market["tokens"][0]["outcome"],
            book,
        )
        assert 0.0 <= yes_book.best_bid <= 1.0
        assert 0.0 <= yes_book.best_ask <= 1.0

        if len(clob_market["tokens"]) >= 2:
            books = {}
            for token in clob_market["tokens"][:2]:
                tid = str(token["token_id"])
                books[tid] = book if tid == active_token_id else await client.get_order_book(tid)
            snapshot = MarketSnapshot.from_market_and_books(clob_market, books)
            assert snapshot.market_id == market["conditionId"]
