"""Deep multi-factor coin research for long-term accumulation.

Scores each asset 0–100 from structural trend, momentum, drawdown/valuation
zone, volatility quality, and full technical stack. Used by the long-term hold
strategy to pick which coin to buy and when to exit a thesis.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.analysis import regime as regime_mod
from backend.analysis.technical import analyze as ta_analyze


@dataclass
class FactorScore:
    name: str
    score: float
    weight: float
    detail: str

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "score": round(self.score, 1),
            "weight": self.weight,
            "detail": self.detail,
        }


@dataclass
class CoinResearchReport:
    symbol: str
    composite_score: float
    recommendation: str
    price: float
    regime: str
    factors: List[FactorScore] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "composite_score": round(self.composite_score, 1),
            "recommendation": self.recommendation,
            "price": self.price,
            "regime": self.regime,
            "factors": [f.as_dict() for f in self.factors],
        }


FACTOR_WEIGHTS = {
    "structural_trend": 0.25,
    "momentum": 0.20,
    "accumulation_zone": 0.20,
    "risk_quality": 0.15,
    "technical_stack": 0.20,
}

DEFAULT_ENTRY_SCORE = 62.0
DEFAULT_HOLD_SCORE = 38.0


def _clip_score(x: float) -> float:
    return float(max(0.0, min(100.0, x)))


def _safe_last(series: pd.Series, default: float = 0.0) -> float:
    if series is None or len(series) == 0:
        return default
    val = series.iloc[-1]
    if pd.isna(val):
        return default
    return float(val)


def _structural_trend_score(close: pd.Series) -> tuple[float, str]:
    price = _safe_last(close)
    sma50 = _safe_last(ind.sma(close, 50), price)
    sma200 = _safe_last(ind.sma(close, 200), price)
    if sma200 <= 0:
        return 50.0, "warming up (need 200 bars)"
    above200 = price / sma200
    golden = sma50 > sma200
    score = 40.0
    if above200 >= 1.0:
        score += min(35.0, (above200 - 1.0) * 120.0)
    else:
        score -= min(35.0, (1.0 - above200) * 120.0)
    if golden:
        score += 15.0
    else:
        score -= 10.0
    detail = (
        f"price {'above' if price >= sma200 else 'below'} 200-SMA; "
        f"50-SMA {'above' if golden else 'below'} 200-SMA"
    )
    return _clip_score(score), detail


def _roc_pct(close: pd.Series, days: int) -> float:
    if len(close) <= days:
        return 0.0
    base = float(close.iloc[-days - 1])
    if base <= 0:
        return 0.0
    return (float(close.iloc[-1]) / base - 1.0) * 100.0


def _momentum_score(close: pd.Series) -> tuple[float, str]:
    price = _safe_last(close)
    roc90 = _roc_pct(close, 90)
    roc30 = _roc_pct(close, 30)
    roc7 = _roc_pct(close, 7)
    _, _, hist = ind.macd(close)
    macd_hist = _safe_last(hist)
    roc_part = _clip_score(50.0 + roc90 * 1.5)
    macd_part = _clip_score(50.0 + np.tanh(macd_hist / (price * 0.005 + 1e-9)) * 35.0)
    score = roc_part * 0.55 + macd_part * 0.45
    # Parabolic short-term moves are chase risk, not calm long-term accumulation.
    if roc30 > 60.0:
        score -= min(35.0, (roc30 - 60.0) * 0.35)
    if roc7 > 20.0:
        score -= min(20.0, (roc7 - 20.0) * 0.7)
    detail = (
        f"90d ROC {roc90:+.1f}%; 30d {roc30:+.1f}%; 7d {roc7:+.1f}%; "
        f"MACD hist {'positive' if macd_hist >= 0 else 'negative'}"
    )
    return _clip_score(score), detail


def _chase_extension_penalty(close: pd.Series) -> float:
    """Subtract from composite when price is extended after a parabolic move."""
    roc7 = _roc_pct(close, 7)
    roc30 = _roc_pct(close, 30)
    penalty = 0.0
    if roc30 > 80.0:
        penalty += min(18.0, (roc30 - 80.0) * 0.2)
    if roc7 > 25.0:
        penalty += min(15.0, (roc7 - 25.0) * 0.55)
    return min(30.0, penalty)


def _accumulation_zone_score(high: pd.Series, close: pd.Series) -> tuple[float, str]:
    price = _safe_last(close)
    lookback = min(365, len(high))
    if lookback < 30:
        return 50.0, "insufficient history"
    window_high = float(high.iloc[-lookback:].max())
    if window_high <= 0:
        return 50.0, "no range high"
    drawdown_pct = (1.0 - price / window_high) * 100.0
    roc30 = _roc_pct(close, 30)
    # Sweet spot: accumulate after 12–45% drawdown from local high.
    if 12.0 <= drawdown_pct <= 45.0:
        score = 85.0 - abs(drawdown_pct - 28.0) * 1.2
        # A recent blow-off rally recovering into the band is not a calm accumulation zone.
        if roc30 > 50.0:
            score = min(score, 42.0)
    elif drawdown_pct < 12.0:
        score = 35.0 + drawdown_pct * 2.5
    elif drawdown_pct <= 60.0:
        score = 55.0 - (drawdown_pct - 45.0) * 1.5
    else:
        score = 20.0
    detail = f"{drawdown_pct:.1f}% below {lookback}d high"
    return _clip_score(score), detail


def _risk_quality_score(
    high: pd.Series, low: pd.Series, close: pd.Series, *, asset_class: str = "crypto"
) -> tuple[float, str]:
    price = _safe_last(close)
    atr = _safe_last(ind.atr(high, low, close), 0.0)
    atr_pct = (atr / price * 100.0) if price > 0 else 0.0
    if asset_class == "equity":
        lo, hi, mid = 1.5, 4.5, 3.0
    else:
        lo, hi, mid = 2.0, 6.0, 4.0
    if lo <= atr_pct <= hi:
        score = 80.0 - abs(atr_pct - mid) * 5.0
    elif atr_pct < lo:
        score = 55.0 + atr_pct * 10.0
    elif atr_pct <= 10.0:
        score = 65.0 - (atr_pct - hi) * 6.0
    else:
        score = 25.0
    detail = f"ATR {atr_pct:.1f}% of price"
    return _clip_score(score), detail


def _technical_stack_score(df: pd.DataFrame, symbol: str) -> tuple[float, str]:
    ta = ta_analyze(df, symbol)
    score = _clip_score(50.0 + ta.score * 50.0)
    detail = f"TA blend {ta.score:+.2f}"
    return score, detail


def _recommendation(score: float) -> str:
    if score >= 75:
        return "strong_accumulate"
    if score >= DEFAULT_ENTRY_SCORE:
        return "accumulate"
    if score >= DEFAULT_HOLD_SCORE:
        return "hold"
    return "avoid"


def analyze_coin(
    df: pd.DataFrame,
    symbol: str,
    *,
    sentiment_score: float = 0.0,
    asset_class: str = "crypto",
) -> CoinResearchReport:
    """Score one symbol from daily (or longer) OHLCV."""
    close = df["close"]
    high = df["high"]
    low = df["low"]
    price = _safe_last(close)

    builders = [
        ("Structural trend", "structural_trend", lambda: _structural_trend_score(close)),
        ("Momentum", "momentum", lambda: _momentum_score(close)),
        ("Accumulation zone", "accumulation_zone", lambda: _accumulation_zone_score(high, close)),
        ("Risk quality", "risk_quality", lambda: _risk_quality_score(high, low, close, asset_class=asset_class)),
        ("Technical stack", "technical_stack", lambda: _technical_stack_score(df, symbol)),
    ]
    factors: List[FactorScore] = []
    composite = 0.0
    for label, key, fn in builders:
        raw, detail = fn()
        w = FACTOR_WEIGHTS[key]
        factors.append(FactorScore(label, raw, w, detail))
        composite += raw * w

    if sentiment_score:
        sent = _clip_score(50.0 + sentiment_score * 50.0)
        composite = composite * 0.92 + sent * 0.08
        factors.append(FactorScore("Sentiment", sent, 0.08, f"sentiment {sentiment_score:+.2f}"))

    regime = regime_mod.detect(df).label
    if regime == "trend_up":
        composite = min(100.0, composite + 3.0)
    elif regime == "trend_down":
        composite = max(0.0, composite - 8.0)

    chase_pen = _chase_extension_penalty(close)
    if chase_pen > 0:
        composite = max(0.0, composite - chase_pen)

    composite = _clip_score(composite)
    return CoinResearchReport(
        symbol=symbol,
        composite_score=composite,
        recommendation=_recommendation(composite),
        price=price,
        regime=regime,
        factors=factors,
    )


def score_series(df: pd.DataFrame, symbol: str = "?") -> pd.Series:
    """Vectorized per-bar composite scores for backtesting (causal)."""
    close = df["close"]
    high = df["high"]
    low = df["low"]
    price = close.replace(0, np.nan)

    sma50 = ind.sma(close, 50)
    sma200 = ind.sma(close, 200)
    above200 = price / sma200.replace(0, np.nan)
    golden = (sma50 > sma200).astype(float)
    structural = 40.0 + (above200 - 1.0).clip(-0.3, 0.3) * 120.0 + golden * 15.0 - (1.0 - golden) * 10.0
    structural = structural.clip(0, 100)

    roc90 = (price / price.shift(90).replace(0, np.nan) - 1.0) * 100.0
    roc30 = (price / price.shift(30).replace(0, np.nan) - 1.0) * 100.0
    roc7 = (price / price.shift(7).replace(0, np.nan) - 1.0) * 100.0
    _, _, hist = ind.macd(close)
    roc_part = (50.0 + roc90 * 1.5).clip(0, 100)
    macd_part = (50.0 + np.tanh(hist / (price * 0.005 + 1e-9)) * 35.0).clip(0, 100)
    momentum = (roc_part * 0.55 + macd_part * 0.45).clip(0, 100)
    momentum = momentum - (roc30 - 60.0).clip(0, None) * 0.35
    momentum = momentum - (roc7 - 20.0).clip(0, None) * 0.7
    momentum = momentum.clip(0, 100)

    lookback = min(365, len(high))
    window_high = high.rolling(lookback, min_periods=30).max().replace(0, np.nan)
    drawdown_pct = (1.0 - price / window_high) * 100.0
    accum = pd.Series(50.0, index=df.index)
    sweet = (drawdown_pct >= 12.0) & (drawdown_pct <= 45.0)
    accum[sweet] = 85.0 - (drawdown_pct[sweet] - 28.0).abs() * 1.2
    blowoff = sweet & (roc30 > 50.0)
    accum[blowoff] = np.minimum(accum[blowoff], 42.0)
    accum[drawdown_pct < 12.0] = 35.0 + drawdown_pct[drawdown_pct < 12.0] * 2.5
    mid = (drawdown_pct > 45.0) & (drawdown_pct <= 60.0)
    accum[mid] = 55.0 - (drawdown_pct[mid] - 45.0) * 1.5
    accum[drawdown_pct > 60.0] = 20.0
    accum = accum.clip(0, 100)

    atr = ind.atr(high, low, close)
    atr_pct = (atr / price * 100.0).fillna(0.0)
    risk = pd.Series(50.0, index=df.index)
    mid_risk = (atr_pct >= 2.0) & (atr_pct <= 6.0)
    risk[mid_risk] = 80.0 - (atr_pct[mid_risk] - 4.0).abs() * 5.0
    risk[atr_pct < 2.0] = 55.0 + atr_pct[atr_pct < 2.0] * 10.0
    high_risk = (atr_pct > 6.0) & (atr_pct <= 10.0)
    risk[high_risk] = 65.0 - (atr_pct[high_risk] - 6.0) * 6.0
    risk[atr_pct > 10.0] = 25.0
    risk = risk.clip(0, 100)

    ema_fast = ind.ema(close, 12)
    ema_slow = ind.ema(close, 26)
    ef_es = (ema_fast - ema_slow) / ema_slow.replace(0, np.nan)
    ta_proxy = (50.0 + ef_es.clip(-0.08, 0.08) * 400.0).clip(0, 100)
    rsi = ind.rsi(close)
    rsi_adj = pd.Series(0.0, index=df.index)
    rsi_adj[rsi <= 30] = 0.3
    rsi_adj[rsi >= 70] = -0.3
    rsi_adj[(rsi > 30) & (rsi < 70)] = (rsi[(rsi > 30) & (rsi < 70)] - 50) / 40.0
    technical = (ta_proxy + rsi_adj * 20.0).clip(0, 100)

    composite = (
        structural * FACTOR_WEIGHTS["structural_trend"]
        + momentum * FACTOR_WEIGHTS["momentum"]
        + accum * FACTOR_WEIGHTS["accumulation_zone"]
        + risk * FACTOR_WEIGHTS["risk_quality"]
        + technical * FACTOR_WEIGHTS["technical_stack"]
    )
    chase7 = (roc7 - 25.0).clip(0, None) * 0.55
    chase30 = (roc30 - 80.0).clip(0, None) * 0.2
    composite = composite - (chase7.clip(upper=15.0) + chase30.clip(upper=18.0)).clip(upper=30.0)
    composite = composite.where(sma200.notna(), 0.0).clip(0, 100).fillna(0.0)
    return composite


def signal_from_score(
    score: float,
    *,
    entry_score: float = DEFAULT_ENTRY_SCORE,
    hold_score: float = DEFAULT_HOLD_SCORE,
) -> float:
    """Map research score to backtest signal strength in [0, 1]."""
    if score >= entry_score:
        return min(1.0, score / 100.0)
    if score >= hold_score:
        return min(0.85, score / 100.0)
    return 0.0


def rank_coins(
    market_data,
    symbols: Sequence[str],
    *,
    limit_bars: int = 400,
    timeframe: str = "1d",
    asset_class: str = "crypto",
) -> List[CoinResearchReport]:
    """Fetch and rank symbols by composite research score (best first)."""
    reports: List[CoinResearchReport] = []
    for sym in symbols:
        try:
            df = market_data.fetch_ohlcv(sym, timeframe, limit=limit_bars)
            if len(df) < 210:
                continue
            reports.append(analyze_coin(df, sym, asset_class=asset_class))
        except Exception:  # noqa: BLE001
            continue
    reports.sort(key=lambda r: r.composite_score, reverse=True)
    return reports
