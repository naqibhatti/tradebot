"""Funding-rate (cash-and-carry) strategy — demo, delta-neutral in spirit.

True cash-and-carry holds long spot + short perp (or vice-versa) to harvest
perpetual funding with near-zero directional risk. This bot's single-leg demo
framework can't hold both legs, so we approximate the *directional* leg that
captures funding:

  * Funding strongly positive (longs pay shorts)  -> SHORT the perp to collect.
  * Funding strongly negative (shorts pay longs)   -> LONG the perp to collect.

Enable ``use_funding_filter`` and run in demo Futures. This is an approximation;
the real strategy needs a paired spot hedge (see roadmap).
"""
from __future__ import annotations

import pandas as pd

from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class FundingArbStrategy(Strategy):
    name = "funding_arb"
    label = "Funding Arbitrage (demo)"
    description = "Harvests perpetual funding: short when funding is high, long when deeply negative. Demo futures."
    good_regimes = ("range", "trend_up", "trend_down", "volatile")
    directional = False
    backtestable = False
    backtest_note = "Requires live funding rates; not replayable on OHLCV alone."

    THRESHOLD = 0.0001  # per-interval funding (0.01%) to act on

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        f = ctx.funding_rate
        if f is None:
            return StrategySignal("flat", 0.0, "no funding data")
        strength = min(1.0, abs(f) / 0.001)  # 0.1%/interval -> full strength
        if f >= self.THRESHOLD and ctx.allow_short:
            return StrategySignal("short", max(0.3, strength), f"funding +{f * 100:.3f}% — collect as short")
        if f <= -self.THRESHOLD:
            return StrategySignal("long", max(0.3, strength), f"funding {f * 100:.3f}% — collect as long")
        return StrategySignal("flat", 0.0, f"funding {f * 100:.3f}% below threshold")

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        # Historical funding isn't fetched for backtests; not backtestable here.
        return pd.Series(0.0, index=df.index)


register(FundingArbStrategy())
