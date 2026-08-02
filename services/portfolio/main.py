from __future__ import annotations

import asyncio
import logging
import signal

from services.portfolio.engine import run_portfolio_loop
from shared.config import get_settings
from shared.db.session import close_db, get_session_factory
from shared.redis_client import close_redis, get_redis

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
    stop = asyncio.Event()

    def _request_stop(*_: object) -> None:
        stop.set()

    try:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _request_stop)
            except NotImplementedError:
                signal.signal(sig, lambda *_: _request_stop())
    except Exception:
        logger.debug("signal handlers not fully available", exc_info=True)

    logger.info(
        "portfolio engine snapshot every %ds initial_cash=%.0f",
        settings.portfolio_snapshot_seconds,
        settings.initial_cash,
    )

    worker = asyncio.create_task(
        run_portfolio_loop(
            redis,
            session_factory,
            settings,
            interval_seconds=settings.portfolio_snapshot_seconds,
        ),
        name="portfolio",
    )
    stopper = asyncio.create_task(stop.wait(), name="stop")
    done, pending = await asyncio.wait(
        [worker, stopper],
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
            logger.error("portfolio exited with error: %s", exc)

    await close_redis()
    await close_db()
    logger.info("portfolio shut down")


if __name__ == "__main__":
    asyncio.run(main())
