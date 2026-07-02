"""Market-making strategy (simplified, demo).

A real market maker quotes both sides of the book continuously and earns the
spread + maker rebates, requiring sub-ms infra and significant capital. Within
this bot we approximate the inventory-building side: post-only (maker) buys just
below a short mid-price and scale out above it. Best in tight ranges with
``use_maker_orders`` enabled. This is a demonstrator, not production HFT.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class MarketMakingStrategy(Strategy):
    name = "market_making"
    label = "Market Making (demo)"
    description = "Post-only mean-reversion around a short mid-price to capture spread. Tight ranges only."
    good_regimes = ("range",)
    directional = False
    backtestable = False
    backtest_note = "Needs order-book + post-only infra; backtest is approximate only."

    MID = 10

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        df = ctx.df
        close = df["close"]
        mid = float(ind.ema(close, self.MID).iloc[-1])
        atr = float(ind.atr(df["high"], df["low"], close).iloc[-1])
        price = float(close.iloc[-1])
        if mid <= 0 or atr <= 0:
            return StrategySignal("flat", 0.0, "warming up")
        edge = (mid - price) / atr
        if edge >= 0.25:
            return StrategySignal("long", min(1.0, edge), f"below mid by {edge:.2f} ATR — post bid")
        if ctx.allow_short and edge <= -0.25:
            return StrategySignal("short", min(1.0, -edge), f"above mid by {-edge:.2f} ATR — post ask")
        return StrategySignal("flat", 0.0, "at mid")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        close = df["close"]
        mid = ind.ema(close, self.MID)
        atr = ind.atr(df["high"], df["low"], close)
        edge = (mid - close) / atr.replace(0, np.nan)
        sig = edge.clip(-1.0, 1.0).where(edge.abs() >= 0.25, 0.0)
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(MarketMakingStrategy())
