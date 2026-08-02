from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Polymarket
    poly_api_key: str = ""
    poly_api_secret: str = ""
    poly_passphrase: str = ""
    poly_wallet_address: str = ""

    # Postgres
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "polymarket_mm"
    postgres_user: str = "mmuser"
    postgres_password: str = "mmpass"

    # Redis
    redis_url: str = "redis://localhost:6379"

    # App
    initial_cash: float = 10_000.0
    min_edge_pct: float = 0.05
    log_level: str = "INFO"
    markets_per_ws_connection: int = 50
    curated_market_limit: int = 30
    order_book_poll_ms: int = 250
    order_book_depth_levels: int = 5
    pricing_poll_ms: int = 250
    pricing_model: str = "midpoint"
    opportunity_poll_ms: int = 500
    max_spread: float = 0.3
    min_liquidity: float = 100.0
    persist_all_edges: bool = True
    execution_poll_ms: int = 500
    position_size_usd: float = 50.0
    max_position_shares: int = 500
    paper_slippage: float = 0.01
    portfolio_snapshot_seconds: int = 60
    max_single_position: int = 500
    max_total_exposure: float = 5_000.0
    max_concentration: float = 0.30

    @property
    def postgres_dsn(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def postgres_dsn_sync(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
