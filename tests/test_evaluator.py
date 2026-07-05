"""Tests for the evaluator agent."""
from __future__ import annotations

from backend.evaluator.objective import profitability_score
from backend.evaluator.search_space import candidate_to_profile_patch, sample_candidates


def test_profitability_score_prefers_positive_return():
    good = profitability_score({
        "mean_return_pct": 5.0,
        "total_trades": 40,
        "max_drawdown_pct": 8.0,
        "sharpe": 1.2,
        "hit_rate_pct": 55.0,
        "profitable_symbols": 8,
        "symbols_tested": 12,
    }, {"positive_folds": 3, "total_folds": 4, "avg_return_pct": 4.0})
    bad = profitability_score({
        "mean_return_pct": -10.0,
        "total_trades": 40,
        "max_drawdown_pct": 25.0,
        "sharpe": -1.0,
        "hit_rate_pct": 40.0,
        "profitable_symbols": 1,
        "symbols_tested": 12,
    }, {"positive_folds": 1, "total_folds": 4, "avg_return_pct": -5.0})
    assert good > bad


def test_profitability_score_penalizes_few_trades():
    few = profitability_score({"mean_return_pct": 10.0, "total_trades": 2, "max_drawdown_pct": 2.0})
    many = profitability_score({"mean_return_pct": 10.0, "total_trades": 30, "max_drawdown_pct": 2.0})
    assert many > few


def test_sample_candidates_includes_seeds_and_respects_budget():
    cands = sample_candidates(8, seed=42)
    assert len(cands) == 8
    labels = {c.get("label") for c in cands}
    assert "seed_mean_reversion_4h_55" in labels


def test_candidate_to_profile_patch_excludes_timeframe():
    patch = candidate_to_profile_patch({
        "strategy": "blended",
        "timeframe": "4h",
        "signal_threshold": 65.0,
    })
    assert patch["strategy"] == "blended"
    assert patch["signal_threshold"] == 65.0
    assert "timeframe" not in patch
