"""Tests for the continuous evaluator service."""
from __future__ import annotations

from backend.evaluator.service import EvaluatorService


def test_evaluator_service_status_defaults():
    svc = EvaluatorService()
    st = svc.status()
    assert st["running"] is False
    assert st["cycle_count"] == 0
    assert st["events"] == []


def test_evaluator_service_cycle(monkeypatch):
    fake_report = {
        "ran_at": "2025-01-01T00:00:00+00:00",
        "months": 6,
        "search_phase": {"name": "core", "label": "Core"},
        "suggestion": {"tier": "exploratory", "headline": "Watch"},
        "observations": [],
        "trade_patterns": {"available": False},
        "statistical": {"insights": []},
        "best": {
            "score": 42.5,
            "candidate": {"label": "blended/1h/thr65", "strategy": "blended", "timeframe": "1h", "signal_threshold": 65},
            "aggregate": {"mean_return_pct": 3.2, "total_trades": 20, "total_net_pnl_usd": 150.0},
            "symbols": [{"symbol": "BTC/USDT"}],
        },
        "recommendation": {"should_apply": False, "reason": "walk-forward stability too low"},
        "applied": {"ok": False},
        "top_5": [],
    }

    class FakeAgent:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def run(self, *, seed=None):
            return fake_report

    monkeypatch.setattr("backend.evaluator.service.EvaluatorAgent", FakeAgent)
    svc = EvaluatorService(auto_apply=True)
    svc._run_cycle()

    assert svc.cycle_count == 1
    assert svc.last_report is not None
    assert "symbols" not in (svc.last_report.get("best") or {})
    assert svc.best_score_ever == 42.5
    assert svc.best_candidate_label == "blended/1h/thr65"
    st = svc.status()
    assert st["last_best"]["label"] == "blended/1h/thr65"
    assert len(st["events"]) >= 2
