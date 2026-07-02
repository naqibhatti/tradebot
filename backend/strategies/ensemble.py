"""Ensemble strategy — weighted consensus across every registered strategy.

Each member contributes a signed score in [-1, 1] (strength × direction). Scores
are combined with base weights that reflect each strategy's role, then boosted or
dampened depending on whether the current market regime suits that strategy.

Live trading uses regime-aware weights; backtests use the static base weights
(regime detection per bar would be too slow for vectorized replay).
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import pandas as pd

from backend.analysis import regime as regime_mod
from backend.strategies.base import (
    Strategy,
    StrategyContext,
    StrategySignal,
    all_strategies,
    register,
)

# Base allocation — sums to 1.0. Tuned for crypto: trend + TA core, range tools,
# lighter weight on niche / demo-only styles.
BASE_WEIGHTS: Dict[str, float] = {
    "blended": 0.18,
    "trend": 0.14,
    "mean_reversion": 0.12,
    "breakout": 0.10,
    "grid": 0.08,
    "dca": 0.08,
    "scalping": 0.07,
    "long_term_hold": 0.10,
    "market_making": 0.06,
    "funding_arb": 0.07,
}

REGIME_MATCH_MULT = 1.65
REGIME_MISMATCH_MULT = 0.30
FUNDING_MIN = 0.0001


def _signed_score(sig: StrategySignal) -> float:
    if sig.direction == "long":
        return sig.strength
    if sig.direction == "short":
        return -sig.strength
    return 0.0


def _effective_weight(
    name: str,
    strat: Strategy,
    regime_label: Optional[str],
    ctx: StrategyContext,
) -> float:
    if name == "funding_arb":
        if not ctx.allow_short or abs(ctx.funding_rate or 0.0) < FUNDING_MIN:
            return 0.0
    w = BASE_WEIGHTS.get(name, 0.04)
    if regime_label:
        if regime_label in strat.good_regimes:
            w *= REGIME_MATCH_MULT
        else:
            w *= REGIME_MISMATCH_MULT
    return w


def _blend_members(
    ctx: StrategyContext,
    regime_label: Optional[str],
) -> Tuple[float, List[dict]]:
    weighted_sum = 0.0
    total_w = 0.0
    members: List[dict] = []

    for strat in all_strategies(exclude="ensemble"):
        w = _effective_weight(strat.name, strat, regime_label, ctx)
        if w <= 0:
            continue
        try:
            sig = strat.generate(ctx)
        except Exception as exc:  # noqa: BLE001
            members.append({
                "name": strat.name, "weight": 0.0, "direction": "flat",
                "strength": 0.0, "signed": 0.0, "reason": f"error: {exc}",
            })
            continue

        signed = _signed_score(sig)
        weighted_sum += w * signed
        total_w += w
        members.append({
            "name": strat.name,
            "weight": round(w, 4),
            "direction": sig.direction,
            "strength": round(sig.strength, 3),
            "signed": round(signed, 3),
            "reason": sig.reason,
        })

    blended = (weighted_sum / total_w) if total_w > 0 else 0.0
    # Re-normalize reported weights for the dashboard breakdown.
    if total_w > 0:
        for m in members:
            m["weight_pct"] = round(m["weight"] / total_w * 100.0, 1)
    return blended, members


def _signal_from_blended(blended: float, members: List[dict], regime_label: Optional[str]) -> StrategySignal:
    strength = min(1.0, abs(blended))
    if blended > 0:
        direction = "long"
    elif blended < 0:
        direction = "short"
    else:
        direction = "flat"

    long_votes = sum(1 for m in members if m.get("direction") == "long" and m.get("weight", 0) > 0)
    short_votes = sum(1 for m in members if m.get("direction") == "short" and m.get("weight", 0) > 0)
    flat_votes = sum(1 for m in members if m.get("direction") == "flat" and m.get("weight", 0) > 0)

    return StrategySignal(
        direction=direction,
        strength=strength,
        reason=f"ensemble {blended:+.3f} ({long_votes}L/{short_votes}S/{flat_votes}F)",
        meta={
            "ensemble_score": round(blended, 4),
            "regime": regime_label,
            "base_weights": BASE_WEIGHTS,
            "members": members,
        },
    )


class EnsembleStrategy(Strategy):
    name = "ensemble"
    label = "Ensemble (all strategies)"
    description = (
        "Weighted consensus of every strategy. Regime-aware boosts (trend tools in "
        "trends, mean-reversion in ranges, etc.). Best general-purpose pick."
    )
    good_regimes = ("trend_up", "trend_down", "range", "volatile")
    backtest_note = "Backtest uses static weights; live uses regime-aware routing."

    def generate(self, ctx: StrategyContext) -> StrategySignal:
        use_regime = bool(ctx.params.get("use_regime_filter", True))
        regime_label = None
        if use_regime:
            regime_label = regime_mod.detect(ctx.df).label

        blended, members = _blend_members(ctx, regime_label)
        sig = _signal_from_blended(blended, members, regime_label)
        if sig.direction == "short" and not ctx.allow_short:
            return StrategySignal("flat", 0.0, sig.reason, meta=sig.meta)
        return sig

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        """Static-weight blend for backtesting (no per-bar regime reweight)."""
        acc = pd.Series(0.0, index=df.index)
        total_w = 0.0
        for strat in all_strategies(exclude="ensemble"):
            if strat.name == "funding_arb":
                continue
            w = BASE_WEIGHTS.get(strat.name, 0.04)
            if w <= 0:
                continue
            s = strat.signal_series(df, allow_short=allow_short)
            acc = acc.add(s * w, fill_value=0.0)
            total_w += w
        if total_w <= 0:
            return acc
        out = (acc / total_w).clip(-1.0, 1.0)
        if not allow_short:
            out = out.clip(lower=0.0)
        return out.fillna(0.0)


register(EnsembleStrategy())
