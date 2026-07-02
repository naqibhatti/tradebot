"""Unit tests for per-symbol meta model helpers."""
import numpy as np
import pandas as pd

from backend.ml.meta_model import (
    HISTORY_PERIODS,
    MIN_TRAIN_SAMPLES,
    _best_labeled_rows,
    period_to_bars,
    training_threshold_candidates,
)


def test_period_to_bars_90d_1h():
    bars = period_to_bars("90d", "1h")
    assert 2150 <= bars <= 2180  # ~90 * 24 + 20


def test_period_to_bars_unknown_defaults_to_90d():
    bars = period_to_bars("invalid", "1h")
    expected = period_to_bars("90d", "1h")
    assert bars == expected


def test_period_to_bars_clamped():
    bars = period_to_bars("730d", "1m")
    assert bars == 5000


def test_history_periods_keys():
    assert set(HISTORY_PERIODS) == {"30d", "90d", "180d", "365d", "730d"}


def test_training_threshold_candidates_trend_includes_low_floor():
    vals = training_threshold_candidates("trend", 60.0)
    assert vals[0] == 60.0
    assert 5.0 in vals


def test_best_labeled_rows_relaxes_threshold():
    n = 120
    idx = pd.date_range("2024-01-01", periods=n, freq="h", tz="UTC")
    close = np.linspace(100, 130, n) + np.sin(np.arange(n) / 3.0)
    df = pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1, "close": close,
        "volume": np.full(n, 1000.0),
    }, index=idx)
    sig = pd.Series(0.0, index=idx)
    sig.iloc[20:80] = 0.45
    sig.iloc[80:110] = -0.55
    xs, ys, thr, n_events = _best_labeled_rows(df, sig, [60.0, 40.0, 25.0], 2.0, 2.0, 24)
    assert n_events >= MIN_TRAIN_SAMPLES
    assert thr <= 40.0
    assert len(xs) == len(ys) == n_events
