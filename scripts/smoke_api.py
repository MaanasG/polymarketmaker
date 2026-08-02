"""Hit live API endpoints against running Docker infra."""

from __future__ import annotations

import sys

import httpx


def main() -> int:
    base = "http://127.0.0.1:8000"
    try:
        with httpx.Client(base_url=base, timeout=5.0) as client:
            health = client.get("/health")
            print("health", health.status_code, health.json())
            if health.status_code != 200:
                print("FAIL /health", file=sys.stderr)
                return 1

            for path in ("/markets", "/positions", "/pnl", "/orders", "/opportunities"):
                r = client.get(path)
                print(path, r.status_code, type(r.json()).__name__, end="")
                data = r.json()
                if isinstance(data, list):
                    print(f" len={len(data)}")
                else:
                    print(f" keys={list(data.keys())}")
                if r.status_code != 200:
                    print(f"FAIL {path} expected 200", file=sys.stderr)
                    return 1

            replay = client.post(
                "/replay",
                json={"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"},
            )
            print("/replay", replay.status_code, replay.json())
            if replay.status_code != 200:
                print("FAIL /replay expected 200", file=sys.stderr)
                return 1
            body = replay.json()
            if "final_pnl" not in body or "trade_count" not in body:
                print("FAIL /replay missing fields", file=sys.stderr)
                return 1
    except httpx.ConnectError:
        print(
            "FAIL API not reachable — start with: poetry run uvicorn api.main:app --port 8000",
            file=sys.stderr,
        )
        return 1
    print("OK api smoke passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
