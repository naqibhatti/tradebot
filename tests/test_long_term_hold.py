"""Tests for coin research and long-term hold strategy."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.analysis.coin_research import analyze_coin, rank_coins, score_series, signal_from_score
from backend.strategies import get_strategy, list_strategies
from backend.strategies.base import StrategyContext


def _synthetic_uptrend(n: int = 300) -> pd.DataFrame:
    idx = pd.date_range("2023-01-01", periods=n, freq="D")
    close = pd.Series(range(100, 100 + n), dtype=float, index=idx)
    return pd.DataFrame(
        {
            "open": close - 0.5,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": 1_000_000.0,
        },
        index=idx,
    )


def test_coin_research_scores_uptrend_high():
    df = _synthetic_uptrend(300)
    report = analyze_coin(df, "TEST/USDT")
    assert report.composite_score >= 55.0
    assert report.recommendation in ("accumulate", "strong_accumulate", "hold")


def test_score_series_vectorized_matches_length():
    df = _synthetic_uptrend(300)
    series = score_series(df, "TEST/USDT")
    assert len(series) == len(df)
    assert float(series.iloc[-1]) > 0.0


def test_signal_from_score_thresholds():
    assert signal_from_score(70.0) > 0.6
    assert signal_from_score(40.0) > 0.0
    assert signal_from_score(30.0) == 0.0


def test_long_term_hold_registered():
    names = {s["name"] for s in list_strategies()}
    assert "long_term_hold" in names
    strat = get_strategy("long_term_hold")
    assert strat.backtestable is True


def test_long_term_hold_generate_long_on_uptrend():
    df = _synthetic_uptrend(300)
    strat = get_strategy("long_term_hold")
    ctx = StrategyContext(symbol="TEST/USDT", df=df, params={})
    sig = strat.generate(ctx)
    assert sig.direction == "long"
    assert sig.strength > 0.0


def test_parabolic_move_scores_lower_than_steady_uptrend():
    steady = _synthetic_uptrend(300)
    steady_score = analyze_coin(steady, "STEADY/USDT").composite_score

    idx = pd.date_range("2023-01-01", periods=300, freq="D")
    base = pd.Series(0.05, index=idx)
    base.iloc[-30:] = base.iloc[-31] * np.linspace(1.0, 10.0, 30)
    pump = pd.DataFrame(
        {
            "open": base * 0.98,
            "high": base * 1.05,
            "low": base * 0.95,
            "close": base,
            "volume": 1_000_000.0,
        },
        index=idx,
    )
    pump_score = analyze_coin(pump, "PUMP/USDT").composite_score
    assert pump_score < steady_score
    assert pump_score < 62.0


def test_rank_coins_empty_on_bad_data(monkeypatch):
    class FakeMD:
        def fetch_ohlcv(self, symbol, timeframe, limit=400):
            raise RuntimeError("offline")

    assert rank_coins(FakeMD(), ["BTC/USDT"]) == []
