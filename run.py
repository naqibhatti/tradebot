"""Run the KuCoin TradeBot backend (browser-accessible dashboard).

Usage:
    python run.py

Then open http://127.0.0.1:8000 in your browser. For the native Windows
application window, use:  python -m desktop.main
"""
from __future__ import annotations

import uvicorn

from backend.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "backend.app:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
