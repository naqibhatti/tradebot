"""Profitability objective for ranking candidate configurations."""
from __future__ import annotations

from typing import Dict, Optional


def profitability_score(
    aggregate: Dict,
    walk_forward: Optional[Dict] = None,
    *,
    min_trades: int = 8,
) -> float:
    """Higher is better. Combines return, risk-adjusted stats, and OOS stability.

    ``aggregate`` should contain keys from multi-symbol backtest rollup:
    mean_return_pct, total_trades, max_drawdown_pct, sharpe, hit_rate_pct, profitable_symbols.
    """
    ret = float(aggregate.get("mean_return_pct") or 0.0)
    trades = int(aggregate.get("total_trades") or 0)
    mdd = float(aggregate.get("max_drawdown_pct") or 0.0)
    sharpe = float(aggregate.get("sharpe") or 0.0)
    hit = float(aggregate.get("hit_rate_pct") or 0.0)
    profitable = int(aggregate.get("profitable_symbols") or 0)
    symbols = int(aggregate.get("symbols_tested") or 1)

    wf = walk_forward or {}
    folds = int(wf.get("total_folds") or 0)
    pos_folds = int(wf.get("positive_folds") or 0)
    wf_ratio = (pos_folds / folds) if folds else 0.0
    wf_ret = float(wf.get("avg_return_pct") or 0.0)

    score = (
        ret * 2.5
        + sharpe * 4.0
        + hit * 0.08
        + wf_ret * 1.5
        + wf_ratio * 12.0
        + (profitable / symbols) * 8.0
        - mdd * 0.35
    )
    if trades < min_trades:
        score -= 15.0 + (min_trades - trades)
    if ret < 0:
        score += ret * 0.5  # extra penalty on losses
    return round(score, 3)
