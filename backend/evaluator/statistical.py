"""Statistical inference on experiment history and live trade patterns."""
from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from typing import Dict, List, Optional


def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _bootstrap_mean_ci(values: List[float], *, n: int = 400, alpha: float = 0.1) -> Dict:
    """Simple bootstrap CI for the mean (no scipy dependency)."""
    if not values:
        return {"mean": 0.0, "ci_low": 0.0, "ci_high": 0.0, "n": 0}
    if len(values) == 1:
        v = values[0]
        return {"mean": v, "ci_low": v, "ci_high": v, "n": 1}
    rng = random.Random(42)
    means = []
    for _ in range(n):
        sample = [values[rng.randrange(len(values))] for _ in range(len(values))]
        means.append(_mean(sample))
    means.sort()
    lo = means[int((alpha / 2) * n)]
    hi = means[int((1 - alpha / 2) * n) - 1]
    return {"mean": round(_mean(values), 4), "ci_low": round(lo, 4), "ci_high": round(hi, 4), "n": len(values)}


def summarize_experiment_history(experiments: List[Dict]) -> Dict:
    """Aggregate recurring winners and stability across past evaluator runs."""
    if not experiments:
        return {"runs": 0, "available": False, "insights": ["No experiment history yet."]}

    labels = Counter()
    strategy_wins = Counter()
    tf_wins = Counter()
    returns: List[float] = []
    scores: List[float] = []

    for exp in experiments:
        best = exp.get("best") or {}
        cand = best.get("candidate") or {}
        agg = best.get("aggregate") or {}
        lbl = cand.get("label") or "?"
        labels[lbl] += 1
        strategy_wins[cand.get("strategy", "?")] += 1
        tf_wins[cand.get("timeframe", "?")] += 1
        if agg.get("mean_return_pct") is not None:
            returns.append(float(agg["mean_return_pct"]))
        if best.get("score") is not None:
            scores.append(float(best["score"]))

    top_configs = labels.most_common(5)
    insights = [
        f"Across {len(experiments)} runs, most frequent winner: {top_configs[0][0]} ({top_configs[0][1]}×)."
        if top_configs else "No dominant config yet.",
    ]
    if strategy_wins:
        insights.append(
            "Strategy win counts: "
            + ", ".join(f"{k} {v}×" for k, v in strategy_wins.most_common(4))
        )
    if tf_wins:
        insights.append(
            "Timeframe win counts: "
            + ", ".join(f"{k} {v}×" for k, v in tf_wins.most_common(4))
        )

    ret_ci = _bootstrap_mean_ci(returns)
    if returns:
        insights.append(
            f"Mean backtest return across best-per-run: {ret_ci['mean']:.2f}% "
            f"(90% CI {ret_ci['ci_low']:.2f}–{ret_ci['ci_high']:.2f}%)."
        )

    return {
        "runs": len(experiments),
        "available": True,
        "top_configs": [{"label": l, "wins": n} for l, n in top_configs],
        "by_strategy": dict(strategy_wins.most_common()),
        "by_timeframe": dict(tf_wins.most_common()),
        "return_bootstrap": ret_ci,
        "avg_best_score": round(_mean(scores), 2) if scores else None,
        "insights": insights,
    }


def correlate_live_vs_backtest(
    trade_patterns: Dict,
    current_best: Optional[Dict],
) -> List[str]:
    """Cross-check live trade patterns against the latest backtest winner."""
    notes: List[str] = []
    if not trade_patterns.get("available") or not current_best:
        return notes

    live_strats = {r["bucket"]: r for r in trade_patterns.get("by_strategy", [])}
    cand = (current_best.get("candidate") or {})
    strat = cand.get("strategy")
    if strat and strat in live_strats:
        row = live_strats[strat]
        notes.append(
            f"Live data for {strat}: {row['trades']} trades, {row['win_rate_pct']}% wins, "
            f"{row['total_pnl']:+.0f} USD — compare to backtest before switching."
        )
    elif strat and live_strats:
        notes.append(
            f"Backtest favours {strat}, but live history has no closed trades for that strategy yet."
        )
    return notes


def build_statistical_report(
    experiments: List[Dict],
    trade_patterns: Dict,
    current_best: Optional[Dict],
    *,
    phase_statistical: bool,
) -> Dict:
    """Full statistical layer — heavier when search grid is exhausted."""
    history = summarize_experiment_history(experiments)
    cross = correlate_live_vs_backtest(trade_patterns, current_best)
    insights = list(history.get("insights") or []) + cross

    if phase_statistical and history.get("available"):
        insights.append(
            "Search grid largely explored — prioritising statistical synthesis over new backtests."
        )
        # Rank configs by how often they win AND their average score when they win
        config_scores: Dict[str, List[float]] = defaultdict(list)
        for exp in experiments:
            best = exp.get("best") or {}
            cand = best.get("candidate") or {}
            lbl = cand.get("label")
            if lbl and best.get("score") is not None:
                config_scores[lbl].append(float(best["score"]))
        ranked = sorted(
            ((lbl, _mean(scores), len(scores)) for lbl, scores in config_scores.items()),
            key=lambda x: (x[1], x[2]),
            reverse=True,
        )[:5]
        if ranked:
            insights.append(
                "Statistical rank (avg score when winning): "
                + "; ".join(f"{lbl} ({avg:.1f}, {n} runs)" for lbl, avg, n in ranked)
            )

    return {
        "phase_statistical": phase_statistical,
        "history": history,
        "cross_check": cross,
        "insights": insights,
    }
