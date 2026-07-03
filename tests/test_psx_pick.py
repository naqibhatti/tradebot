"""Tests for PSX symbol helpers and daily pick builder."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.analysis.hold_outlook import build_psx_daily_pick
from backend.data.psx_symbols import list_psx_symbols, normalize_psx_symbol, to_yahoo_symbol


def test_to_yahoo_symbol_legacy():
    assert to_yahoo_symbol("HBL") == "HBL"


def test_psx_symbol_normalization():
    assert normalize_psx_symbol("engro.ka") == "ENGRO"
    assert normalize_psx_symbol("HBL.KSE") == "HBL"


def test_list_psx_symbols_respects_limit():
    syms = list_psx_symbols(limit=10)
    assert len(syms) == 10
    assert "HBL" in list_psx_symbols(limit=80)


class _FakePsxMarket:
    def list_psx_symbols(self, *, limit: int = 80):
        return ["AAA", "BBB", "CCC"][:limit]

    def fetch_ohlcv(self, symbol: str, timeframe: str = "1d", *, limit: int = 400, ttl=None):
        n = 400
        idx = pd.date_range("2023-01-01", periods=n, freq="B", tz="UTC")
        drift = {"AAA": 0.002, "BBB": 0.0005, "CCC": -0.0003}.get(symbol, 0.001)
        close = 100 * np.cumprod(1 + np.full(n, drift))
        return pd.DataFrame(
            {
                "open": close * 0.99,
                "high": close * 1.01,
                "low": close * 0.98,
                "close": close,
                "volume": np.full(n, 50000.0),
            },
            index=idx,
        )


def test_build_psx_daily_pick_structure():
    result = build_psx_daily_pick(_FakePsxMarket(), equity=1_000_000, limit=3)
    assert result["ok"] is True
    assert result["currency"] == "PKR"
    assert result["market"] == "psx"
    assert result["pick"]["symbol"] == "AAA"
    assert result["pick"]["allocation"]["currency"] == "PKR"
    assert "spot" in result["pick"]["projections"]
    assert "leveraged_2x" not in result["pick"]["projections"]
