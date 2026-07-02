"""Optional trade alerts via webhook or Telegram."""
from __future__ import annotations

import logging
import threading
from typing import Optional

import requests

from backend.config import get_settings

_log = logging.getLogger("tradebot.notify")


def _send_telegram(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    requests.post(url, json={"chat_id": chat_id, "text": text[:4000]}, timeout=10)


def _send_webhook(url: str, text: str) -> None:
    requests.post(url, json={"text": text, "content": text}, timeout=10)


def notify_async(message: str, level: str = "info") -> None:
    """Fire-and-forget alert; never blocks the trading loop."""
    settings = get_settings()
    if not settings.webhook_url and not settings.telegram_bot_token:
        return

    prefix = f"[TradeBot/{level.upper()}] "
    text = prefix + message

    def _run() -> None:
        try:
            if settings.webhook_url:
                _send_webhook(settings.webhook_url, text)
            if settings.telegram_bot_token and settings.telegram_chat_id:
                _send_telegram(settings.telegram_bot_token, settings.telegram_chat_id, text)
        except Exception as exc:  # noqa: BLE001
            _log.warning("Notification failed: %s", exc)

    threading.Thread(target=_run, name="Notify", daemon=True).start()


def notify_trade(action: str, symbol: str, side: str, price: float, extra: str = "") -> None:
    msg = f"{action} {side.upper()} {symbol} @ {price:.4f}"
    if extra:
        msg += f" — {extra}"
    notify_async(msg, level="trade")


def notify_exit(symbol: str, side: str, price: float, reason: str, pnl: float = 0.0) -> None:
    sign = "+" if pnl >= 0 else ""
    msg = f"CLOSE {side.upper()} {symbol} @ {price:.4f} ({reason}) PnL {sign}{pnl:.2f}"
    notify_async(msg, level="trade")


def notify_drawdown_kill(drawdown_pct: float, equity: float) -> None:
    notify_async(
        f"Daily drawdown kill-switch: {drawdown_pct:.1f}% (equity ${equity:.2f}) — new entries paused",
        level="warn",
    )


def notify_circuit_breaker(reason: str) -> None:
    notify_async(f"Circuit breaker: {reason}", level="error")


def notify_engine_error(message: str) -> None:
    notify_async(f"Engine error: {message}", level="error")


def notify_reconcile(message: str) -> None:
    notify_async(message, level="warn")
