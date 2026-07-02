"""Donchian breakout strategy (best entering new trends / volatility expansion)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class BreakoutStrategy(Strategy):
    name = "breakout"
    label = "Donchian Breakout"
    description = "Buys N-bar highs and sells N-bar lows, confirmed by a volume expansion."
    good_regimes = ("trend_up", "trend_down", "volatile")

    LOOKBACK = 20

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        df = ctx.df
        n = self.LOOKBACK
        if len(df) < n + 2:
            return StrategySignal("flat", 0.0, "not enough data")
        close = df["close"]
        prior_high = float(df["high"].iloc[-(n + 1):-1].max())
        prior_low = float(df["low"].iloc[-(n + 1):-1].min())
        price = float(close.iloc[-1])
        vol = df["volume"]
        vol_ratio = float(vol.iloc[-1] / (ind.sma(vol, 20).iloc[-1] or vol.iloc[-1]))
        strength = min(1.0, 0.4 + max(0.0, vol_ratio - 1.0) * 0.4)

        if price > prior_high:
            return StrategySignal("long", strength, f"broke {n}-bar high (vol {vol_ratio:.1f}x)")
        if price < prior_low:
            d = "short" if ctx.allow_short else "flat"
            return StrategySignal(d, strength, f"broke {n}-bar low (vol {vol_ratio:.1f}x)")
        return StrategySignal("flat", 0.0, "inside range")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        n = self.LOOKBACK
        prior_high = df["high"].shift(1).rolling(n).max()
        prior_low = df["low"].shift(1).rolling(n).min()
        vol_ratio = df["volume"] / ind.sma(df["volume"], 20)
        strength = (0.4 + (vol_ratio - 1.0).clip(lower=0.0) * 0.4).clip(0.0, 1.0)
        sig = pd.Series(0.0, index=df.index)
        sig[df["close"] > prior_high] = strength[df["close"] > prior_high]
        sig[df["close"] < prior_low] = -strength[df["close"] < prior_low]
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(BreakoutStrategy())
