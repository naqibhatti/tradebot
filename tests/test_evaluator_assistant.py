"""Tests for evaluator assistant modules."""
from __future__ import annotations

from backend.evaluator.observations import build_observations, build_suggestion
from backend.evaluator.search_phases import phase_for_cycle, sample_candidates_for_phase
from backend.evaluator.statistical import summarize_experiment_history


def test_phase_expands_over_cycles():
    p0 = phase_for_cycle(1)
    p1 = phase_for_cycle(26)
    p3 = phase_for_cycle(200)
    assert p0["name"] == "core"
    assert "4h" in p0["timeframes"]
    assert "1h" not in p0["timeframes"]
    assert len(p1["timeframes"]) >= 2
    assert p3["statistical_mode"] is True


def test_sample_candidates_respects_phase_budget():
    phase = phase_for_cycle(30)
    cands = sample_candidates_for_phase(10, phase, seed=7)
    assert len(cands) == 10
    tfs = {c["timeframe"] for c in cands}
    assert tfs.issubset(set(phase["timeframes"]))


def test_build_suggestion_moderate_when_profitable_not_stable():
    rec = {
        "should_apply": False,
        "reason": "Walk-forward stability low",
        "profile_patch": {"strategy": "blended", "signal_threshold": 65},
    }
    best = {
        "score": 12.0,
        "candidate": {"label": "blended/1h/thr65"},
        "aggregate": {"mean_return_pct": 0.2},
        "walk_forward": {"positive_folds": 12, "total_folds": 48},
    }
    sug = build_suggestion(rec, best, baseline_score=5.0)
    assert sug["tier"] in ("moderate", "exploratory")
    assert sug["confidence_pct"] > 0


def test_summarize_experiment_history():
    exps = [
        {"best": {"score": 10, "candidate": {"label": "a", "strategy": "blended", "timeframe": "1h"}, "aggregate": {"mean_return_pct": 0.1}}},
        {"best": {"score": 11, "candidate": {"label": "a", "strategy": "blended", "timeframe": "1h"}, "aggregate": {"mean_return_pct": 0.2}}},
    ]
    summary = summarize_experiment_history(exps)
    assert summary["runs"] == 2
    assert summary["top_configs"][0]["label"] == "a"


def test_annualize_and_benchmark_comparison():
    from backend.evaluator.benchmark import annualize_return, benchmark_comparison

    assert annualize_return(0.1, 6) == round(((1.001) ** 2 - 1) * 100, 2)
    cmp = benchmark_comparison(0.1, 6, {"btc_annualized_pct": 25.0, "btc_total_return_pct": 12.0})
    assert cmp["annualized_pct"] < 11
    assert cmp["target_status"] == "below_target"
    assert "BTC" in cmp["one_liner"]


def test_build_plain_summary_readable():
    from backend.evaluator.observations import build_plain_summary

    report = {
        "months": 6,
        "baseline": {
            "aggregate": {"mean_return_pct": -13.12, "total_net_pnl_usd": -9491},
        },
        "best": {
            "candidate": {"label": "mean_reversion/4h/thr55"},
            "aggregate": {
                "mean_return_pct": 0.1,
                "median_return_pct": 0.12,
                "total_net_pnl_usd": 145.0,
                "total_trades": 43,
                "hit_rate_pct": 60.5,
                "max_drawdown_pct": 1.84,
                "sharpe": 0.25,
                "symbols_tested": 12,
                "profitable_symbols": 6,
            },
            "walk_forward": {"positive_folds": 11, "total_folds": 48},
        },
        "suggestion": {"tier": "exploratory", "headline": "Watch mean_reversion/4h/thr55", "auto_apply_eligible": False},
        "benchmark": {"btc_annualized_pct": 40.0, "btc_total_return_pct": 18.0, "months": 6},
    }
    plain = build_plain_summary(report)
    assert "6 months" in plain["return"]["one_liner"]
    assert plain["return"]["grade"] == "positive"
    assert plain["benchmark"]["annualized_pct"] < 11
    assert "Goal check" in plain["return"]["details"][-2] or any("Goal check" in d for d in plain["return"]["details"])


def test_build_observations_includes_phase_and_patterns():
    report = {
        "months": 6,
        "best": {"candidate": {"label": "x"}, "aggregate": {"mean_return_pct": 0.1}, "score": 10},
        "recommendation": {"should_apply": False, "reason": "test"},
        "suggestion": {"tier": "exploratory", "headline": "Watch x"},
        "top_5": [{"candidate": {"label": "x"}, "score": 10, "aggregate": {"mean_return_pct": 0.1}}],
    }
    obs = build_observations(
        report=report,
        trade_patterns={"available": False, "summary": "no trades"},
        statistical={"insights": ["hist insight"]},
        search_phase={"label": "Core", "timeframes": ["1h"], "statistical_mode": False},
    )
    cats = {o["category"] for o in obs}
    assert "phase" in cats
    assert "live_trades" in cats
