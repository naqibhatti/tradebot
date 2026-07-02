"""Grid trading strategy (best in range-bound / choppy markets).

A true grid maintains a ladder of resting limit orders. Within this bot's
single-position-per-symbol framework we approximate it: buy dips a configurable
distance below the rolling mid-price and let the partial-take-profit + trailing
logic scale out into rallies. Pair with ``use_maker_orders`` and a range regime.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class GridStrategy(Strategy):
    name = "grid"
    label = "Grid (range)"
    description = "Buys dips below the rolling mid; scales out into rallies. Shines in sideways chop."
    good_regimes = ("range",)
    directional = False

    MID = 20

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        df = ctx.df
        close = df["close"]
        mid = float(ind.sma(close, self.MID).iloc[-1])
        atr = float(ind.atr(df["high"], df["low"], close).iloc[-1])
        price = float(close.iloc[-1])
        if mid <= 0 or atr <= 0:
            return StrategySignal("flat", 0.0, "warming up")
        dist = (mid - price) / atr  # how many ATRs below mid
        if dist >= 0.5:
            return StrategySignal("long", min(1.0, dist / 3.0), f"{dist:.1f} ATR below mid — buy dip")
        if ctx.allow_short and dist <= -0.5:
            return StrategySignal("short", min(1.0, -dist / 3.0), f"{-dist:.1f} ATR above mid — sell rip")
        return StrategySignal("flat", 0.0, "near mid")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        close = df["close"]
        mid = ind.sma(close, self.MID)
        atr = ind.atr(df["high"], df["low"], close)
        dist = (mid - close) / atr.replace(0, np.nan)
        sig = (dist / 3.0).clip(-1.0, 1.0)
        sig = sig.where(dist.abs() >= 0.5, 0.0)
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(GridStrategy())
