from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from api.main import app
from api.deps import get_db, get_redis
from shared.db.models import Opportunity, Order, PnlSnapshot
from shared.models import PortfolioState


class FakeRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[bytes, bytes]] = {}
        self.zsets: dict[str, list[tuple[bytes, float]]] = {}
        self._keys: list[str] = []

    async def ping(self) -> bool:
        return True

    async def hgetall(self, key: str | bytes) -> dict[bytes, bytes]:
        k = key.decode() if isinstance(key, bytes) else key
        return dict(self.hashes.get(k, {}))

    async def scan_iter(self, match: str = "*", count: int = 10):
        for key in self._keys:
            if match == "market:*:meta" and key.startswith("market:") and key.endswith(":meta"):
                yield key

    async def zrevrange(self, key: str, start: int, end: int, withscores: bool = False):
        rows = self.zsets.get(key, [])
        rows = sorted(rows, key=lambda x: x[1], reverse=True)
        sliced = rows[start : end + 1]
        if withscores:
            return sliced
        return [m for m, _ in sliced]


@pytest.fixture
def fake_redis() -> FakeRedis:
    redis = FakeRedis()
    redis._keys = ["market:0xabc:meta"]
    redis.hashes["market:0xabc:meta"] = {
        b"question": b"Will it rain?",
        b"category": b"Weather",
        b"active": b"1",
        b"db_id": b"7",
        b"token_ids": b'["111","222"]',
    }
    redis.zsets["opp:latest"] = [
        (
            b'{"id":1,"direction":"BUY","edge_pct":0.12,"token_id":"111"}',
            0.12,
        )
    ]
    return redis


@pytest.fixture
async def api_client(fake_redis: FakeRedis, monkeypatch: pytest.MonkeyPatch):
    async def override_redis() -> FakeRedis:
        return fake_redis

    session = AsyncMock()

    opp = Opportunity(
        id=1,
        market_id=7,
        fair_price=0.6,
        market_price=0.5,
        edge_pct=0.1667,
        direction="BUY",
        detected_at=datetime.now(UTC),
    )
    order = Order(
        id=10,
        opportunity_id=1,
        side="BUY",
        quantity=100,
        price=0.51,
        status="filled",
        submitted_at=datetime.now(UTC),
        filled_at=datetime.now(UTC),
    )
    pnl = PnlSnapshot(
        id=3,
        realized_pnl=12.5,
        unrealized_pnl=3.2,
        cash=9900,
        snapped_at=datetime.now(UTC),
    )

    result_opps = MagicMock()
    result_opps.scalars.return_value.all.return_value = [opp]
    result_orders = MagicMock()
    result_orders.scalars.return_value.all.return_value = [order]
    result_pnl = MagicMock()
    result_pnl.scalar_one_or_none.return_value = pnl

    async def execute(stmt):  # noqa: ANN001
        sql = str(stmt)
        if "opportunities" in sql.lower() or "Opportunity" in sql:
            return result_opps
        if "orders" in sql.lower() or "Order" in sql:
            return result_orders
        return result_pnl

    session.execute = AsyncMock(side_effect=execute)

    async def override_db():
        yield session

    monkeypatch.setattr(
        "api.routes.load_portfolio",
        AsyncMock(
            return_value=PortfolioState(
                cash=9900,
                inventory={"7": 100},
                realized_pnl=12.5,
                unrealized_pnl=3.2,
            )
        ),
    )
    monkeypatch.setattr("api.main.get_redis", AsyncMock(return_value=fake_redis))

    app.dependency_overrides[get_redis] = override_redis
    app.dependency_overrides[get_db] = override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_health(api_client: AsyncClient) -> None:
    r = await api_client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_markets(api_client: AsyncClient) -> None:
    r = await api_client.get("/markets")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["condition_id"] == "0xabc"
    assert data[0]["token_ids"] == ["111", "222"]


@pytest.mark.asyncio
async def test_positions(api_client: AsyncClient) -> None:
    r = await api_client.get("/positions")
    assert r.status_code == 200
    body = r.json()
    assert body["cash"] == 9900
    assert body["inventory"]["7"] == 100


@pytest.mark.asyncio
async def test_opportunities(api_client: AsyncClient) -> None:
    r = await api_client.get("/opportunities", params={"min_edge": 0.05})
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["direction"] == "BUY"


@pytest.mark.asyncio
async def test_orders(api_client: AsyncClient) -> None:
    r = await api_client.get("/orders", params={"status": "filled"})
    assert r.status_code == 200
    data = r.json()
    assert data[0]["status"] == "filled"
    assert data[0]["quantity"] == 100


@pytest.mark.asyncio
async def test_pnl(api_client: AsyncClient) -> None:
    r = await api_client.get("/pnl")
    assert r.status_code == 200
    body = r.json()
    assert body["cash"] == 9900
    assert body["realized_pnl"] == 12.5


@pytest.mark.asyncio
async def test_live_opportunities(api_client: AsyncClient) -> None:
    r = await api_client.get("/opportunities/live")
    assert r.status_code == 200
    data = r.json()
    assert data[0]["direction"] == "BUY"


@pytest.mark.asyncio
async def test_replay_runs(api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from shared.models import ReplayResult, TradeRecord

    async def fake_replay(self, session, start, end, *, market_ids=None):  # noqa: ANN001
        return ReplayResult(
            final_pnl=12.5,
            trades=[
                TradeRecord(
                    market_id="1",
                    side="BUY",
                    quantity=100,
                    price=0.51,
                    filled_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
                )
            ],
            sharpe=1.2,
        )

    monkeypatch.setattr("api.routes.ReplayEngine.replay", fake_replay)
    r = await api_client.post(
        "/replay",
        json={
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-02T00:00:00Z",
            "strategy": "lagged_midpoint",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["final_pnl"] == 12.5
    assert body["trade_count"] == 1
    assert body["sharpe"] == 1.2
    assert body["trades"][0]["side"] == "BUY"


@pytest.mark.asyncio
async def test_replay_rejects_bad_range(api_client: AsyncClient) -> None:
    r = await api_client.post(
        "/replay",
        json={
            "start": "2026-01-02T00:00:00Z",
            "end": "2026-01-01T00:00:00Z",
        },
    )
    assert r.status_code == 400
