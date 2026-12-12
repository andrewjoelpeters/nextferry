"""Let the service supervisor replace a process stuck inside a refresh."""

import logging
import os
from contextlib import contextmanager
from threading import Timer

logger = logging.getLogger(__name__)


def _exit_stalled_refresh(operation):
    logger.critical(
        "%s made no progress before its deadline; exiting for restart", operation
    )
    os._exit(1)


@contextmanager
def refresh_watchdog(operation, seconds=180):
    timer = Timer(seconds, _exit_stalled_refresh, args=(operation,))
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
