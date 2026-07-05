"""Tests for PSX fundamentals parsing, scoring, blending, and pick integration.

All tests are offline: the company-page parser runs against an inline HTML
fixture and the pick builder is driven by a fake market-data object plus an
injected fundamentals provider, so nothing touches the network.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis.fundamentals import blend_overall, score_fundamentals
from backend.analysis.hold_outlook import build_daily_pick
from backend.data.psx_fundamentals import parse_company_html

SAMPLE_HTML = """
<div class="quote__name">Habib Bank Limited</div>
<div class="quote__sector">Commercial Banks</div>
<div class="stats_item"><div class="stats_label">P/E Ratio (TTM) *</div><div class="stats_value">7.15</div></div>
<div class="stats_item"><div class="stats_label">EPS (TTM)</div><div class="stats_value">42.75</div></div>
<div class="stats_item"><div class="stats_label">Market Cap (000's)</div><div class="stats_value">448,290,000</div></div>
<div class="stats_item"><div class="stats_label">Shares</div><div class="stats_value">1,466,852,508</div></div>
<div class="stats_item"><div class="stats_label">Dividend Yield</div><div class="stats_value">9.5 %</div></div>
<div class="stats_item"><div class="stats_label">LDCP</div><div class="stats_value">305.64</div></div>
"""


def test_parse_company_html_extracts_core_metrics():
    data = parse_company_html(SAMPLE_HTML)
    assert data["pe_ttm"] == 7.15
    assert data["eps_ttm"] == 42.75
    assert data["shares"] == 1466852508.0
    assert data["dividend_yield_pct"] == 9.5
    assert data["market_cap"] == 448_290_000 * 1000.0
    assert data["company"] == "Habib Bank Limited"
    assert data["sector"] == "Commercial Banks"


def test_parse_company_html_missing_values_are_none():
    data = parse_company_html("<html><body>no stats here</body></html>")
    assert data["pe_ttm"] is None
    assert data["market_cap"] is None


def test_score_fundamentals_undervalued():
    raw = {"pe_ttm": 7.0, "eps_ttm": 40.0, "dividend_yield_pct": 8.0, "market_cap": 4.0e11}
    rep = score_fundamentals(raw, price=280.0, asset_class="equity")
    assert rep is not None
    assert rep["verdict"] == "undervalued"
    assert rep["score"] > 55
    assert rep["coverage"] == 1.0
    assert rep["metrics"]["earnings_yield_pct"] is not None
    assert {f["name"] for f in rep["factors"]} >= {"Valuation", "Dividend"}


def test_score_fundamentals_expensive_scores_lower_than_cheap():
    cheap = score_fundamentals({"pe_ttm": 8.0, "eps_ttm": 5.0}, price=40.0, asset_class="equity")
    pricey = score_fundamentals({"pe_ttm": 45.0, "eps_ttm": 1.0}, price=45.0, asset_class="equity")
    assert pricey["verdict"] == "expensive"
    assert cheap["score"] > pricey["score"]


def test_score_fundamentals_loss_making():
    rep = score_fundamentals({"pe_ttm": None, "eps_ttm": -3.5}, price=20.0, asset_class="equity")
    assert rep["verdict"] == "loss_making"


def test_score_fundamentals_none_for_crypto_or_missing():
    assert score_fundamentals({"pe_ttm": 7.0}, price=10.0, asset_class="crypto") is None
    assert score_fundamentals(None, price=10.0, asset_class="equity") is None
    assert score_fundamentals({}, price=10.0, asset_class="equity") is None


def test_blend_overall_without_fundamentals_is_technical_only():
    out = blend_overall(70.0, None)
    assert out["overall_score"] == 70.0
    assert out["fundamentals_available"] is False


def test_blend_overall_loss_making_caps_recommendation():
    strong_tech = 88.0
    loss = score_fundamentals({"pe_ttm": None, "eps_ttm": -1.0}, price=10.0, asset_class="equity")
    out = blend_overall(strong_tech, loss)
    assert out["overall_score"] <= 52.0
    assert out["recommendation"] in ("hold", "avoid")


def test_blend_overall_good_fundamentals_between_scores():
    fund = score_fundamentals({"pe_ttm": 9.0, "eps_ttm": 5.0, "dividend_yield_pct": 6.0, "market_cap": 2e11}, price=45.0, asset_class="equity")
    out = blend_overall(60.0, fund)
    assert out["fundamentals_available"] is True
    # Overall is a weighted blend of 60 (TA) and the fundamental score.
    assert min(60.0, fund["score"]) - 1 <= out["overall_score"] <= max(60.0, fund["score"]) + 1


def _daily_df(n: int = 400, drift: float = 0.0006) -> pd.DataFrame:
    idx = pd.date_range("2023-01-01", periods=n, freq="1D", tz="UTC")
    close = 10 * np.cumprod(1 + np.full(n, drift))
    return pd.DataFrame(
        {
            "open": close * 0.99,
            "high": close * 1.01,
            "low": close * 0.98,
            "close": close,
            "volume": np.full(n, 1000.0),
        },
        index=idx,
    )


class _FakeMD:
    def __init__(self, symbols):
        # Slightly different drifts so the symbols get distinct technical scores.
        self._dfs = {s: _daily_df(drift=0.0004 + 0.0001 * i) for i, s in enumerate(symbols)}

    def fetch_ohlcv(self, symbol, timeframe, limit=400):
        return self._dfs[symbol]


def test_build_daily_pick_blends_and_ranks_by_fundamentals():
    symbols = ["AAA", "BBB", "CCC"]
    md = _FakeMD(symbols)
    fundamentals = {
        "AAA": {"pe_ttm": None, "eps_ttm": -2.0},                       # loss-making -> capped
        "BBB": {"pe_ttm": 8.0, "eps_ttm": 6.0, "dividend_yield_pct": 7.0, "market_cap": 3e11},  # strong
        "CCC": {"pe_ttm": 55.0, "eps_ttm": 0.5},                        # expensive
    }
    result = build_daily_pick(
        md,
        symbols,
        equity=1_000_000,
        currency="PKR",
        asset_class="equity",
        runners_up=2,
        fundamentals_provider=lambda s: fundamentals.get(s),
    )
    assert result["ok"] is True
    pick = result["pick"]
    # Fundamentals attached to the winner and every runner-up.
    assert pick["fundamentals"] is not None
    assert pick["fundamentals_available"] is True
    assert pick["overall_score"] is not None
    for r in result["runners_up"]:
        assert "fundamentals" in r
        assert "overall_score" in r
    # The pick is the highest blended (overall) score in the shortlist.
    for r in result["runners_up"]:
        assert pick["overall_score"] >= r["overall_score"]
    # The loss-making name must not be crowned the pick.
    assert pick["symbol"] != "AAA"
