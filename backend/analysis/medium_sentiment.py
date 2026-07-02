"""Medium trending-article sentiment with price-movement context.

Fetches recent posts from Medium's public tag RSS feeds (crypto, bitcoin,
ethereum, etc.), scores headlines with VADER, and blends that narrative signal
with the symbol's recent 24h price change so the dashboard can show whether
trending stories *align with* or *diverge from* what price is doing.
"""
from __future__ import annotations

import re
import threading
import time
from html import unescape
from typing import Dict, List, Optional, Tuple

import feedparser

from backend.analysis.sentiment import SourceResult, _score_texts
from backend.data.market_data import get_market_data

_SOURCE_TTL = 600.0  # 10 minutes
_lock = threading.Lock()
_feed_cache: Dict[str, tuple] = {}  # url -> ([(title, summary, published)], expiry)

# Medium tag RSS — recent posts on each topic (proxy for "trending" in that tag).
MEDIUM_GLOBAL_TAGS = ("cryptocurrency", "blockchain", "defi", "web3")
MEDIUM_COIN_TAGS: Dict[str, Tuple[str, ...]] = {
    "BTC": ("bitcoin", "cryptocurrency"),
    "ETH": ("ethereum", "cryptocurrency"),
    "SOL": ("solana", "cryptocurrency"),
    "XRP": ("ripple", "cryptocurrency"),
    "ADA": ("cardano", "cryptocurrency"),
    "DOGE": ("dogecoin", "cryptocurrency"),
    "AVAX": ("avalanche", "cryptocurrency"),
    "DOT": ("polkadot", "cryptocurrency"),
    "LINK": ("chainlink", "cryptocurrency"),
    "LTC": ("litecoin", "cryptocurrency"),
    "ATOM": ("cosmos", "cryptocurrency"),
    "NEAR": ("near-protocol", "cryptocurrency"),
}

_TAG_URL = "https://medium.com/feed/tag/{tag}"


def _strip_html(text: str) -> str:
    if not text:
        return ""
    text = unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()


def _fetch_medium_tag(tag: str) -> List[Tuple[str, str, float]]:
    """Return (title, plain_summary, published_ts) for a Medium tag feed."""
    url = _TAG_URL.format(tag=tag)
    now = time.time()
    with _lock:
        ent = _feed_cache.get(url)
        if ent and ent[1] > now:
            return ent[0]
    rows: List[Tuple[str, str, float]] = []
    try:
        feed = feedparser.parse(url)
        for e in feed.entries[:25]:
            title = (getattr(e, "title", "") or "").strip()
            summary = _strip_html(getattr(e, "summary", "") or "")
            published = getattr(e, "published_parsed", None)
            ts = time.mktime(published) if published else 0.0
            if title:
                rows.append((title, summary, ts))
        rows.sort(key=lambda r: r[2], reverse=True)
    except Exception:  # noqa: BLE001
        rows = []
    with _lock:
        _feed_cache[url] = (rows, now + _SOURCE_TTL)
    return rows


def _collect_medium_articles(base: str, keywords: List[str]) -> List[str]:
    """Gather relevant Medium headlines (+ short summary snippet) for a coin."""
    tags = list(MEDIUM_GLOBAL_TAGS)
    tags.extend(MEDIUM_COIN_TAGS.get(base, ("cryptocurrency",)))
    seen: set = set()
    texts: List[str] = []
    for tag in dict.fromkeys(tags):  # preserve order, dedupe
        for title, summary, _ts in _fetch_medium_tag(tag):
            blob = f"{title}. {summary}".lower()
            if not any(k in blob for k in keywords):
                continue
            key = title.lower()
            if key in seen:
                continue
            seen.add(key)
            snippet = summary[:200] if summary else title
            texts.append(f"{title} — {snippet}" if summary else title)
            if len(texts) >= 15:
                return texts
    return texts


def recent_price_change_pct(symbol: str, hours: int = 24) -> float:
    """24h price change in percent (uses 1h candles)."""
    try:
        df = get_market_data().fetch_ohlcv(symbol, "1h", limit=max(30, hours + 2))
        if len(df) < hours:
            return 0.0
        start = float(df["close"].iloc[-hours])
        end = float(df["close"].iloc[-1])
        if start <= 0:
            return 0.0
        return (end / start - 1.0) * 100.0
    except Exception:  # noqa: BLE001
        return 0.0


def _blend_with_price(article_score: float, price_chg_pct: float) -> float:
    """Combine narrative sentiment with recent price momentum.

    * Reinforcement: bullish articles + rising price (or bearish + falling)
      strengthens the signal.
    * Divergence: narrative opposes price action -> dampen (possible reversal
      or noise).
    """
    price_signal = max(-1.0, min(1.0, price_chg_pct / 5.0))  # ±5% -> ±1
    if abs(article_score) < 0.05:
        return price_signal * 0.4
    if abs(price_signal) < 0.05:
        return article_score

    same_dir = (article_score > 0 and price_signal > 0) or (article_score < 0 and price_signal < 0)
    if same_dir:
        combined = 0.55 * article_score + 0.45 * price_signal
        return max(-1.0, min(1.0, combined * 1.15))
    # Divergence: lean narrative but pull toward neutral.
    return max(-1.0, min(1.0, 0.7 * article_score + 0.3 * price_signal))


def medium_trending_provider(
    symbol: str, base: str, keywords: List[str]
) -> Optional[SourceResult]:
    """Score Medium tag-feed articles and relate them to 24h price movement."""
    articles = _collect_medium_articles(base, keywords)
    price_chg = recent_price_change_pct(symbol)

    if not articles:
        return SourceResult(
            source="Medium (trending)",
            score=0.0,
            items_analyzed=0,
            note=f"No matching Medium tag posts; 24h price {price_chg:+.2f}%",
        )

    article_score = _score_texts(articles)
    blended = _blend_with_price(article_score, price_chg)
    direction = "aligned" if (article_score * price_chg >= 0 or abs(price_chg) < 0.1) else "divergent"
    note = (
        f"Medium tag feeds (crypto + {base}); {len(articles)} posts; "
        f"24h price {price_chg:+.2f}%; narrative {article_score:+.2f} — {direction} with price"
    )
    return SourceResult(
        source="Medium (trending)",
        score=blended,
        items_analyzed=len(articles),
        sample=articles,
        note=note,
    )
