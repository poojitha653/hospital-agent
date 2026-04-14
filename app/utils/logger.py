"""
app/utils/logger.py

Centralised logging for the entire application.
Every agent action, API call, and error gets logged here.

This is your audit trail — critical for healthcare systems.
"""

import logging
import sys
from app.utils.config import settings


def get_logger(name: str) -> logging.Logger:
    """
    Returns a configured logger for the given module name.

    Usage:
        from app.utils.logger import get_logger
        logger = get_logger(__name__)
        logger.info("Agent started planning phase")
        logger.error("Slot booking failed", exc_info=True)
    """
    logger = logging.getLogger(name)

    if logger.handlers:
        return logger   # already configured, don't add duplicate handlers

    logger.setLevel(logging.DEBUG if settings.app_env == "development" else logging.INFO)

    # Console handler — outputs to terminal
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG)

    # Format: timestamp | level | module | message
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)

    return logger
