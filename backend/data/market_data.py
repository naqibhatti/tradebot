"""KuCoin market data access via ccxt.

Provides OHLCV candles and live tickers. Uses the public API for all market
data (no credentials required), so DEMO mode works out of the box. The same
client is reused (with credentials) for live order placement by the live broker.

Includes a small in-memory TTL cache to avoid hammering the exchange and to
respect rate limits (ccxt's ``enableRateLimit`` is on as well).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import ccxt
import pandas as pd

from backend.config import get_settings


@dataclass
class _CacheEntry:
    value: object
    expires_at: float


class MarketDataError(RuntimeError):
    pass


class MarketData:
    """Thin, thread-safe wrapper around a ccxt KuCoin client."""

    def __init__(self, with_credentials: bool = False) -> None:
        settings = get_settings()
        params = {
            "enableRateLimit": True,
            "timeout": 20_000,
        }
        if with_credentials:
            from backend.credentials.kucoin import get_kucoin_credentials

            api_key, api_secret, api_passphrase = get_kucoin_credentials()
            if api_key and api_secret and api_passphrase:
                params.update(
                    {
                        "apiKey": api_key,
                        "secret": api_secret,
                        "password": api_passphrase,
                    }
                )
        self.exchange = ccxt.kucoin(params)
        self._cache: Dict[str, _CacheEntry] = {}
        self._lock = threading.Lock()
        self._markets_loaded = False
        self._futures_exchange: Optional[ccxt.kucoinfutures] = None

    def get_futures_exchange(self) -> ccxt.kucoinfutures:
        """Authenticated KuCoin Futures client (live orders / balance)."""
        from backend.credentials.kucoin import get_kucoin_credentials, has_kucoin_credentials

        if not has_kucoin_credentials():
            raise MarketDataError("KuCoin API credentials required for futures trading")
        if self._futures_exchange is None:
            api_key, api_secret, api_passphrase = get_kucoin_credentials()
            self._futures_exchange = ccxt.kucoinfutures(
                {
                    "apiKey": api_key,
                    "secret": api_secret,
                    "password": api_passphrase,
                    "enableRateLimit": True,
                    "timeout": 20_000,
                }
            )
        return self._futures_exchange

    @staticmethod
    def perp_symbol(symbol: str) -> str:
        """Spot symbol -> KuCoin perpetual symbol (e.g. BTC/USDT -> BTC/USDT:USDT)."""
        return symbol if ":USDT" in symbol else f"{symbol}:USDT"

    # -- internal cache helpers -------------------------------------------
    def _cache_get(self, key: str):
        with self._lock:
            entry = self._cache.get(key)
            if entry and entry.expires_at > time.time():
                return entry.value
            if entry:
                self._cache.pop(key, None)
        return None

    def _cache_set(self, key: str, value, ttl: float) -> None:
        with self._lock:
            self._cache[key] = _CacheEntry(value=value, expires_at=time.time() + ttl)

    def _ensure_markets(self) -> None:
        if not self._markets_loaded:
            try:
                self.exchange.load_markets()
                self._markets_loaded = True
            except Exception as exc:  # noqa: BLE001
                raise MarketDataError(f"Failed to load KuCoin markets: {exc}") from exc

    # -- public API -------------------------------------------------------
    def fetch_ticker_price(self, symbol: str, ttl: float = 5.0) -> float:
        """Latest traded price for a symbol (cached briefly)."""
        cached = self._cache_get(f"price:{symbol}")
        if cached is not None:
            return cached  # type: ignore[return-value]
        self._ensure_markets()
        try:
            ticker = self.exchange.fetch_ticker(symbol)
        except Exception as exc:  # noqa: BLE001
            raise MarketDataError(f"fetch_ticker({symbol}) failed: {exc}") from exc
        price = float(ticker.get("last") or ticker.get("close") or 0.0)
        if price <= 0:
            raise MarketDataError(f"Invalid price for {symbol}: {price}")
        self._cache_set(f"price:{symbol}", price, ttl)
        return price

    def fetch_prices(self, symbols: List[str], ttl: float = 8.0) -> Dict[str, float]:
        """Fetch prices for many symbols using ONE batched request when possible.

        This is the key to avoiding KuCoin rate limits: instead of one HTTP
        request per symbol (12+ per call, several times a second from the
        dashboard), we serve from a short-lived cache and, on a miss, pull all
        tickers in a single ``fetch_tickers`` request. Falls back to per-symbol
        fetches only if the batch endpoint fails.
        """
        out: Dict[str, float] = {}

        # 1) Serve whatever is still warm in the per-symbol cache.
        for sym in symbols:
            cached = self._cache_get(f"price:{sym}")
            if cached is not None:
                out[sym] = cached  # type: ignore[assignment]
        missing = [s for s in symbols if s not in out]
        if not missing:
            return out

        # 2) One batched request for everything we still need.
        try:
            self._ensure_markets()
            tickers = self.exchange.fetch_tickers()  # single request for all markets
            for sym in list(missing):
                t = tickers.get(sym)
                if not t:
                    continue
                price = float(t.get("last") or t.get("close") or 0.0)
                if price > 0:
                    out[sym] = price
                    self._cache_set(f"price:{sym}", price, ttl)
            missing = [s for s in missing if s not in out]
        except Exception:  # noqa: BLE001
            pass  # fall through to per-symbol

        # 3) Fallback: fetch any stragglers individually.
        for sym in missing:
            try:
                out[sym] = self.fetch_ticker_price(sym)
            except MarketDataError:
                continue
        return out

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 300,
        ttl: float = 30.0,
    ) -> pd.DataFrame:
        """Return a DataFrame indexed by timestamp with OHLCV columns."""
        key = f"ohlcv:{symbol}:{timeframe}:{limit}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached  # type: ignore[return-value]
        self._ensure_markets()
        try:
            raw = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except Exception as exc:  # noqa: BLE001
            raise MarketDataError(f"fetch_ohlcv({symbol}) failed: {exc}") from exc
        if not raw:
            raise MarketDataError(f"No OHLCV data returned for {symbol}")
        df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df = df.set_index("datetime")
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna()
        self._cache_set(key, df, ttl)
        return df

    def fetch_ohlcv_history(
        self,
        symbol: str,
        timeframe: str = "1h",
        bars: int = 1000,
        ttl: float = 120.0,
    ) -> pd.DataFrame:
        """Fetch up to ``bars`` candles, paginating when the exchange limit is exceeded."""
        bars = max(50, min(int(bars), 5000))
        if bars <= 1500:
            return self.fetch_ohlcv(symbol, timeframe, limit=bars, ttl=ttl)

        key = f"ohlcv_hist:{symbol}:{timeframe}:{bars}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached  # type: ignore[return-value]

        self._ensure_markets()
        tf_ms = int(self.exchange.parse_timeframe(timeframe) * 1000)
        chunk = 750
        collected: list = []

        try:
            raw = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=chunk)
            if not raw:
                raise MarketDataError(f"No OHLCV history for {symbol}")
            collected = list(raw)
            while len(collected) < bars:
                oldest_ts = collected[0][0]
                since = max(0, oldest_ts - tf_ms * chunk)
                older = self.exchange.fetch_ohlcv(
                    symbol, timeframe=timeframe, since=since, limit=chunk
                )
                if not older:
                    break
                older = [c for c in older if c[0] < oldest_ts]
                if not older:
                    break
                collected = older + collected
        except Exception as exc:  # noqa: BLE001
            if not collected:
                raise MarketDataError(f"fetch_ohlcv_history({symbol}) failed: {exc}") from exc

        collected = collected[-bars:]
        df = pd.DataFrame(collected, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df = df.set_index("datetime")
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna()
        self._cache_set(key, df, ttl)
        return df

    def fetch_balance(self) -> Optional[dict]:
        """Live account balance (requires credentials). None if unavailable."""
        try:
            return self.exchange.fetch_balance()
        except Exception:  # noqa: BLE001
            return None

    def fetch_funding_rate(self, symbol: str, ttl: float = 300.0) -> float:
        """Latest perpetual funding rate for a symbol (best-effort).

        Uses a lazily-created KuCoin *futures* client. Returns 0.0 if the
        perpetual isn't available or the call fails. Funding is a fraction per
        settlement interval (e.g. 0.0001 = 0.01%).
        """
        cached = self._cache_get(f"funding:{symbol}")
        if cached is not None:
            return cached  # type: ignore[return-value]
        rate = 0.0
        try:
            if not hasattr(self, "_futures_client") or self._futures_client is None:
                from backend.credentials.kucoin import has_kucoin_credentials

                if has_kucoin_credentials():
                    self._futures_client = self.get_futures_exchange()
                else:
                    self._futures_client = ccxt.kucoinfutures({"enableRateLimit": True, "timeout": 15_000})
            perp = self.perp_symbol(symbol)
            data = self._futures_client.fetch_funding_rate(perp)
            rate = float(data.get("fundingRate") or 0.0)
        except Exception:  # noqa: BLE001
            rate = 0.0
        self._cache_set(f"funding:{symbol}", rate, ttl)
        return rate

    def list_top_usdt_symbols(self, limit: int = 40) -> List[str]:
        """Return the most liquid USDT spot pairs on KuCoin (by 24h quote volume)."""
        cache_key = f"top_usdt:{limit}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached  # type: ignore[return-value]
        self._ensure_markets()
        try:
            tickers = self.exchange.fetch_tickers()
        except Exception as exc:  # noqa: BLE001
            raise MarketDataError(f"fetch_tickers failed: {exc}") from exc
        scored: List[tuple[float, str]] = []
        for sym, t in tickers.items():
            if not sym.endswith("/USDT") or ":USDT" in sym:
                continue
            market = self.exchange.markets.get(sym) or {}
            if not market.get("active", True):
                continue
            vol = float(t.get("quoteVolume") or t.get("baseVolume") or 0.0)
            if vol <= 0:
                continue
            scored.append((vol, sym))
        scored.sort(key=lambda x: x[0], reverse=True)
        out = [sym for _, sym in scored[: max(1, int(limit))]]
        self._cache_set(cache_key, out, ttl=600.0)
        return out

    def fetch_spread_bps(self, symbol: str, ttl: float = 5.0) -> float:
        """Bid-ask spread in basis points (0 if unavailable)."""
        cached = self._cache_get(f"spread:{symbol}")
        if cached is not None:
            return cached  # type: ignore[return-value]
        self._ensure_markets()
        spread_bps = 0.0
        try:
            ticker = self.exchange.fetch_ticker(symbol)
            bid = float(ticker.get("bid") or 0.0)
            ask = float(ticker.get("ask") or 0.0)
            if bid > 0 and ask > 0:
                mid = (bid + ask) / 2.0
                spread_bps = (ask - bid) / mid * 10_000.0
        except Exception:  # noqa: BLE001
            spread_bps = 0.0
        self._cache_set(f"spread:{symbol}", spread_bps, ttl)
        return spread_bps


# Module-level singletons so the engine and brokers share clients/caches.
_public_client: Optional[MarketData] = None
_private_client: Optional[MarketData] = None
_singleton_lock = threading.Lock()


def get_market_data() -> MarketData:
    global _public_client
    with _singleton_lock:
        if _public_client is None:
            _public_client = MarketData(with_credentials=False)
        return _public_client


def get_private_market_data() -> MarketData:
    global _private_client
    with _singleton_lock:
        if _private_client is None:
            _private_client = MarketData(with_credentials=True)
        return _private_client


def reset_private_market_data() -> None:
    """Recreate the authenticated client after credentials change."""
    global _private_client
    with _singleton_lock:
        _private_client = None
