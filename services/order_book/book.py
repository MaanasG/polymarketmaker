from __future__ import annotations

import json
from typing import Any


class OrderBook:
    """In-memory order book with top-of-book and depth helpers."""

    def __init__(self, token_id: str) -> None:
        self.token_id = token_id
        self.bids: list[tuple[float, float]] = []  # (price, size)
        self.asks: list[tuple[float, float]] = []

    @classmethod
    def from_full(cls, token_id: str, payload: dict[str, Any] | str | bytes) -> "OrderBook":
        if isinstance(payload, (bytes, bytearray)):
            payload = json.loads(payload.decode())
        elif isinstance(payload, str):
            payload = json.loads(payload)

        book = cls(token_id)
        raw_bids = payload.get("bids") or []
        raw_asks = payload.get("asks") or []
        book.bids = [
            (float(level["price"]), float(level["size"]))
            for level in raw_bids
            if "price" in level and "size" in level
        ]
        book.asks = [
            (float(level["price"]), float(level["size"]))
            for level in raw_asks
            if "price" in level and "size" in level
        ]
        return book

    @property
    def best_bid(self) -> float:
        return max((price for price, _ in self.bids), default=0.0)

    @property
    def best_ask(self) -> float:
        return min((price for price, _ in self.asks), default=1.0)

    @property
    def spread(self) -> float:
        return round(self.best_ask - self.best_bid, 4)

    @property
    def mid(self) -> float:
        if not self.bids and not self.asks:
            return 0.5
        if not self.bids:
            return self.best_ask
        if not self.asks:
            return self.best_bid
        return round((self.best_bid + self.best_ask) / 2, 4)

    def depth(self, levels: int = 5) -> dict[str, list[list[float]]]:
        bids = sorted(self.bids, key=lambda x: x[0], reverse=True)[:levels]
        asks = sorted(self.asks, key=lambda x: x[0])[:levels]
        return {
            "bids": [[price, size] for price, size in bids],
            "asks": [[price, size] for price, size in asks],
        }

    def to_redis_mapping(self, *, levels: int = 5) -> dict[bytes, bytes]:
        depth = self.depth(levels=levels)
        return {
            b"best_bid": str(self.best_bid).encode(),
            b"best_ask": str(self.best_ask).encode(),
            b"spread": str(self.spread).encode(),
            b"mid": str(self.mid).encode(),
            b"depth": json.dumps(depth).encode(),
        }
