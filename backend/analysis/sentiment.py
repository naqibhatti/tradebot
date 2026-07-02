"""Internet sentiment analysis behind each trade.

Design: a set of pluggable *providers* each return a list of short text items
relevant to a symbol/base asset. Texts are scored locally with VADER (no API
key, fully offline-capable model) and aggregated into a sentiment score in
[-1, 1] plus a per-source breakdown for the dashboard.

Sources (free, no key required):
  - Crypto news RSS feeds (CoinDesk, CoinTelegraph, Decrypt, Bitcoin Magazine)
  - Reddit public JSON (r/CryptoCurrency + per-coin subreddits)
  - Fear & Greed Index (alternative.me) -> market-wide mood
  - Medium trending tag RSS (crypto + coin tags), blended with 24h price movement

Pluggable paid providers (used automatically if keys are configured):
  - CryptoPanic (CRYPTOPANIC_API_KEY)
  - LunarCrush (LUNARCRUSH_API_KEY)

Each source clearly reports where its data came from (its ``source`` name and
the number of items analyzed), satisfying the "justify its sources" requirement.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import feedparser
import requests
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from backend.config import get_settings

_ANALYZER = SentimentIntensityAnalyzer()

# Map common bases to their dedicated subreddit (best-effort).
COIN_SUBREDDITS = {
    "BTC": "Bitcoin",
    "ETH": "ethereum",
    "SOL": "solana",
    "XRP": "Ripple",
    "ADA": "cardano",
    "DOGE": "dogecoin",
    "AVAX": "Avax",
    "DOT": "Polkadot",
    "MATIC": "0xPolygon",
    "LINK": "Chainlink",
    "LTC": "litecoin",
    "ATOM": "cosmosnetwork",
    "NEAR": "nearprotocol",
    "ARB": "Arbitrum",
    "APT": "Aptos",
    "BNB": "binance",
    "TRX": "Tronix",
    "INJ": "injective",
    "OP": "optimism",
    "BCH": "Bitcoincash",
}

NEWS_FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("CoinTelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("BitcoinMagazine", "https://bitcoinmagazine.com/feed"),
]

# --- Shared source caches ---------------------------------------------------
# Raw feeds/posts are fetched once and reused across all symbols in a cycle so
# that scanning many coins stays fast (per-symbol work is just filtering + VADER).
_SOURCE_TTL = 600.0  # 10 minutes
_src_lock = threading.Lock()
_feed_cache: Dict[str, tuple] = {}     # url -> (entries, expiry)
_reddit_cache: Dict[str, tuple] = {}   # subreddit -> (titles, expiry)
_fng_cache: list = []                  # [SourceResult, expiry]


def _get_feed_entries(url: str) -> List[tuple]:
    """Fetch + cache a single RSS feed's (title, summary) entries."""
    now = time.time()
    with _src_lock:
        ent = _feed_cache.get(url)
        if ent and ent[1] > now:
            return ent[0]
    items: List[tuple] = []
    try:
        feed = feedparser.parse(url)
        for e in feed.entries[:40]:
            items.append((getattr(e, "title", "") or "", getattr(e, "summary", "") or ""))
    except Exception:  # noqa: BLE001
        items = []
    with _src_lock:
        _feed_cache[url] = (items, now + _SOURCE_TTL)
    return items


def _get_reddit_titles(sub: str, user_agent: str) -> List[str]:
    """Fetch + cache a subreddit's hot post titles."""
    now = time.time()
    with _src_lock:
        ent = _reddit_cache.get(sub)
        if ent and ent[1] > now:
            return ent[0]
    titles: List[str] = []
    try:
        url = f"https://www.reddit.com/r/{sub}/hot.json?limit=25"
        resp = requests.get(url, headers={"User-Agent": user_agent}, timeout=6)
        if resp.status_code == 200:
            data = resp.json()
            for child in data.get("data", {}).get("children", []):
                titles.append(child.get("data", {}).get("title", ""))
    except Exception:  # noqa: BLE001
        titles = []
    with _src_lock:
        _reddit_cache[sub] = (titles, now + _SOURCE_TTL)
    return titles


