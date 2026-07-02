"""Performance / risk-adjusted metrics for an equity curve + trade list.

All metrics are computed from:
  * ``equity``   - a list of portfolio equity values sampled once per bar.
  * ``trades``   - a list of per-trade results, each a dict with at least
                   ``pnl`` (net currency P&L) and ``r`` (R-multiple, i.e.
                   pnl / initial risk). Fees should already be netted into pnl.
  * ``bars_per_year`` - annualization factor for the bar frequency
                   (e.g. 1h bars -> 24*365 = 8760).

Everything is defensive: empty / degenerate inputs return zeros rather than
raising, so the API and dashboard never blow up on a strategy that made no
trades.
"""
from __future__ import annotations

import math
from typing import Dict, List, Sequence


def _returns(equity: Sequence[float]) -> List[float]:
    out: List[float] = []
    for i in range(1, len(equity)):
        prev = equity[i - 1]
        if prev > 0:
            out.append(equity[i] / prev - 1.0)
        else:
            out.append(0.0)
    return out


def _std(xs: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    return math.sqrt(var)


def max_drawdown(equity: Sequence[float]) -> float:
    """Largest peak-to-trough decline as a positive fraction (0.25 == -25%)."""
    peak = -math.inf
    mdd = 0.0
    for v in equity:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (peak - v) / peak
            if dd > mdd:
                mdd = dd
    return mdd


def compute_metrics(
    equity: Sequence[float],
    trades: Sequence[Dict],
    bars_per_year: float = 8760.0,
    starting_equity: float | None = None,
) -> Dict:
    equity = [float(x) for x in equity if x is not None]
    if len(equity) < 2:
        equity = list(equity) or [0.0, 0.0]

    start = starting_equity if starting_equity is not None else (equity[0] if equity else 0.0)
    end = equity[-1] if equity else 0.0

    rets = _returns(equity)
    n = len(rets)

    total_return = (end / start - 1.0) if start > 0 else 0.0

    # Annualized return (CAGR) from the number of bars elapsed.
    years = n / bars_per_year if bars_per_year > 0 else 0.0
    if years > 0 and start > 0 and end > 0:
        cagr = (end / start) ** (1.0 / years) - 1.0
    else:
        cagr = 0.0

    mean_r = (sum(rets) / n) if n else 0.0
    vol = _std(rets)
    ann_factor = math.sqrt(bars_per_year)
    sharpe = (mean_r / vol * ann_factor) if vol > 0 else 0.0

    downside = [r for r in rets if r < 0]
    dstd = _std(downside) if len(downside) >= 2 else 0.0
    sortino = (mean_r / dstd * ann_factor) if dstd > 0 else 0.0

    mdd = max_drawdown(equity)
    calmar = (cagr / mdd) if mdd > 0 else 0.0

    # Trade-level stats.
    pnls = [float(t.get("pnl", 0.0)) for t in trades]
    rs = [float(t.get("r", 0.0)) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    num_trades = len(pnls)
    win_rate = (len(wins) / num_trades * 100.0) if num_trades else 0.0
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else (gross_win if gross_win > 0 else 0.0)
    avg_win = (gross_win / len(wins)) if wins else 0.0
    avg_loss = (-gross_loss / len(losses)) if losses else 0.0
    expectancy = (sum(pnls) / num_trades) if num_trades else 0.0
    avg_r = (sum(rs) / len(rs)) if rs else 0.0
    fees = sum(float(t.get("fee", 0.0)) for t in trades)

    return {
        "starting_equity": round(start, 2),
        "ending_equity": round(end, 2),
        "total_return_pct": round(total_return * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "calmar": round(calmar, 2),
        "max_drawdown_pct": round(mdd * 100.0, 2),
        "num_trades": num_trades,
        "win_rate_pct": round(win_rate, 1),
        "profit_factor": round(profit_factor, 2),
        "expectancy": round(expectancy, 2),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "avg_r": round(avg_r, 2),
        "total_fees": round(fees, 2),
        "net_pnl": round(sum(pnls), 2),
    }
