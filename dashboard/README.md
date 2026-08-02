# Grafana dashboards

Provisioned automatically when you `docker compose up -d`.

| Path | Purpose |
|------|---------|
| `provisioning/datasources/` | PostgreSQL + Redis data sources |
| `provisioning/dashboards/` | File provider pointing at `json/` |
| `json/mm-overview.json` | Polymarket MM Overview (10s refresh) |

**Login:** http://localhost:3000 — `admin` / `admin`

**Panels:** PnL over time, edge distribution, active positions, spread per market, fill rate %, inventory concentration, live Redis portfolio.

After changing provisioning YAML or dashboard JSON, recreate Grafana:

```bash
docker compose up -d --force-recreate grafana
```

Project-wide accomplishments and live benchmarks: see [`PROGRESS.md`](../PROGRESS.md).
