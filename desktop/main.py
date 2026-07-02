"""Native Windows application launcher.

Boots the FastAPI backend on a background thread, waits for it to become
healthy, then opens a native desktop window (pywebview / Edge WebView2 on
Windows) pointing at the local dashboard.

Run with:  python -m desktop.main
Or build a standalone .exe with PyInstaller (see build_exe.py / tradebot.spec).
"""
from __future__ import annotations

import threading
import time
import urllib.request

import uvicorn
import webview

from backend.config import get_settings


class _Server(uvicorn.Server):
    """uvicorn server that can run in a thread and signals readiness."""

    def install_signal_handlers(self) -> None:  # noqa: D401 - disable in thread
        pass


def _wait_for_health(url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def main() -> None:
    settings = get_settings()
    host, port = settings.host, settings.port
    base = f"http://{host}:{port}"

    config = uvicorn.Config("backend.app:app", host=host, port=port, log_level="warning")
    server = _Server(config)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    if not _wait_for_health(f"{base}/health"):
        print("Backend failed to start in time.")

    window = webview.create_window(
        "KuCoin TradeBot",
        url=base,
        width=1380,
        height=900,
        min_size=(1024, 700),
        background_color="#0b0e14",
    )

    try:
        webview.start()  # blocks until the window is closed
    finally:
        server.should_exit = True


if __name__ == "__main__":
    main()
