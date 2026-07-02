"""Tests for new coin offering helpers."""
from __future__ import annotations

import pandas as pd

from backend.trading.nco import evaluate_launch_entry, normalize_nco_symbol


def test_normalize_nco_symbol():
    assert normalize_nco_symbol("abc") == "ABC/USDT"
    assert normalize_nco_symbol("ETH/USDT") == "ETH/USDT"


def test_evaluate_launch_entry_bullish():
    df = pd.DataFrame({
        "close": [1.0, 1.02, 1.05, 1.08, 1.1],
        "volume": [100, 120, 150, 180, 200],
    })
    ok, score, reason = evaluate_launch_entry(df, launch_price=1.0)
    assert ok
    assert score >= 55
    assert reason


def test_evaluate_launch_entry_rejects_dump():
    df = pd.DataFrame({
        "close": [1.0, 0.95, 0.88, 0.85, 0.82],
        "volume": [100, 80, 70, 60, 50],
    })
    ok, score, reason = evaluate_launch_entry(df, launch_price=1.0)
    assert not ok
    assert score < 55
