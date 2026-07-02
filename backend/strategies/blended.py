"""Blended TA + sentiment strategy (the original engine behaviour, default)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.analysis.technical import analyze as analyze_technical
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


def _ta_series(df: pd.DataFrame) -> pd.Series:
    """Vectorized proxy of the blended TA score in [-1, 1] for backtesting."""
    close = df["close"]
    ema_fast = ind.ema(close, 12)
    ema_slow = ind.ema(close, 26)
    trend = np.tanh((ema_fast - ema_slow) / ema_slow.replace(0, np.nan) * 25)

    _, _, hist = ind.macd(close)
    macd_sig = np.tanh(hist / (close * 0.01 + 1e-9))

    rsi = ind.rsi(close)
    rsi_sig = (rsi - 50.0) / 40.0

    score = (trend * 1.5 + macd_sig * 1.3 + rsi_sig * 1.2) / 4.0
    return score.clip(-1.0, 1.0).fillna(0.0)


class BlendedStrategy(Strategy):
    name = "blended"
    label = "Blended TA + Sentiment"
    description = "Weighted blend of 7 technical indicators and internet sentiment (the default)."
    good_regimes = ("trend_up", "trend_down", "range")
    backtest_note = "Backtest uses TA only; live also blends sentiment."

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        ta = analyze_technical(ctx.df, ctx.symbol)
        p = ctx.params
        tw = float(p.get("ta_weight", 0.7))
        sw = float(p.get("sentiment_weight", 0.3))
        total = (tw + sw) or 1.0
        blended = ta.score * (tw / total) + ctx.sentiment_score * (sw / total)

        if blended > 0:
            direction = "long"
        elif blended < 0:
            direction = "short" if ctx.allow_short else "flat"
        else:
            direction = "flat"

        return StrategySignal(
            direction=direction,
            strength=min(1.0, abs(blended)),
            reason=f"blended score {blended:+.3f}",
            meta={"ta_score": round(ta.score, 4), "sentiment_score": round(ctx.sentiment_score, 4),
                  "technical": ta.as_dict()},
        )

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        s = _ta_series(df)
        return s if allow_short else s.clip(lower=0.0)


register(BlendedStrategy())
