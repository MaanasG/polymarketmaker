from __future__ import annotations

import asyncio
import logging
import signal

from services.order_book.engine import run_enrichment_loop
from shared.config import get_settings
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
        "order_book engine polling every %dms (depth=%d)",
        settings.order_book_poll_ms,
        settings.order_book_depth_levels,
    )

    worker = asyncio.create_task(
        run_enrichment_loop(
            redis,
            poll_ms=settings.order_book_poll_ms,
            depth_levels=settings.order_book_depth_levels,
        ),
        name="order_book",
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
            logger.error("order_book exited with error: %s", exc)

    await close_redis()
    logger.info("order_book shut down")


if __name__ == "__main__":
    asyncio.run(main())
