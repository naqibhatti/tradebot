"""Trend-following / momentum strategy (best in trending regimes)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class TrendStrategy(Strategy):
    name = "trend"
    label = "Trend Following"
    description = "EMA(20/50) alignment confirmed by ADX>threshold. Rides established trends."
    good_regimes = ("trend_up", "trend_down")

    def _components(self, df: pd.DataFrame):
        close = df["close"]
        ema_fast = ind.ema(close, 20)
        ema_slow = ind.ema(close, 50)
        adx, plus_di, minus_di = ind.adx(df["high"], df["low"], close)
        return ema_fast, ema_slow, adx, plus_di, minus_di

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        ema_fast, ema_slow, adx, plus_di, minus_di = self._components(ctx.df)
        ef, es = float(ema_fast.iloc[-1]), float(ema_slow.iloc[-1])
        a = float(adx.iloc[-1])
        pdi, mdi = float(plus_di.iloc[-1]), float(minus_di.iloc[-1])
        strength = min(1.0, max(0.0, (a - 20.0) / 30.0))

        if a < 20:
            return StrategySignal("flat", 0.0, f"ADX {a:.0f} too weak for trend")
        if ef > es and pdi >= mdi:
            return StrategySignal("long", strength, f"uptrend ADX {a:.0f}")
        if ef < es and mdi > pdi:
            return StrategySignal("short" if ctx.allow_short else "flat", strength, f"downtrend ADX {a:.0f}")
        return StrategySignal("flat", 0.0, "no trend alignment")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        ema_fast, ema_slow, adx, plus_di, minus_di = self._components(df)
        strength = ((adx - 20.0) / 30.0).clip(0.0, 1.0)
        up = (ema_fast > ema_slow) & (plus_di >= minus_di) & (adx >= 20)
        down = (ema_fast < ema_slow) & (minus_di > plus_di) & (adx >= 20)
        sig = pd.Series(0.0, index=df.index)
        sig[up] = strength[up]
        sig[down] = -strength[down]
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(TrendStrategy())
