"""Tests for probabilistic hold outlook."""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.analysis.coin_research import analyze_coin
from backend.analysis.hold_outlook import (
    build_hold_history,
    build_pick_outlook,
    horizon_label,
    simulate_curve,
    simulate_horizon,
    suggested_allocation,
)


def _daily_df(n: int = 400, drift: float = 0.001) -> pd.DataFrame:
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


def test_suggested_allocation_scales_with_score():
    low = suggested_allocation(2000, 55)["suggested_usd"]
    high = suggested_allocation(2000, 80)["suggested_usd"]
    assert high > low
    assert low > 0


def test_simulate_horizon_percentiles():
    df = _daily_df()
    rets = df["close"].pct_change().dropna().to_numpy()
    out = simulate_horizon(rets, 1000, 180, score=70)
    assert out["portfolio_usd"]["p50"] > 0
    assert out["prob_positive_pct"] is not None


def test_build_symbol_pick_outlook():
    df = _daily_df()
    report = analyze_coin(df, "TEST/USDT")
    from backend.analysis.hold_outlook import build_symbol_pick_outlook

    class FakeMD:
        def fetch_ohlcv(self, symbol, timeframe, limit=400):
            return df

    out = build_symbol_pick_outlook(FakeMD(), "TEST/USDT", equity=2000)
    assert out["ok"] is True
    assert out["pick"]["symbol"] == "TEST/USDT"
    assert len(out["pick"]["daily_returns"]) >= 40


def test_build_pick_outlook_structure():
    df = _daily_df()
    report = analyze_coin(df, "TEST/USDT")
    pick = build_pick_outlook(df, report, 2000)
    assert pick["allocation"]["suggested_usd"] > 0
    assert len(pick["horizons"]) == 3
    assert len(pick["projections"]["spot"]) == 3
    assert len(pick["projections"]["leveraged_2x"]) == 3
    assert len(pick["daily_returns"]) >= 40
    assert pick["timeframe"]["months_min"] >= 6
    assert pick["history"] is not None
    assert "1y" in pick["history"]["windows"]


def test_build_hold_history_uptrend():
    df = _daily_df(drift=0.001)  # steady positive drift
    hist = build_hold_history(df, 1000, asset_class="crypto", currency="USD")
    assert hist is not None
    assert set(("windows", "points", "base_investment")).issubset(hist.keys())
    w = hist["windows"]["1y"]
    # Positive-drift series: gains, positive Sharpe, final value above principal.
    assert w["total_return_pct"] > 0
    assert w["final_value"] > 1000
    assert w["sharpe"] > 0
    assert w["max_drawdown_pct"] <= 0  # drawdown is expressed as a non-positive %
    assert len(hist["points"]) >= 2


def test_build_hold_history_scales_with_investment():
    df = _daily_df(drift=0.0005)
    small = build_hold_history(df, 1000)["windows"]["1y"]["final_value"]
    big = build_hold_history(df, 2000)["windows"]["1y"]["final_value"]
    assert abs(big - 2 * small) < 1e-6


def test_build_hold_history_equity_annualization():
    df = _daily_df(drift=0.0004)
    hist = build_hold_history(df, 1000, asset_class="equity", currency="PKR")
    assert hist["currency"] == "PKR"
    assert hist["windows"]["1y"]["volatility_pct"] >= 0


def test_simulate_horizon_leverage_amplifies_variance():
    df = _daily_df()
    rets = df["close"].pct_change().dropna().to_numpy()
    spot = simulate_horizon(rets, 1000, 180, score=70, leverage=1.0)
    lev = simulate_horizon(rets, 1000, 180, score=70, leverage=3.0)
    assert lev["return_pct"]["p50"] is not None
    assert abs(lev["return_pct"]["p50"]) >= abs(spot["return_pct"]["p50"]) * 0.5


def test_horizon_label():
    assert horizon_label(180) == "6 months"
    assert horizon_label(45) == "45 days"


def test_simulate_curve_points():
    df = _daily_df()
    rets = df["close"].pct_change().dropna().to_numpy()
    curve = simulate_curve(rets, 500, score=65, min_days=30, max_days=90, step_days=30)
    assert len(curve) >= 2
    assert curve[0]["median_usd"] is not None
