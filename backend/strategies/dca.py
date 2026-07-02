"""Dollar-cost-averaging / accumulation strategy (long-only, low capital).

Accumulates on weakness: adds a modest long whenever price dips below its
moving average and RSI isn't overbought. Designed for spot accumulation with a
long horizon rather than fast turnover.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class DCAStrategy(Strategy):
    name = "dca"
    label = "DCA / Accumulation"
    description = "Long-only. Buys dips below the 50-SMA when not overbought. Steady accumulation."
    good_regimes = ("trend_up", "range")

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        df = ctx.df
        close = df["close"]
        sma = float(ind.sma(close, 50).iloc[-1])
        rsi = float(ind.rsi(close).iloc[-1])
        price = float(close.iloc[-1])
        if sma <= 0:
            return StrategySignal("flat", 0.0, "warming up")
        if price <= sma and rsi < 65:
            depth = min(1.0, (sma - price) / sma * 10.0)
            return StrategySignal("long", max(0.3, depth), f"accumulate: {(1 - price / sma) * 100:.1f}% below 50-SMA")
        return StrategySignal("flat", 0.0, "above average / overbought")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        close = df["close"]
        sma = ind.sma(close, 50)
        rsi = ind.rsi(close)
        depth = ((sma - close) / sma * 10.0).clip(0.3, 1.0)
        cond = (close <= sma) & (rsi < 65)
        sig = pd.Series(0.0, index=df.index)
        sig[cond] = depth[cond]
        return sig.fillna(0.0)


register(DCAStrategy())
