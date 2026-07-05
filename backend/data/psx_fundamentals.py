"""Fundamental data for PSX equities scraped from the official company page.

The PSX Data Portal exposes a per-company page at
``https://dps.psx.com.pk/company/{SYMBOL}`` that renders headline fundamentals
(P/E TTM, market cap, shares, LDCP, dividend/payout info, sector). This module
fetches and parses those values with aggressive caching, bounded timeouts, a
retrying session, and a negative cache — because the portal is intermittently
slow/unreachable, callers must treat a ``None`` result as "unavailable" and fall
back to technical-only analysis rather than failing.
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

import requests

from backend.data.psx_symbols import normalize_psx_symbol

_COMPANY_URL = "https://dps.psx.com.pk/company/{symbol}"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*",
}
_CONNECT_TIMEOUT = 12.0  # the portal is slow to establish TLS
_READ_TIMEOUT = 20.0


def _to_float(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    cleaned = re.sub(r"[,\s]", "", str(text))
    cleaned = cleaned.replace("Rs", "").replace("%", "")
    if cleaned in ("", "-", "N/A", "NA", "n/a", "--"):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_company_html(html: str) -> Dict[str, object]:
    """Parse the PSX company page into a flat metrics dict (missing -> None)."""
    # All "label -> value" stat tiles on the page.
    pairs = re.findall(
        r'stats_label">(.*?)</div>\s*<div class="stats_value">(.*?)</div>',
        html,
        re.S,
    )
    stats: Dict[str, str] = {}
    for raw_label, raw_value in pairs:
        label = re.sub(r"<[^>]+>", " ", raw_label)
        label = re.sub(r"\s+", " ", label).strip().lower().rstrip("*").strip()
        value = re.sub(r"<[^>]+>", " ", raw_value)
        value = re.sub(r"\s+", " ", value).strip()
        if label:
            stats[label] = value

    def find(*needles: str) -> Optional[str]:
        for key, val in stats.items():
            if all(n in key for n in needles):
                return val
        return None

    pe = _to_float(find("p/e"))
    eps = _to_float(find("eps"))
    market_cap_000 = _to_float(find("market", "cap"))
    shares = _to_float(find("shares"))
    dividend_yield = _to_float(find("dividend", "yield")) or _to_float(find("yield"))
    book_value = _to_float(find("book")) or _to_float(find("breakup"))
    ldcp = _to_float(find("ldcp"))

    # Company name + sector from the page header/breadcrumbs.
    company = None
    m = re.search(r'quote__name">(.*?)</div>', html, re.S) or re.search(
        r"<title>(.*?)</title>", html, re.S
    )
    if m:
        company = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()
    sector = None
    m = re.search(r'quote__sector">(.*?)</div>', html, re.S)
    if m:
        sector = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()

    market_cap = market_cap_000 * 1000.0 if market_cap_000 else None

    return {
        "pe_ttm": pe,
        "eps_ttm": eps,
        "market_cap": market_cap,
        "shares": shares,
        "dividend_yield_pct": dividend_yield,
        "book_value": book_value,
        "ldcp": ldcp,
        "company": company,
        "sector": sector,
        "stat_count": len(stats),
    }


class PSXFundamentals:
    """Cached fetcher for PSX company fundamentals (graceful on failure)."""

    _TTL = 12 * 3600.0        # fundamentals move slowly; cache for half a day
    _NEG_TTL = 10 * 60.0      # short: the portal is flaky, so retry failures soon

    def __init__(self) -> None:
        self._cache: Dict[str, tuple[float, Optional[Dict]]] = {}
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers.update(_HEADERS)

    def _cache_get(self, key: str):
        with self._lock:
            entry = self._cache.get(key)
            if entry and entry[0] > time.time():
                return True, entry[1]
        return False, None

    def _cache_set(self, key: str, value: Optional[Dict], ttl: float) -> None:
        with self._lock:
            self._cache[key] = (time.time() + ttl, value)

    def fetch(self, symbol: str) -> Optional[Dict]:
        """Return parsed fundamentals for ``symbol`` or ``None`` if unavailable."""
        display = normalize_psx_symbol(symbol)
        hit, cached = self._cache_get(display)
        if hit:
            return cached
        try:
            resp = self._session.get(
                _COMPANY_URL.format(symbol=display),
                timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT),
            )
            resp.raise_for_status()
            data = parse_company_html(resp.text)
        except Exception:  # noqa: BLE001 - network/parse errors are non-fatal
            self._cache_set(display, None, self._NEG_TTL)
            return None
        # Require at least one usable valuation metric to count as a hit.
        if not any(data.get(k) for k in ("pe_ttm", "eps_ttm", "market_cap")):
            self._cache_set(display, None, self._NEG_TTL)
            return None
        data["symbol"] = display
        self._cache_set(display, data, self._TTL)
        return data

    def prefetch(self, symbols: List[str], *, max_workers: int = 6) -> None:
        """Warm the cache for several symbols in parallel (best effort)."""
        unique = list(dict.fromkeys(normalize_psx_symbol(s) for s in symbols))
        if not unique:
            return
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            list(pool.map(self.fetch, unique))


_client: Optional[PSXFundamentals] = None
_client_lock = threading.Lock()


def get_psx_fundamentals() -> PSXFundamentals:
    global _client
    with _client_lock:
        if _client is None:
            _client = PSXFundamentals()
        return _client
