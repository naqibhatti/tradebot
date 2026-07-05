"""Tests for PSX ChatGPT validation layer."""
from __future__ import annotations

from backend.analysis.psx_llm_review import _bot_summary, _comparison, _extract_json


def test_extract_json_from_fenced_response():
    raw = 'Here is the result:\n{"agreement": "partial", "recommendation": "hold"}'
    out = _extract_json(raw)
    assert out["agreement"] == "partial"


def test_bot_summary_from_pick():
    pick = {
        "symbol": "OGDC",
        "price": 150.0,
        "composite_score": 72.0,
        "overall_score": 68.0,
        "overall_recommendation": "accumulate",
        "confidence": "moderate",
        "timeframe": {"label": "6–12 months"},
        "horizons": [
            {"label": "6 months", "prob_positive_pct": 55, "return_pct": {"p50": 8.0}},
            {"label": "12 months", "prob_positive_pct": 60, "return_pct": {"p50": 14.0}},
        ],
        "fundamentals": {
            "verdict": "fairly_valued",
            "metrics": {"pe_ttm": 5.2, "earnings_yield_pct": 19.2, "market_cap": 2e11},
        },
    }
    s = _bot_summary(pick)
    assert s["symbol"] == "OGDC"
    assert s["return_12m_median_pct"] == 14.0


def test_comparison_delta():
    pick = {
        "overall_recommendation": "accumulate",
        "horizons": [{"label": "12 months", "return_pct": {"p50": 10.0}}],
    }
    llm = {
        "agreement": "partial",
        "recommendation": "hold",
        "confidence_pct": 55,
        "projected_return_pct_12m": {"mid": 6.0},
    }
    cmp = _comparison(pick, llm)
    assert cmp["return_delta_pct"] == -4.0
    assert cmp["recommendation_aligned"] is False
