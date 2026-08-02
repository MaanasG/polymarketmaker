from __future__ import annotations

import asyncio
import logging
import signal

from shared.config import get_settings
from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis
from services.market_data.bootstrap import bootstrap_markets
from services.market_data.snapshots import snapshot_loop
from services.market_data.watchdog import staleness_watchdog
from services.market_data.ws_pool import run_subscription_pool

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


async def main() -> None:
    settings = get_settings()
    logging.getLogger().setLevel(settings.log_level.upper())

    redis = await get_redis()
    session_factory = get_session_factory()

    logger.info("Bootstrapping markets (limit=%d)...", settings.curated_market_limit)
    registry = await bootstrap_markets(redis, session_factory, settings)
    if not registry.token_ids:
        raise SystemExit("bootstrap returned no tokens — check Gamma API / filters")

    logger.info(
        "Starting services for %d tokens across %d markets",
        len(registry.token_ids),
        len(set(registry.token_to_condition_id.values())),
    )

    stop = asyncio.Event()

    def _request_stop(*_: object) -> None:
        stop.set()

    try:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _request_stop)
            except NotImplementedError:
                # Windows: signal handlers limited
                signal.signal(sig, lambda *_: _request_stop())
    except Exception:
        logger.debug("signal handlers not fully available", exc_info=True)

    tasks = [
        asyncio.create_task(
            run_subscription_pool(registry.token_ids, redis, settings),
            name="ws_pool",
        ),
        asyncio.create_task(
            staleness_watchdog(redis, registry.token_ids),
            name="watchdog",
        ),
        asyncio.create_task(
            snapshot_loop(redis, session_factory, registry, interval=60),
            name="snapshots",
        ),
    ]

    stopper = asyncio.create_task(stop.wait(), name="stop")
    done, pending = await asyncio.wait(
        [*tasks, stopper],
        return_when=asyncio.FIRST_COMPLETED,
    )

    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)

    for task in done:
        if task is stopper:
            continue
        exc = task.exception()
        if exc:
            logger.error("Service %s exited with error: %s", task.get_name(), exc)

    await close_redis()
    await close_db()
    logger.info("market_data shut down")


if __name__ == "__main__":
    asyncio.run(main())
