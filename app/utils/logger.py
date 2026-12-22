"""Console logging, configured from settings."""

import sys

from loguru import logger

from app.config import get_settings

logger.remove()
logger.add(
    sys.stderr,
    format="<green>{time:HH:mm:ss}</green> <level>{level: <7}</level> <cyan>{name}</cyan> {message}",
    level=get_settings().log_level.upper(),
    diagnose=False,  # never print variable values, which may include credentials
)

__all__ = ["logger"]
