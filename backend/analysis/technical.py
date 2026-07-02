"""Technical analysis: turn OHLCV data into a normalized signal in [-1, 1].

Each indicator contributes a sub-signal in [-1, 1] (-1 = strongly bearish,
+1 = strongly bullish). A weighted average produces the overall TA score plus
a per-indicator breakdown used by the dashboard's confidence visualization.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind


@dataclass
class IndicatorResult:
    name: str
    signal: float          # -1..1
    weight: float          # relative importance
    detail: str            # human readable explanation

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "signal": round(self.signal, 4),
            "weight": self.weight,
            "detail": self.detail,
        }


@dataclass
class TechnicalAnalysis:
    symbol: str
    score: float                       # -1..1 weighted blend
    price: float
    indicators: List[IndicatorResult] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "score": round(self.score, 4),
            "price": self.price,
            "indicators": [i.as_dict() for i in self.indicators],
        }


def _clip(x: float) -> float:
    return float(max(-1.0, min(1.0, x)))


def _safe_last(series: pd.Series, default: float = 0.0) -> float:
    if series is None or len(series) == 0:
        return default
    val = series.iloc[-1]
    if pd.isna(val):
        return default
    return float(val)


# Relative weights for each indicator (normalized later).
INDICATOR_WEIGHTS = {
    "Trend (EMA)": 1.5,
    "MACD": 1.3,
    "RSI": 1.2,
    "Stochastic": 0.8,
    "Bollinger": 1.0,
    "ADX/DI": 1.2,
    "Volume": 0.6,
}


def analyze(df: pd.DataFrame, symbol: str) -> TechnicalAnalysis:
    close = df["close"]
    high = df["high"]
    low = df["low"]
    volume = df["volume"]
    price = _safe_last(close)

    results: List[IndicatorResult] = []

    # --- Trend via EMA crossover (fast vs slow) ---
    ema_fast = ind.ema(close, 12)
    ema_slow = ind.ema(close, 26)
    ef, es = _safe_last(ema_fast, price), _safe_last(ema_slow, price)
    if es != 0:
        trend_sig = _clip((ef - es) / es * 25)  # scale % gap into signal
    else:
        trend_sig = 0.0
    results.append(
        IndicatorResult(
            "Trend (EMA)",
            trend_sig,
            INDICATOR_WEIGHTS["Trend (EMA)"],
            f"EMA12 {'above' if ef >= es else 'below'} EMA26",
        )
    )

    # --- MACD histogram ---
    macd_line, signal_line, hist = ind.macd(close)
    h = _safe_last(hist)
    macd_sig = _clip(np.tanh(h / (price * 0.01 + 1e-9)))
    results.append(
        IndicatorResult(
            "MACD",
            macd_sig,
            INDICATOR_WEIGHTS["MACD"],
            f"Histogram {'positive' if h >= 0 else 'negative'} ({h:.4f})",
        )
    )

    # --- RSI (mean reversion + momentum) ---
    rsi_val = _safe_last(ind.rsi(close), 50.0)
    # Map 50 -> 0, 30/70 are meaningful extremes. Below 30 bullish, above 70 bearish,
    # but trending interpretation: 50-70 mildly bullish.
    if rsi_val <= 30:
        rsi_sig = _clip((30 - rsi_val) / 30 + 0.3)        # oversold -> bullish
    elif rsi_val >= 70:
        rsi_sig = _clip(-((rsi_val - 70) / 30) - 0.3)     # overbought -> bearish
    else:
        rsi_sig = _clip((rsi_val - 50) / 40)               # mild momentum
    results.append(
        IndicatorResult(
            "RSI",
            rsi_sig,
            INDICATOR_WEIGHTS["RSI"],
            f"RSI(14) = {rsi_val:.1f}",
        )
    )

    # --- Stochastic ---
    k, d = ind.stochastic(high, low, close)
    kv, dv = _safe_last(k, 50.0), _safe_last(d, 50.0)
    if kv <= 20:
        stoch_sig = _clip((20 - kv) / 20 + 0.2)
    elif kv >= 80:
        stoch_sig = _clip(-((kv - 80) / 20) - 0.2)
    else:
        stoch_sig = _clip((kv - 50) / 50)
    results.append(
        IndicatorResult(
            "Stochastic",
            stoch_sig,
            INDICATOR_WEIGHTS["Stochastic"],
            f"%K={kv:.1f}, %D={dv:.1f}",
        )
    )

    # --- Bollinger Bands position ---
    upper, middle, lower = ind.bollinger_bands(close)
    up, mid, lo = _safe_last(upper, price), _safe_last(middle, price), _safe_last(lower, price)
    band = (up - lo)
    if band > 0:
        pos = (price - mid) / (band / 2)  # -1 at lower band, +1 at upper band
        # Near lower band -> bullish bounce expectation; near upper -> bearish.
        boll_sig = _clip(-pos * 0.8)
    else:
        boll_sig = 0.0
    results.append(
        IndicatorResult(
            "Bollinger",
            boll_sig,
            INDICATOR_WEIGHTS["Bollinger"],
            f"Price {'near upper' if price > mid else 'near lower'} band",
        )
    )

    # --- ADX / Directional movement (trend strength * direction) ---
    adx_val, plus_di, minus_di = ind.adx(high, low, close)
    a = _safe_last(adx_val, 0.0)
    pdi, mdi = _safe_last(plus_di, 0.0), _safe_last(minus_di, 0.0)
    direction = 1.0 if pdi >= mdi else -1.0
    strength = _clip(a / 50.0)  # ADX 50 -> very strong trend
    adx_sig = _clip(direction * strength)
    results.append(
        IndicatorResult(
            "ADX/DI",
            adx_sig,
            INDICATOR_WEIGHTS["ADX/DI"],
            f"ADX={a:.1f}, +DI{'>' if pdi >= mdi else '<'}-DI",
        )
    )

    # --- Volume confirmation (current vs average) ---
    vol_avg = _safe_last(ind.sma(volume, 20), _safe_last(volume, 0.0))
    cur_vol = _safe_last(volume, 0.0)
    price_change = 0.0
    if len(close) >= 2 and _safe_last(close.shift(1), price) != 0:
        price_change = (price - _safe_last(close.shift(1), price)) / _safe_last(close.shift(1), price)
    vol_ratio = (cur_vol / vol_avg) if vol_avg > 0 else 1.0
    vol_sig = _clip(np.sign(price_change) * min(vol_ratio - 1.0, 1.0))
    results.append(
        IndicatorResult(
            "Volume",
            vol_sig,
            INDICATOR_WEIGHTS["Volume"],
            f"Volume {vol_ratio:.2f}x 20-period average",
        )
    )

    # --- Weighted blend ---
    total_weight = sum(r.weight for r in results) or 1.0
    score = sum(r.signal * r.weight for r in results) / total_weight

    return TechnicalAnalysis(symbol=symbol, score=_clip(score), price=price, indicators=results)
