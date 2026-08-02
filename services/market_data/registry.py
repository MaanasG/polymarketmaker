from dataclasses import dataclass, field


@dataclass
class TokenRegistry:
    """Maps token_id -> Postgres markets.id (and condition_id)."""

    token_to_market_id: dict[str, int] = field(default_factory=dict)
    token_to_condition_id: dict[str, str] = field(default_factory=dict)
    token_ids: list[str] = field(default_factory=list)

    def register(self, token_id: str, market_db_id: int, condition_id: str) -> None:
        self.token_to_market_id[token_id] = market_db_id
        self.token_to_condition_id[token_id] = condition_id
        if token_id not in self.token_ids:
            self.token_ids.append(token_id)

    def market_id_for(self, token_id: str) -> int | None:
        return self.token_to_market_id.get(token_id)
