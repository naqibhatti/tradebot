"""Long-term hold — pick the best coin and accumulate with deep research.

Uses ``coin_research`` multi-factor scoring to enter on high-conviction setups,
stay invested while the thesis holds, and exit only when fundamentals deteriorate.
Designed for spot accumulation (not rapid trading).
"""
from __future__ import annotations

import pandas as pd

from backend.analysis.coin_research import (
    DEFAULT_ENTRY_SCORE,
    DEFAULT_HOLD_SCORE,
    analyze_coin,
    score_series,
    signal_from_score,
)
from backend.strategies.base import Strategy, StrategyContext, StrategySignal, register


class LongTermHoldStrategy(Strategy):
    name = "long_term_hold"
    label = "Long-Term Hold"
    description = (
        "Researches every symbol (trend, momentum, drawdown zone, volatility, TA) "
        "and buys the strongest candidate to hold. Exits only when the thesis breaks."
    )
    good_regimes = ("trend_up", "range")
    backtest_note = "Uses daily bars; enable spot mode. Minimal turnover by design."

    def _thresholds(self, ctx: StrategyContext) -> tuple[float, float]:
        entry = float(ctx.params.get("hold_entry_score", DEFAULT_ENTRY_SCORE))
        hold = float(ctx.params.get("hold_exit_score", DEFAULT_HOLD_SCORE))
        return entry, hold

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        entry, hold = self._thresholds(ctx)
        report = analyze_coin(
            ctx.df,
            ctx.symbol,
            sentiment_score=ctx.sentiment_score,
        )
        strength = signal_from_score(report.composite_score, entry_score=entry, hold_score=hold)
        if strength <= 0:
            return StrategySignal(
                "flat",
                0.0,
                f"thesis weak ({report.composite_score:.0f}/100)",
                meta=report.as_dict(),
            )
        top = sorted(report.factors, key=lambda f: f.score * f.weight, reverse=True)
        lead = top[0].name if top else "research"
        return StrategySignal(
            "long",
            strength,
            f"hold {ctx.symbol}: {report.composite_score:.0f}/100 ({report.recommendation}) — {lead}",
            meta=report.as_dict(),
        )

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        scores = score_series(df)
        entry = DEFAULT_ENTRY_SCORE
        hold = DEFAULT_HOLD_SCORE
        sig = scores.apply(lambda s: signal_from_score(float(s), entry_score=entry, hold_score=hold))
        if not allow_short:
            sig = sig.clip(lower=0.0)
        return sig.fillna(0.0)


register(LongTermHoldStrategy())
