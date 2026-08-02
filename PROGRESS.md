# Progress & benchmarks

Living tracker for the Polymarket paper market-maker. Update this when phases land or when you re-run validation and get new numbers.

**Last updated:** 2026-08-02

## Roadmap status

| Phase | Deliverable | Status |
|------:|-------------|--------|
| 0 | Manual prerequisites (Docker, Poetry, `.env`) | Done |
| 0b | Repo scaffolding | Done |
| 1 | Docker (Postgres/Redis/Grafana), Alembic, schema | Done |
| 2 | Shared models + Polymarket REST/WS client | Done |
| 3 | Market data bootstrap + WS → Redis/Postgres | Done |
| 4 | Order book enrichment (`mid`, `depth`) | Done |
| 5 | Pricing engine (pluggable models) | Done |
| 6 | Opportunity detection + persistence | Done |
| 7 | Paper execution (slippage fills) | Done |
| 8 | Portfolio + risk guardrails | Done |
| 9 | FastAPI REST + WebSocket | Done |
| 10 | Grafana provisioning + MM overview dashboard | Done |
| 11 | Historical `ReplayEngine` + `POST /replay` | Done |

**Roadmap complete (Phases 0–11).**

## Test suite

| Suite | Count | Last result |
|-------|------:|-------------|
| Offline (`pytest -m "not integration"`) | 90 | Passed |
| Live Polymarket integration | 5 | Passed |
| **Total collected** | **95** | — |

Approximate codebase size (services/api/shared/scripts/tests): **~5.5k** Python lines across **~80** modules.

## Smoke & validation scripts

| Script | What it proves |
|--------|----------------|
| `scripts/smoke_infra.py` | Postgres + Redis connectivity |
| `scripts/smoke_happy_path.py` | Bootstrap → REST book → WS → enrichment |
| `scripts/smoke_order_book.py` | Redis `mid` / `depth` enrichment |
| `scripts/smoke_pricing.py` | `fair:{token}` writes |
| `scripts/smoke_opportunity.py` | Opportunity row + Redis zset |
| `scripts/smoke_execution.py` | Paper order `filled` |
| `scripts/smoke_portfolio_risk.py` | Portfolio update + risk rejection |
| `scripts/smoke_grafana.py` | Datasources + dashboard provisioned |
| `scripts/smoke_replay.py` | Replay load + determinism |
| `scripts/smoke_api.py` | HTTP endpoints (needs uvicorn) |
| `scripts/validate_paper_trading.py` | BUY → dedupe → SELL → risk → position sync |
| `scripts/validate_api.py` | Full API surface + deterministic replay |

## Live paper-trading benchmarks (2026-08-02)

Captured against local Docker (`postgres:5434`, `redis:6380`) after pipeline validation.

### Data plane

| Metric | Value |
|--------|------:|
| Markets bootstrapped | 42 |
| Order-book snapshots | 6,480 |
| Opportunities persisted | 15 |
| Paper orders (all `filled`) | 14 |
| Open position rows | 1 |
| PnL snapshots | 4 |
| Redis keys (`DBSIZE`) | 109 |

### Controlled round-trip (validator)

Isolated portfolio reset, then synthetic edge:

| Step | Result |
|------|--------|
| BUY | 111 shares @ **0.46** (ask 0.45 + 0.01 slip); cash `10000 → 9948.94` |
| Dedupe | Same opportunity **not** re-filled |
| SELL | 90 shares @ **0.54** (bid 0.55 − 0.01 slip); cash `9948.94 → 9997.54` |
| Realized PnL | **+7.20** = `(0.54 − 0.46) × 90` |
| Risk | `max_single_position=1` rejected next BUY |
| Position sync | Postgres `positions.quantity` == Redis inventory |

Post-validation portfolio snapshot:

| Field | Value |
|-------|------:|
| Cash | 9,997.54 |
| Inventory | market `13` → 21 shares @ avg 0.46 |
| Realized PnL | 7.20 |
| Unrealized PnL | 0.00 |

### Historical replay (7-day window)

| Metric | Value |
|--------|------:|
| Strategy | `lagged_midpoint` |
| Snapshots loaded | 6,480 |
| Simulated trades | 118 |
| Final PnL | **1,705.6289** |
| Sharpe (period returns) | **0.798756** |
| Determinism | Identical on re-run (engine + `POST /replay`) |

> Note: replay PnL is a **simulated** equity result over stored top-of-book snapshots, not live wallet PnL. Default midpoint fair finds almost no live edges; lagged mid is used for replay so dislocations produce trades.

## Runtime / ops benchmarks

| Component | Detail |
|-----------|--------|
| Postgres host port | **5434** → container 5432 |
| Redis host port | **6380** → container 6379 |
| Grafana | **3000** (`admin` / `admin`), refresh **10s** |
| API | `uvicorn api.main:app` (default **8000**; use **8001** if busy) |
| Paper slippage | BUY ask+**0.01**, SELL bid−**0.01** |
| Default position size | **$50** notional / order |
| Risk caps | max position **500** sh, exposure **$5,000**, concentration **30%** |
| Initial cash | **$10,000** |
| Snapshot cadence | Order books ~**60s**; portfolio PnL ~**60s** |

## Pricing models

| Name | Behavior | Typical edges |
|------|----------|---------------|
| `midpoint` | fair = mid | Rare (fair ≈ book) |
| `lagged_midpoint` | fair = prior mid | Used by replay / dislocation |
| `fixed` | constant / context override | Tests |
| `sportsbook` | requires implied prob context | Stub for future |

## Known behaviors worth tracking

1. **Live midpoint edges are rare** — opportunity smoke seeds a synthetic fair mismatch; production edges need a non-mid model or lagged fair.
2. **Risk can block BUYs** when inventory approaches `max_single_position` (observed at ~444 shares before validator reset).
3. **Port conflicts** — host Postgres/Redis remapped; API may need `:8001` if `:8000` is taken.
4. **Replay shorts** — lagged strategy can SELL without a prior long in simulation (same risk engine rules as live paper).

## How to refresh these numbers

```powershell
docker compose up -d
poetry run alembic upgrade head
poetry run pytest -m "not integration" -q
poetry run pytest -m integration -q
poetry run python scripts/smoke_infra.py
poetry run python scripts/validate_paper_trading.py
poetry run python scripts/smoke_replay.py
poetry run uvicorn api.main:app --port 8001
poetry run python scripts/validate_api.py
poetry run python scripts/smoke_grafana.py
```

Then update the tables above with new counts / PnL / Sharpe and bump **Last updated**.
