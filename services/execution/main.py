from __future__ import annotations

import asyncio
import logging
import signal

from services.execution.engine import run_execution_loop
from services.execution.paper import PaperExecutionEngine
from services.risk.engine import RiskEngine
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
    engine = PaperExecutionEngine(
        position_size_usd=settings.position_size_usd,
        max_position_shares=settings.max_position_shares,
        slippage=settings.paper_slippage,
    )
    risk = RiskEngine(
        max_single_position=settings.max_single_position,
        max_total_exposure=settings.max_total_exposure,
        max_concentration=settings.max_concentration,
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
                signal.signal(sig, lambda *_: _request_stop())
    except Exception:
        logger.debug("signal handlers not fully available", exc_info=True)

    logger.info(
        "paper execution poll=%dms size=$%.0f max_shares=%d slippage=%.2f risk_pos=%d",
        settings.execution_poll_ms,
        settings.position_size_usd,
        settings.max_position_shares,
        settings.paper_slippage,
        settings.max_single_position,
    )

    worker = asyncio.create_task(
        run_execution_loop(
            redis,
            session_factory,
            engine,
            risk=risk,
            initial_cash=settings.initial_cash,
            poll_ms=settings.execution_poll_ms,
        ),
        name="execution",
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
            logger.error("execution exited with error: %s", exc)

    await close_redis()
    await close_db()
    logger.info("execution shut down")


if __name__ == "__main__":
    asyncio.run(main())
