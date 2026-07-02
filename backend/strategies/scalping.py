"""Scalping strategy (fast micro-momentum).

Targets small, quick moves using fast EMAs and short-term RSI with a volume
filter. NOTE: real scalping needs a websocket order-book feed, maker orders and
a sub-second loop; on a REST/1h loop this is a demonstrator. Run it on a short
timeframe (1m/5m via TRADEBOT_TIMEFRAME), with tight ATR stops, maker orders on,
and a high max-trades-per-day.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class ScalpingStrategy(Strategy):
    name = "scalping"
    label = "Scalping (fast momentum)"
    description = "EMA(5/13) micro-momentum + RSI + volume. Use Scalping preset: 5m candles, 15s loop, tight ATR."
    good_regimes = ("trend_up", "trend_down", "volatile")
    backtest_note = "Backtest on 5m data; live uses fast engine loop when strategy=scalping."

    def _c(self, df: pd.DataFrame):
        close = df["close"]
        ema_f = ind.ema(close, 5)
        ema_s = ind.ema(close, 13)
        rsi = ind.rsi(close, 7)
        vol_ratio = df["volume"] / ind.sma(df["volume"], 20)
        return ema_f, ema_s, rsi, vol_ratio

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        ema_f, ema_s, rsi, vol_ratio = self._c(ctx.df)
        ef, es = float(ema_f.iloc[-1]), float(ema_s.iloc[-1])
        r = float(rsi.iloc[-1])
        vr = float(vol_ratio.iloc[-1]) if not pd.isna(vol_ratio.iloc[-1]) else 1.0
        gap = (ef - es) / es if es else 0.0
        strength = min(1.0, abs(gap) * 200.0 + max(0.0, vr - 1.0) * 0.3)
        if ef > es and r > 50 and vr > 1.0:
            return StrategySignal("long", max(0.3, strength), f"micro-up gap {gap * 100:.2f}%")
        if ef < es and r < 50 and vr > 1.0:
            d = "short" if ctx.allow_short else "flat"
            return StrategySignal(d, max(0.3, strength), f"micro-down gap {gap * 100:.2f}%")
        return StrategySignal("flat", 0.0, "no micro-momentum")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        ema_f, ema_s, rsi, vol_ratio = self._c(df)
        gap = (ema_f - ema_s) / ema_s.replace(0, np.nan)
        strength = (gap.abs() * 200.0 + (vol_ratio - 1.0).clip(lower=0.0) * 0.3).clip(0.3, 1.0)
        up = (ema_f > ema_s) & (rsi > 50) & (vol_ratio > 1.0)
        down = (ema_f < ema_s) & (rsi < 50) & (vol_ratio > 1.0)
        sig = pd.Series(0.0, index=df.index)
        sig[up] = strength[up]
        sig[down] = -strength[down]
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(ScalpingStrategy())
