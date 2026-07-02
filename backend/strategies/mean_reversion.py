"""Mean-reversion strategy (best in ranging regimes).

Fades stretched moves: buys near the lower Bollinger band when RSI is oversold,
sells/shorts near the upper band when RSI is overbought.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class MeanReversionStrategy(Strategy):
    name = "mean_reversion"
    label = "Mean Reversion"
    description = "Bollinger band + RSI reversion. Buys oversold dips, sells overbought rips in ranges."
    good_regimes = ("range",)

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        df = ctx.df
        close = df["close"]
        upper, middle, lower = ind.bollinger_bands(close)
        rsi = float(ind.rsi(close).iloc[-1])
        price = float(close.iloc[-1])
        up, mid, lo = float(upper.iloc[-1]), float(middle.iloc[-1]), float(lower.iloc[-1])
        band = up - lo
        if band <= 0:
            return StrategySignal("flat", 0.0, "no band width")
        pos = (price - mid) / (band / 2.0)  # -1 lower band .. +1 upper band

        if price <= lo and rsi <= 40:
            strength = min(1.0, (40 - rsi) / 40 + abs(min(pos, -1)) * 0.2)
            return StrategySignal("long", max(0.3, strength), f"oversold RSI {rsi:.0f} at lower band")
        if price >= up and rsi >= 60:
            strength = min(1.0, (rsi - 60) / 40 + abs(max(pos, 1)) * 0.2)
            d = "short" if ctx.allow_short else "flat"
            return StrategySignal(d, max(0.3, strength), f"overbought RSI {rsi:.0f} at upper band")
        return StrategySignal("flat", 0.0, "price inside band")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        close = df["close"]
        upper, middle, lower = ind.bollinger_bands(close)
        rsi = ind.rsi(close)
        sig = pd.Series(0.0, index=df.index)
        long_cond = (close <= lower) & (rsi <= 40)
        short_cond = (close >= upper) & (rsi >= 60)
        sig[long_cond] = ((40 - rsi) / 40).clip(0.3, 1.0)[long_cond]
        sig[short_cond] = -((rsi - 60) / 40).clip(0.3, 1.0)[short_cond]
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(MeanReversionStrategy())
