"""Pakistan Stock Exchange market data via the official PSX Data Portal (dps.psx.com.pk)."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional

import pandas as pd
import requests

from backend.data.psx_symbols import list_psx_symbols, normalize_psx_symbol

_PSX_EOD_URL = "https://dps.psx.com.pk/timeseries/eod/{symbol}"
_PSX_HEADERS = {"User-Agent": "tradebot/1.0", "Accept": "application/json"}
_PSX_TIMEOUT = 25.0


class PSXMarketDataError(RuntimeError):
    pass


class PSXMarketData:
    """Read-only PSX daily OHLCV from the official data portal."""

    _OHLCV_TTL = 3600.0
    _PRICE_TTL = 120.0

    def __init__(self) -> None:
        self._cache: Dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers.update(_PSX_HEADERS)

    def _cache_get(self, key: str):
        with self._lock:
            entry = self._cache.get(key)
            if entry and entry[0] > time.time():
                return entry[1]
        return None

    def _cache_set(self, key: str, value: object, ttl: float) -> None:
        with self._lock:
            self._cache[key] = (time.time() + ttl, value)

    def list_psx_symbols(self, *, limit: int = 80) -> List[str]:
        return list_psx_symbols(limit=limit)

    def _fetch_eod_rows(self, symbol: str) -> List[list]:
        display = normalize_psx_symbol(symbol)
        try:
            resp = self._session.get(
                _PSX_EOD_URL.format(symbol=display),
                timeout=_PSX_TIMEOUT,
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise PSXMarketDataError(f"PSX fetch failed for {display}: {exc}") from exc

        if not payload or payload.get("status") != 1:
            raise PSXMarketDataError(f"No PSX EOD data for {display}")

        rows = payload.get("data") or []
        if not rows:
            raise PSXMarketDataError(f"Empty PSX history for {display}")
        return rows

    @staticmethod
    def _rows_to_ohlcv(rows: List[list], *, limit: int) -> pd.DataFrame:
        """Parse PSX EOD tuples: [unix_ts, close, volume, open]."""
        records = []
        for row in rows[:limit]:
            if not row or len(row) < 4:
                continue
            try:
                ts, close, volume, opn = row[0], float(row[1]), float(row[2]), float(row[3])
            except (TypeError, ValueError):
                continue
            if close <= 0 or opn <= 0:
                continue
            hi = max(close, opn)
            lo = min(close, opn)
            records.append(
                {
                    "time": pd.to_datetime(int(ts), unit="s", utc=True),
                    "open": opn,
                    "high": hi,
                    "low": lo,
                    "close": close,
                    "volume": max(0.0, volume),
                }
            )

        if len(records) < 30:
            raise PSXMarketDataError("Insufficient PSX daily bars")

        df = pd.DataFrame(records).set_index("time").sort_index()
        return df.tail(limit)

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1d",
        *,
        limit: int = 400,
        ttl: Optional[float] = None,
    ) -> pd.DataFrame:
        if timeframe not in ("1d", "1D", "1day"):
            raise PSXMarketDataError(f"PSX data supports daily bars only, not {timeframe}")

        display = normalize_psx_symbol(symbol)
        cache_key = f"ohlcv:{display}:{limit}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached.copy()  # type: ignore[union-attr]

        rows = self._fetch_eod_rows(display)
        df = self._rows_to_ohlcv(rows, limit=limit)
        self._cache_set(cache_key, df, ttl if ttl is not None else self._OHLCV_TTL)
        return df.copy()

    def fetch_ticker_price(self, symbol: str, *, ttl: Optional[float] = None) -> float:
        display = normalize_psx_symbol(symbol)
        cache_key = f"price:{display}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return float(cached)

        df = self.fetch_ohlcv(display, "1d", limit=5, ttl=ttl)
        price = float(df["close"].iloc[-1])
        self._cache_set(cache_key, price, ttl if ttl is not None else self._PRICE_TTL)
        return price

    def fetch_prices(self, symbols: List[str], *, max_workers: int = 8) -> Dict[str, float]:
        out: Dict[str, float] = {}
        unique = [normalize_psx_symbol(s) for s in symbols]
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(self.fetch_ticker_price, sym): sym for sym in unique}
            for fut in as_completed(futures):
                sym = futures[fut]
                try:
                    out[sym] = fut.result()
                except PSXMarketDataError:
                    continue
        return out

    def prefetch_ohlcv(self, symbols: List[str], *, limit: int = 400, max_workers: int = 8) -> None:
        """Warm cache for many symbols in parallel (used before rank scan)."""
        unique = [normalize_psx_symbol(s) for s in symbols]

        def _load(sym: str) -> None:
            try:
                self.fetch_ohlcv(sym, "1d", limit=limit)
            except PSXMarketDataError:
                pass

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            list(pool.map(_load, unique))


_psx_client: Optional[PSXMarketData] = None
_psx_lock = threading.Lock()


def get_psx_market_data() -> PSXMarketData:
    global _psx_client
    with _psx_lock:
        if _psx_client is None:
            _psx_client = PSXMarketData()
        return _psx_client
