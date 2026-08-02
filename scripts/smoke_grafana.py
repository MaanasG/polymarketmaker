"""Verify Grafana is up with provisioned datasources + dashboard."""

from __future__ import annotations

import sys

import httpx

BASE = "http://127.0.0.1:3000"
AUTH = ("admin", "admin")


def main() -> int:
    try:
        with httpx.Client(base_url=BASE, auth=AUTH, timeout=15.0) as client:
            health = client.get("/api/health")
            print("health", health.status_code, health.json())
            if health.status_code != 200:
                print("FAIL Grafana health", file=sys.stderr)
                return 1

            ds = client.get("/api/datasources")
            ds.raise_for_status()
            names = {row["name"] for row in ds.json()}
            print("datasources", sorted(names))
            missing = {"PostgreSQL", "Redis"} - names
            if missing:
                print(f"FAIL missing datasources: {missing}", file=sys.stderr)
                return 1

            # Confirm Postgres can query
            pg = next(row for row in ds.json() if row["name"] == "PostgreSQL")
            probe = client.post(
                f"/api/datasources/uid/{pg['uid']}/resources/health",
            )
            # Older Grafana may use /health differently — fall back to raw SQL via ds proxy
            if probe.status_code >= 400:
                sql = client.post(
                    "/api/ds/query",
                    json={
                        "queries": [
                            {
                                "refId": "A",
                                "datasource": {"type": "postgres", "uid": pg["uid"]},
                                "rawSql": "SELECT 1 AS ok",
                                "format": "table",
                            }
                        ]
                    },
                )
                print("postgres query", sql.status_code)
                if sql.status_code >= 400:
                    print("FAIL postgres datasource", sql.text[:300], file=sys.stderr)
                    return 1
            else:
                print("postgres health", probe.status_code, probe.text[:120])

            search = client.get("/api/search", params={"query": "Polymarket MM Overview"})
            search.raise_for_status()
            hits = search.json()
            print("dashboard hits", len(hits))
            if not hits:
                print("FAIL overview dashboard not found", file=sys.stderr)
                return 1
            print("dashboard", hits[0].get("title"), hits[0].get("uid"))
    except httpx.ConnectError:
        print(
            "FAIL Grafana not reachable — start with: docker compose up -d",
            file=sys.stderr,
        )
        return 1

    print("OK grafana smoke passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
