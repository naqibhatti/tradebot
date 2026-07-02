"""Discover upcoming KuCoin spot listings from the public symbols API."""
from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.request
from typing import Any, Dict, List

KUCOIN_SYMBOLS_URL = "https://api.kucoin.com/api/v2/symbols"


def _ms_to_utc(ms: int | float | None) -> dt.datetime | None:
    if not ms:
        return None
    try:
        return dt.datetime.fromtimestamp(float(ms) / 1000.0, tz=dt.timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def fetch_upcoming_kucoin_listings() -> List[Dict[str, Any]]:
    """Return USDT pairs with a future trading start time (not yet trading)."""
    try:
        req = urllib.request.Request(
            KUCOIN_SYMBOLS_URL,
            headers={"User-Agent": "KuCoinTradeBot/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError):
        return []

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []

    now = dt.datetime.now(dt.timezone.utc)
    out: List[Dict[str, Any]] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        quote = str(row.get("quoteCurrency") or "").upper()
        if quote != "USDT":
            continue
        if row.get("enableTrading"):
            continue
        base = str(row.get("baseCurrency") or "").upper()
        if not base:
            continue
        launch = _ms_to_utc(row.get("tradingStartTime") or row.get("previewEnableStartTime"))
        if launch is None or launch <= now:
            continue
        out.append(
            {
                "symbol": f"{base}/USDT",
                "base_currency": base,
                "launch_at": launch.isoformat(),
                "source": "kucoin",
                "notes": str(row.get("symbol") or ""),
            }
        )

    out.sort(key=lambda x: x["launch_at"])
    return out
