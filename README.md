# Polymarket Market Maker

Paper-trading market maker for Polymarket prediction markets. Ingests live order book data, detects pricing edges, simulates execution, and tracks portfolio PnL.

**Status: Phases 0–11 complete.** See [PROGRESS.md](PROGRESS.md) for accomplishments, live metrics, and benchmarks.

## Prerequisites

- Docker Desktop
- Python 3.11+
- Poetry
- pgAdmin or TablePlus (optional, for DB inspection)

## Setup

```bash
# Copy environment template and fill in secrets
cp .env.example .env

# Install dependencies
poetry install

# Start infrastructure
docker compose up -d

# Run database migrations
poetry run alembic upgrade head

# Verify Postgres + Redis connectivity
poetry run python scripts/smoke_infra.py

# Run unit tests (offline)
poetry run pytest -m "not integration" -v

# Run live Polymarket integration tests
poetry run pytest -m integration -v

# Run market data service (Phase 3)
poetry run python -m services.market_data.main

# Run order book engine (Phase 4)
poetry run python -m services.order_book.main

# Run pricing engine (Phase 5)
poetry run python -m services.pricing.main

# Run opportunity engine (Phase 6)
poetry run python -m services.opportunity.main

# Run paper execution engine (Phase 7)
poetry run python -m services.execution.main

# Run portfolio snapshot engine (Phase 8)
poetry run python -m services.portfolio.main

# Run API (Phase 9)
poetry run uvicorn api.main:app --reload --port 8000

# Grafana (Phase 10) — http://localhost:3000  admin / admin
# Datasources + MM overview dashboard are provisioned automatically.
poetry run python scripts/smoke_grafana.py

# Historical replay (Phase 11)
poetry run python scripts/smoke_replay.py

# End-to-end paper-trade + API validation
poetry run python scripts/validate_paper_trading.py
poetry run python scripts/validate_api.py   # needs API running
```

> **Note:** Postgres is exposed on host port **5434** and Redis on **6380** to avoid conflicts with other local Docker projects. Use those ports in pgAdmin / clients. Grafana talks to Postgres/Redis on the Docker network (`postgres:5432`, `redis:6379`).

## Project layout

```
polymarketmaker/
├── services/       # Long-running pipeline services
├── api/            # FastAPI REST + WebSocket layer
├── shared/         # Models, config, DB/Redis helpers, replay
├── db/migrations/  # Alembic migrations
├── dashboard/      # Grafana provisioning + dashboard JSON
├── scripts/        # Smoke + validation scripts
├── tests/          # Unit + integration tests
├── PROGRESS.md     # Accomplishments, metrics, benchmarks
└── README.md
```

## Services

| Service       | Description                              |
|---------------|------------------------------------------|
| market_data   | Polymarket REST bootstrap + WS ingestion |
| order_book    | In-memory book enrichment from Redis     |
| pricing       | Fair value computation (pluggable models) |
| opportunity   | Edge detection and persistence           |
| execution     | Paper order simulation with slippage     |
| portfolio     | Cash, inventory, and PnL tracking        |
| risk          | Pre-trade guardrails                     |

## API (Phase 9)

| Method | Path | Source |
|--------|------|--------|
| GET | `/health` | Redis ping |
| GET | `/markets` | Redis market meta |
| GET | `/opportunities` | Postgres |
| GET | `/opportunities/live` | Redis `opp:latest` |
| GET | `/positions` | Redis portfolio |
| GET | `/pnl` | Latest `pnl_snapshots` |
| GET | `/orders` | Postgres |
| POST | `/replay` | `ReplayEngine` over snapshots |
| WS | `/ws` | Live opportunity stream |

## Snapshot metrics (2026-08-02)

| Metric | Value |
|--------|------:|
| Offline tests | 90 passed |
| Integration tests | 5 passed |
| Markets / snapshots | 42 / 6,480 |
| Paper round-trip PnL | +7.20 (controlled BUY→SELL) |
| 7-day replay | 118 trades, PnL 1,705.63, Sharpe 0.80 |

Full tables, smoke inventory, and known behaviors: **[PROGRESS.md](PROGRESS.md)**.

## Development status

- [x] Phase 0 — Manual prerequisites
- [x] Phase 0b — Repo scaffolding
- [x] Phase 1 — Infrastructure (Docker, Alembic, schema)
- [x] Phase 2 — Shared models & Polymarket client
- [x] Phase 3 — Market Data Service
- [x] Phase 4 — Order Book Engine
- [x] Phase 5 — Pricing Engine
- [x] Phase 6 — Opportunity Engine
- [x] Phase 7 — Paper Execution Engine
- [x] Phase 8 — Portfolio & Risk Engines
- [x] Phase 9 — FastAPI layer
- [x] Phase 10 — Grafana dashboards
- [x] Phase 11 — Historical replay
