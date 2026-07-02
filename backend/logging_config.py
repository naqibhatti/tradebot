"""Structured file logging for the trade bot."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from backend.config import DATA_DIR, get_settings


def setup_logging() -> None:
    settings = get_settings()
    log_path = Path(settings.log_file) if settings.log_file else DATA_DIR / "tradebot.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return

    root.setLevel(logging.INFO)
    handler = RotatingFileHandler(
        log_path, maxBytes=2_000_000, backupCount=5, encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    root.addHandler(handler)
    logging.getLogger("tradebot").info("Logging initialized -> %s", log_path)
