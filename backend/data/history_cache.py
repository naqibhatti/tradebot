"""Paginated OHLCV download + on-disk cache for long ML training windows."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd

from backend.config import DATA_DIR
from backend.data.market_data import MarketData, MarketDataError

_CACHE_DIR = DATA_DIR / "history_cache"
_META_SUFFIX = ".meta.json"


def _symbol_key(symbol: str) -> str:
    return symbol.replace("/", "_").upper()


def cache_path(symbol: str, timeframe: str, days: int) -> Path:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return _CACHE_DIR / f"{_symbol_key(symbol)}_{timeframe}_{days}d.npz"


def meta_path(symbol: str, timeframe: str, days: int) -> Path:
    return cache_path(symbol, timeframe, days).with_suffix(_META_SUFFIX)


def load_cached(symbol: str, timeframe: str, days: int) -> Optional[pd.DataFrame]:
    path = cache_path(symbol, timeframe, days)
    if not path.exists():
        return None
    try:
        data = np.load(path, allow_pickle=True)
        idx = pd.to_datetime(data["timestamps"], utc=True)
        df = pd.DataFrame(
            {
                "open": data["open"],
                "high": data["high"],
                "low": data["low"],
                "close": data["close"],
                "volume": data["volume"],
            },
            index=idx,
        )
        return df.sort_index()
    except Exception:  # noqa: BLE001
        return None


def save_cache(df: pd.DataFrame, symbol: str, timeframe: str, days: int, meta: dict) -> None:
    path = cache_path(symbol, timeframe, days)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        timestamps=df.index.astype(np.int64).values,
        open=df["open"].to_numpy(dtype=np.float32),
        high=df["high"].to_numpy(dtype=np.float32),
        low=df["low"].to_numpy(dtype=np.float32),
        close=df["close"].to_numpy(dtype=np.float32),
        volume=df["volume"].to_numpy(dtype=np.float32),
    )
    meta_path(symbol, timeframe, days).write_text(json.dumps(meta, indent=2))


def fetch_history_days(
    market: MarketData,
    symbol: str,
    timeframe: str = "1m",
    days: int = 1095,
    *,
    progress: Optional[Callable[[dict], None]] = None,
    max_bars: Optional[int] = None,
) -> pd.DataFrame:
    """Download up to ``days`` of candles, paginating backward from now."""
    tf_ms = int(market.exchange.parse_timeframe(timeframe) * 1000)
    target_bars = int(days * 24 * 60 / (tf_ms / 60000.0))
    if max_bars:
        target_bars = min(target_bars, max_bars)

    cached = load_cached(symbol, timeframe, days)
    if cached is not None and len(cached) >= target_bars * 0.95:
        if progress:
            progress({"phase": "cache", "bars": len(cached), "target": target_bars, "pct": 100.0})
        return cached.iloc[-target_bars:]

    market._ensure_markets()
    chunk = 750
    collected: list = []
    since: Optional[int] = None

    def _report(phase: str, n: int) -> None:
        if progress:
            pct = min(99.0, n / max(1, target_bars) * 100.0)
            progress({"phase": phase, "bars": n, "target": target_bars, "pct": round(pct, 1)})

    try:
        if since is None:
            raw = market.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=chunk)
            if not raw:
                raise MarketDataError(f"No OHLCV for {symbol}")
            collected = list(raw)
            since = collected[0][0] - tf_ms * chunk

        while len(collected) < target_bars:
            older = market.exchange.fetch_ohlcv(
                symbol, timeframe=timeframe, since=max(0, since), limit=chunk,
            )
            if not older:
                break
            oldest_ts = collected[0][0] if collected else None
            older = [c for c in older if oldest_ts is None or c[0] < oldest_ts]
            if not older:
                since -= tf_ms * chunk
                if since < 0:
                    break
                time.sleep(market.exchange.rateLimit / 1000.0 if market.exchange.rateLimit else 0.2)
                continue
            collected = older + collected
            since = collected[0][0] - tf_ms * chunk
            _report("download", len(collected))
            time.sleep(market.exchange.rateLimit / 1000.0 if market.exchange.rateLimit else 0.15)
            if len(collected) >= target_bars:
                break
    except Exception as exc:  # noqa: BLE001
        if not collected:
            raise MarketDataError(f"History fetch failed: {exc}") from exc

    collected = collected[-target_bars:]
    df = pd.DataFrame(collected, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df = df.set_index("datetime").sort_index()
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna()

    meta = {
        "symbol": symbol,
        "timeframe": timeframe,
        "days_requested": days,
        "bars": len(df),
        "start": df.index[0].isoformat() if len(df) else None,
        "end": df.index[-1].isoformat() if len(df) else None,
    }
    save_cache(df, symbol, timeframe, days, meta)
    if progress:
        progress({"phase": "done", "bars": len(df), "target": target_bars, "pct": 100.0})
    return df
