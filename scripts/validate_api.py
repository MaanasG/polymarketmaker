"""Thorough API path checks against a running uvicorn."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

import httpx

BASE = "http://127.0.0.1:8001"


def main() -> int:
    ok = True

    def check(name: str, cond: bool, detail: object = "") -> None:
        nonlocal ok
        if not cond:
            ok = False
        print(("PASS" if cond else "FAIL"), name, detail)

    try:
        with httpx.Client(base_url=BASE, timeout=120.0) as c:
            h = c.get("/health")
            check("/health", h.status_code == 200 and h.json().get("status") in {"ok", "degraded"}, h.json())

            for path in (
                "/markets",
                "/positions",
                "/pnl",
                "/orders",
                "/opportunities",
                "/opportunities/live",
            ):
                r = c.get(path)
                check(path, r.status_code == 200, f"status={r.status_code}")

            pos = c.get("/positions").json()
            check("positions shape", "cash" in pos and isinstance(pos.get("inventory"), dict), pos)

            orders = c.get("/orders").json()
            check("orders nonempty", isinstance(orders, list) and len(orders) >= 1, f"n={len(orders)}")
            if orders:
                check("latest filled", orders[0].get("status") == "filled", orders[0].get("status"))

            end = datetime.now(UTC)
            start = end - timedelta(days=7)
            body = {
                "start": start.isoformat().replace("+00:00", "Z"),
                "end": end.isoformat().replace("+00:00", "Z"),
                "strategy": "lagged_midpoint",
            }
            r1 = c.post("/replay", json=body)
            r2 = c.post("/replay", json=body)
            check(
                "/replay 200",
                r1.status_code == 200,
                f"trades={r1.json().get('trade_count')} pnl={r1.json().get('final_pnl')}",
            )
            check("/replay deterministic", r1.json() == r2.json())

            bad = c.post(
                "/replay",
                json={
                    "start": end.isoformat().replace("+00:00", "Z"),
                    "end": start.isoformat().replace("+00:00", "Z"),
                },
            )
            check("/replay bad range", bad.status_code == 400)
    except httpx.ConnectError:
        print("FAIL API not reachable on", BASE, file=sys.stderr)
        return 1

    print("OK api thorough" if ok else "FAIL api thorough")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