@dataclass
class SourceResult:
    source: str
    score: float           # -1..1
    items_analyzed: int
    sample: List[str] = field(default_factory=list)
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "score": round(self.score, 4),
            "items_analyzed": self.items_analyzed,
            "sample": self.sample[:3],
            "note": self.note,
        }


@dataclass
class SentimentResult:
    symbol: str
    score: float                          # -1..1 aggregate
    sources: List[SourceResult] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "score": round(self.score, 4),
            "sources": [s.as_dict() for s in self.sources],
        }


def _score_texts(texts: List[str]) -> float:
    """Average VADER compound score over texts, in [-1, 1]."""
    if not texts:
        return 0.0
    scores = [_ANALYZER.polarity_scores(t)["compound"] for t in texts if t]
    if not scores:
        return 0.0
    return sum(scores) / len(scores)


def _base_of(symbol: str) -> str:
    return symbol.split("/")[0].upper()


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
def _news_provider(base: str, keywords: List[str]) -> Optional[SourceResult]:
    matched: List[str] = []
    for _name, url in NEWS_FEEDS:
        for title, summary in _get_feed_entries(url):
            low = f"{title}. {summary}".lower()
            if any(k in low for k in keywords):
                matched.append(title.strip())
    if not matched:
        return SourceResult("Crypto News (RSS)", 0.0, 0, note="No matching headlines found")
    score = _score_texts(matched)
    return SourceResult(
        source="Crypto News (RSS)",
        score=score,
        items_analyzed=len(matched),
        sample=matched,
        note=f"CoinDesk, CoinTelegraph, Decrypt, Bitcoin Magazine ({len(matched)} headlines matched)",
    )


def _reddit_provider(base: str, user_agent: str) -> Optional[SourceResult]:
    subs = ["CryptoCurrency"]
    if base in COIN_SUBREDDITS:
        subs.append(COIN_SUBREDDITS[base])
    titles: List[str] = []
    for sub in subs:
        for title in _get_reddit_titles(sub, user_agent):
            if base in ["BTC", "ETH"] or sub != "CryptoCurrency":
                titles.append(title)
            elif base.lower() in title.lower() or base in title:
                titles.append(title)
    if not titles:
        return SourceResult("Reddit", 0.0, 0, note="No relevant Reddit posts found")
    score = _score_texts(titles)
    return SourceResult(
        source="Reddit",
        score=score,
        items_analyzed=len(titles),
        sample=titles,
        note=f"r/{', r/'.join(subs)} hot posts",
    )


def _fear_greed_provider() -> Optional[SourceResult]:
    now = time.time()
    with _src_lock:
        if _fng_cache and _fng_cache[1] > now:
            return _fng_cache[0]
    result: Optional[SourceResult] = None
    try:
        resp = requests.get("https://api.alternative.me/fng/?limit=1", timeout=8)
        data = resp.json()
        value = int(data["data"][0]["value"])
        classification = data["data"][0]["value_classification"]
        # 0 (extreme fear) -> -1, 100 (extreme greed) -> +1
        result = SourceResult(
            source="Fear & Greed Index",
            score=(value - 50) / 50.0,
            items_analyzed=1,
            sample=[f"{value}/100 - {classification}"],
            note="alternative.me market-wide crypto Fear & Greed Index",
        )
    except Exception:  # noqa: BLE001
        result = None
    if result is not None:
        with _src_lock:
            _fng_cache[:] = [result, now + _SOURCE_TTL]
    return result


def _cryptopanic_provider(base: str, api_key: str) -> Optional[SourceResult]:
    if not api_key:
        return None
    try:
        url = (
            "https://cryptopanic.com/api/v1/posts/"
            f"?auth_token={api_key}&currencies={base}&public=true"
        )
        resp = requests.get(url, timeout=12)
        data = resp.json()
        titles = [p.get("title", "") for p in data.get("results", [])]
        if not titles:
            return SourceResult("CryptoPanic", 0.0, 0, note="No posts")
        return SourceResult(
            source="CryptoPanic",
            score=_score_texts(titles),
            items_analyzed=len(titles),
            sample=titles,
            note="CryptoPanic aggregated news (paid key)",
        )
    except Exception:  # noqa: BLE001
        return None


