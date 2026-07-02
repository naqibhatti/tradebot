"""Tests for exchange orders, reconciliation, scalping loop, meta holdout."""
from __future__ import annotations

import numpy as np

from backend.trading.brokers import _liquidation_price
from backend.trading.engine import TradingEngine
from backend.trading.calibration import SCALPING_FUTURES_PRESET, apply_scalping_calibration
from backend.storage.models import SettingsProfile


def test_liquidation_price_3x_long():
    liq = _liquidation_price("long", 100.0, 3.0)
    assert abs(liq - 100.0 * (1 - 1 / 3)) < 1e-6


def test_scalping_loop_interval():
    params = {"scalping_loop_seconds": 20}
    assert TradingEngine._effective_loop_interval("scalping", params, 60) == 20
    assert TradingEngine._effective_loop_interval("trend", params, 60) == 60


def test_scalping_preset_sets_strategy():
    p = SettingsProfile(id=1)
    apply_scalping_calibration(p)
    assert p.strategy == "scalping"
    assert p.scalping_timeframe == "5m"
    assert p.scalping_loop_seconds == 15
    assert p.use_exchange_stops is True
    assert SCALPING_FUTURES_PRESET["atr_stop_mult"] == 1.2


def test_meta_train_test_split_logic():
    """Holdout split produces test set when enough samples."""
    from backend.ml.meta_model import _train_logreg, MIN_TRAIN_SAMPLES

    n = max(MIN_TRAIN_SAMPLES + 10, 50)
    X = np.random.randn(n, 5)
    y = (X[:, 0] > 0).astype(float)
    split = max(1, int(n * 0.8))
    X_train, y_train = X[:split], y[:split]
    X_test, y_test = X[split:], y[split:]
    w, b, mean, std = _train_logreg(X_train, y_train)
    assert len(w) == 5
    assert len(y_test) >= 5
