"""Tests for trend predictor price-distribution + direction MLP."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.ml.mlp_numpy import MLPModel
from backend.ml.trend_predictor import (
    DIRECTION_CONFIDENCE,
    PRICE_BIN_COUNT,
    SEQUENCE_LEN,
    _attach_outcome_fields,
    _build_sequences,
    _evaluate_holdout,
    bars_per_day,
    build_bar_features,
    decode_price_distribution,
    load_model,
    normalize_timeframe,
    prob_up_from_distribution,
    save_model,
    summarize_forecast_evaluation,
)


def _synthetic_ohlcv(n: int = 800, freq: str = "1min") -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=n, freq=freq, tz="UTC")
    close = 100 + np.cumsum(np.random.default_rng(0).normal(0, 0.05, n))
    return pd.DataFrame(
        {
            "open": close - 0.02,
            "high": close + 0.05,
            "low": close - 0.05,
            "close": close,
            "volume": np.full(n, 1000.0),
        },
        index=idx,
    )


def test_build_sequences_shape():
    df = _synthetic_ohlcv(600)
    feats = build_bar_features(df)
    X, y_bins, y_dir, ref_idx = _build_sequences(feats, df["close"], stride=2)
    assert X.shape[1] == SEQUENCE_LEN * 12
    assert len(y_bins) == len(y_dir) == len(ref_idx) == len(X)


def test_prob_up_from_distribution():
    probs = np.zeros(PRICE_BIN_COUNT)
    probs[PRICE_BIN_COUNT // 2 + 1] = 1.0
    assert prob_up_from_distribution(probs) == pytest.approx(1.0)


def test_evaluate_holdout_runs():
    df = _synthetic_ohlcv(700)
    feats = build_bar_features(df)
    X, y_bins, y_dir, ref_idx = _build_sequences(feats, df["close"], stride=1)
    closes = df["close"].to_numpy(dtype=float)
    split = 400
    price_m = MLPModel(layer_sizes=[32, 16, PRICE_BIN_COUNT])
    dir_m = MLPModel(layer_sizes=[32, 16, 2])
    price_m.fit(X[:split], y_bins[:split], epochs=3, batch_size=64)
    dir_m.fit(X[:split], y_dir[:split].astype(float), epochs=3, batch_size=64)
    assert len(X) > split
    metrics = _evaluate_holdout(
        X[split:], y_bins[split:], y_dir[split:], ref_idx[split:], closes, price_m, dir_m,
    )
    assert "holdout_direction_prob_up" in metrics
    assert metrics["holdout_samples"] == len(X) - split


def test_summarize_forecast_evaluation_pct():
    points = [
        {
            "actual_next_close": 101.0,
            "prediction_error_pct": 0.1,
            "prediction_error_bps": 10.0,
            "direction_correct_prob_up": True,
            "direction_correct_binary": True,
            "confident_prob_up": True,
            "direction_actual": "up",
        },
        {
            "actual_next_close": 99.0,
            "prediction_error_pct": -0.2,
            "prediction_error_bps": -20.0,
            "direction_correct_prob_up": False,
            "direction_correct_binary": False,
            "confident_prob_up": False,
            "direction_actual": "down",
        },
    ]
    ev = summarize_forecast_evaluation(points)
    assert ev["direction_accuracy_prob_up"] == 0.5
    assert ev["direction_confidence_threshold"] == DIRECTION_CONFIDENCE


def test_normalize_timeframe_rejects_unknown():
    with pytest.raises(ValueError):
        normalize_timeframe("2m")


def test_bars_per_day_timeframes():
    assert bars_per_day("1h") == 24


def test_save_load_model(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.ml.trend_predictor.MODELS_DIR", tmp_path)
    m = MLPModel(layer_sizes=[16, 8, PRICE_BIN_COUNT])
    X = np.random.default_rng(2).normal(size=(200, 48))
    y = np.random.default_rng(3).integers(0, PRICE_BIN_COUNT, size=200)
    m.fit(X, y, epochs=5, batch_size=64)
    m.info = {"test": True, "model_type": "price_distribution"}
    save_model(m, "SOL/USDT", "15m", 180)
    assert load_model("SOL/USDT", "15m", 180).is_trained