def _lunarcrush_provider(base: str, api_key: str) -> Optional[SourceResult]:
    if not api_key:
        return None
    try:
        url = f"https://lunarcrush.com/api4/public/coins/{base}/v1"
        resp = requests.get(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=12)
        data = resp.json().get("data", {})
        # galaxy_score 0-100 and sentiment 1-5 if present
        sentiment = data.get("sentiment")
        if sentiment is not None:
            score = (float(sentiment) - 3) / 2.0  # 1..5 -> -1..1
        else:
            galaxy = float(data.get("galaxy_score", 50))
            score = (galaxy - 50) / 50.0
        return SourceResult(
            source="LunarCrush",
            score=max(-1.0, min(1.0, score)),
            items_analyzed=1,
            sample=[f"galaxy_score={data.get('galaxy_score')}, sentiment={sentiment}"],
            note="LunarCrush social metrics (paid key)",
        )
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# Aggregation with TTL cache (sentiment changes slowly; avoid rate limits)
# ---------------------------------------------------------------------------
_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()
_CACHE_TTL = 600.0  # 10 minutes


# Relative weights for aggregating sources into one score.
SOURCE_WEIGHTS = {
    "Crypto News (RSS)": 1.3,
    "Reddit": 1.0,
    "Fear & Greed Index": 0.8,
    "Medium (trending)": 1.15,
    "CryptoPanic": 1.3,
    "LunarCrush": 1.2,
}


def warm_sentiment_cache(symbols: List[str]) -> None:
    """Pre-fetch sentiment for all symbols (background-friendly)."""
    for sym in symbols:
        try:
            analyze_symbol(sym)
        except Exception:  # noqa: BLE001
            pass


def analyze_symbol(symbol: str) -> SentimentResult:
    from backend.analysis.medium_sentiment import medium_trending_provider

    settings = get_settings()
    base = _base_of(symbol)

    with _cache_lock:
        entry = _cache.get(symbol)
        if entry and entry[1] > time.time():
            return entry[0]

    keywords = [base.lower()]
    # add common full names for major coins to improve news matching
    name_map = {
        "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "ripple",
        "ADA": "cardano", "DOGE": "dogecoin", "AVAX": "avalanche", "DOT": "polkadot",
        "LINK": "chainlink", "LTC": "litecoin", "ATOM": "cosmos", "NEAR": "near protocol",
        "MATIC": "polygon", "ARB": "arbitrum", "BNB": "binance coin", "TRX": "tron",
        "APT": "aptos", "OP": "optimism", "INJ": "injective", "BCH": "bitcoin cash",
    }
    if base in name_map:
        keywords.append(name_map[base])

    sources: List[SourceResult] = []
    for provider in (
        lambda: _news_provider(base, keywords),
        lambda: _reddit_provider(base, settings.user_agent),
        lambda: medium_trending_provider(symbol, base, keywords),
        lambda: _fear_greed_provider(),
        lambda: _cryptopanic_provider(base, settings.cryptopanic_api_key),
        lambda: _lunarcrush_provider(base, settings.lunarcrush_api_key),
    ):
        try:
            res = provider()
        except Exception:  # noqa: BLE001
            res = None
        if res is not None:
            sources.append(res)

    # Weighted aggregate over sources that actually analyzed something.
    num, den = 0.0, 0.0
    for s in sources:
        if s.items_analyzed <= 0:
            continue
        w = SOURCE_WEIGHTS.get(s.source, 1.0)
        num += s.score * w
        den += w
    score = (num / den) if den > 0 else 0.0
    score = max(-1.0, min(1.0, score))

    result = SentimentResult(symbol=symbol, score=score, sources=sources)
    with _cache_lock:
        _cache[symbol] = (result, time.time() + _CACHE_TTL)
    return result
