"""Market-regime detection (Phase 1).

Classifies each bar into one of:
  * ``trend_up``   - strong directional up-move (trend-following favoured)
  * ``trend_down`` - strong directional down-move
  * ``range``      - low-directionality chop (mean-reversion / grid favoured)
  * ``volatile``   - high volatility without clear direction (reduce size / stand aside)

Signals used:
  * ADX          - trend strength (>25 = trending).
  * EMA slope    - trend direction.
  * ATR%         - normalized volatility (ATR / price).
  * Hurst        - persistence (>0.5 trending, <0.5 mean-reverting) via a cheap
                   rescaled-range estimate.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind


@dataclass
class Regime:
    label: str          # trend_up | trend_down | range | volatile
    adx: float
    atr_pct: float
    hurst: float
    trend_dir: int      # +1 up, -1 down, 0 flat

    @property
    def is_trending(self) -> bool:
        return self.label in ("trend_up", "trend_down")

    @property
    def is_range(self) -> bool:
        return self.label == "range"

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "adx": round(self.adx, 1),
            "atr_pct": round(self.atr_pct, 3),
            "hurst": round(self.hurst, 3),
            "trend_dir": self.trend_dir,
        }


def hurst_exponent(series: pd.Series, max_lag: int = 20) -> float:
    """Cheap Hurst estimate via the variance of lagged differences.

    ~0.5 = random walk, >0.5 = trending/persistent, <0.5 = mean-reverting.
    """
    try:
        x = series.dropna().to_numpy(dtype=float)
        if len(x) < max_lag * 2:
            return 0.5
        lags = range(2, max_lag)
        tau = []
        for lag in lags:
            diff = x[lag:] - x[:-lag]
            std = np.std(diff)
            tau.append(std if std > 0 else 1e-9)
        poly = np.polyfit(np.log(list(lags)), np.log(tau), 1)
        return float(poly[0])
    except Exception:  # noqa: BLE001
        return 0.5


def detect(df: pd.DataFrame, adx_trend: float = 22.0, high_vol_pct: float = 6.0) -> Regime:
    """Classify the most recent bar's regime."""
    close = df["close"]
    high = df["high"]
    low = df["low"]
    price = float(close.iloc[-1]) if len(close) else 0.0

    adx_series, plus_di, minus_di = ind.adx(high, low, close)
    adx_val = float(adx_series.iloc[-1]) if len(adx_series) else 0.0
    pdi = float(plus_di.iloc[-1]) if len(plus_di) else 0.0
    mdi = float(minus_di.iloc[-1]) if len(minus_di) else 0.0

    atr_series = ind.atr(high, low, close)
    atr_val = float(atr_series.iloc[-1]) if len(atr_series) else 0.0
    atr_pct = (atr_val / price * 100.0) if price > 0 else 0.0

    ema_fast = ind.ema(close, 20)
    trend_dir = 0
    if len(ema_fast) >= 5 and not pd.isna(ema_fast.iloc[-1]) and not pd.isna(ema_fast.iloc[-5]):
        slope = ema_fast.iloc[-1] - ema_fast.iloc[-5]
        trend_dir = 1 if slope > 0 else (-1 if slope < 0 else 0)

    h = hurst_exponent(close)

    # Classification.
    if atr_pct >= high_vol_pct and adx_val < adx_trend:
        label = "volatile"
    elif adx_val >= adx_trend and h >= 0.5:
        direction = 1 if pdi >= mdi else -1
        trend_dir = direction
        label = "trend_up" if direction > 0 else "trend_down"
    else:
        label = "range"

    return Regime(label=label, adx=adx_val, atr_pct=atr_pct, hurst=h, trend_dir=trend_dir)
