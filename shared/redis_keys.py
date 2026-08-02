ORDERBOOK_KEY = "ob:{token_id}"
ORDERBOOK_FULL_KEY = "ob:{token_id}:full"
POSITION_KEY = "pos:{market_id}"
OPPORTUNITY_KEY = "opp:latest"
PORTFOLIO_KEY = "portfolio"
MARKET_CACHE_KEY = "market:{market_id}:meta"
FAIR_PRICE_KEY = "fair:{token_id}"


def orderbook_key(token_id: str) -> str:
    return f"ob:{token_id}"


def orderbook_full_key(token_id: str) -> str:
    return f"ob:{token_id}:full"


def position_key(market_id: str) -> str:
    return f"pos:{market_id}"


def market_cache_key(market_id: str) -> str:
    return f"market:{market_id}:meta"


def fair_price_key(token_id: str) -> str:
    return f"fair:{token_id}"
