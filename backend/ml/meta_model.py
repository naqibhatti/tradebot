"""Meta-labeling model: a self-contained logistic regression (numpy only).

Avoids heavy ML dependencies (scikit-learn / xgboost) so PyInstaller packaging
stays clean. Trains on triple-barrier outcomes of a primary strategy's signals
and predicts P(signal succeeds); the engine only trades when P >= threshold and
can scale size by P.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.analysis.labeling import triple_barrier_labels
from backend.config import DATA_DIR

FEATURES = [
    "rsi", "macd_hist", "adx", "atr_pct", "bb_pos",
    "ema_gap", "ret_1", "ret_5", "vol_ratio", "stoch_k",
]

_MODEL_PATH = DATA_DIR / "meta_model.json"
_MODELS_DIR = DATA_DIR / "meta_models"

HISTORY_PERIODS: Dict[str, Dict] = {
    "30d": {"label": "30 days", "days": 30},
    "90d": {"label": "90 days", "days": 90},
    "180d": {"label": "6 months", "days": 180},
    "365d": {"label": "1 year", "days": 365},
    "730d": {"label": "2 years", "days": 730},
}

_TF_HOURS = {
    "1m": 1 / 60, "3m": 3 / 60, "5m": 5 / 60, "15m": 15 / 60, "30m": 0.5,
    "1h": 1, "2h": 2, "4h": 4, "6h": 6, "8h": 8, "12h": 12, "1d": 24, "1w": 168,
}

MIN_TRAIN_SAMPLES = 20
MIN_SIGNAL_BARS = 5


def period_to_bars(period: str, timeframe: str) -> int:
    """Map a history period key + candle timeframe to an approximate bar count."""
    meta = HISTORY_PERIODS.get(period) or HISTORY_PERIODS["90d"]
    hours = float(_TF_HOURS.get(timeframe, 1.0))
    bars = int(meta["days"] * 24.0 / hours) + 20
    return max(200, min(bars, 5000))


def training_threshold_candidates(strategy_name: str, threshold: float) -> List[float]:
    """Confidence cutoffs to try (strict -> relaxed) when building training labels."""
    base = float(threshold)
    steps = [base, base * 0.85, base * 0.7, base * 0.55, 40.0, 30.0, 20.0, 10.0]
    if strategy_name == "trend":
        steps.append(5.0)
    floor = 5.0 if strategy_name == "trend" else 10.0
    out: List[float] = []
    for raw in steps:
        t = max(floor, min(100.0, float(raw)))
        if t not in out:
            out.append(t)
    return out


def label_vertical_bars(timeframe: str, strategy_name: str, params: Dict) -> int:
    """Hold horizon for triple-barrier labels, scaled to candle size."""
    base = int(params.get("label_horizon", 24))
    hours = float(_TF_HOURS.get(timeframe, 1.0))
    hold = max(base, int(24 / hours))
    if strategy_name == "trend":
        hold = max(hold, int(48 / hours))
    return min(hold, 200)


def sides_from_signal(sig: pd.Series, threshold: float) -> pd.Series:
    return np.sign(sig.where(sig.abs() * 100.0 >= threshold, 0.0))


def _labeled_rows_for_threshold(
    df: pd.DataFrame,
    sig: pd.Series,
    threshold: float,
    pt: float,
    sl: float,
    vertical_bars: int,
) -> tuple[List[List[float]], List[int], int, int]:
    sides = sides_from_signal(sig, threshold)
    n_signals = int((sides != 0).sum())
    if n_signals < MIN_SIGNAL_BARS:
        return [], [], n_signals, 0
    labeled = triple_barrier_labels(df, sides, pt_mult=pt, sl_mult=sl, vertical_bars=vertical_bars)
    feats = build_features(df)
    mask = labeled["event"].to_numpy()
    return feats.to_numpy()[mask].tolist(), labeled["label"].to_numpy()[mask].tolist(), n_signals, int(mask.sum())


def _best_labeled_rows(
    df: pd.DataFrame,
    sig: pd.Series,
    thresholds: List[float],
    pt: float,
    sl: float,
    vertical_bars: int,
) -> tuple[List[List[float]], List[int], float, int]:
    """Pick labeled rows, relaxing the confidence cutoff until enough events exist."""
    best_x: List[List[float]] = []
    best_y: List[int] = []
    best_thr = thresholds[0]
    best_events = 0
    for thr in thresholds:
        xs, ys, _n_sig, n_events = _labeled_rows_for_threshold(df, sig, thr, pt, sl, vertical_bars)
        if n_events > best_events:
            best_x, best_y, best_thr, best_events = xs, ys, thr, n_events
        if n_events >= MIN_TRAIN_SAMPLES:
            return xs, ys, thr, n_events
    return best_x, best_y, best_thr, best_events


def _symbol_key(symbol: str) -> str:
    return symbol.replace("/", "_").upper()


def model_path_for_symbol(symbol: Optional[str] = None) -> Path:
    if symbol:
        _MODELS_DIR.mkdir(parents=True, exist_ok=True)
        return _MODELS_DIR / f"{_symbol_key(symbol)}.json"
    return _MODEL_PATH


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Engineered features aligned to df.index (used for train + inference)."""
    close = df["close"]
    high, low, volume = df["high"], df["low"], df["volume"]

    rsi = ind.rsi(close) / 100.0 - 0.5
    _, _, hist = ind.macd(close)
    macd_hist = np.tanh(hist / (close * 0.01 + 1e-9))
    adx, _, _ = ind.adx(high, low, close)
    adx_n = adx / 50.0
    atr = ind.atr(high, low, close)
    atr_pct = atr / close.replace(0, np.nan)
    upper, mid, lower = ind.bollinger_bands(close)
    band = (upper - lower).replace(0, np.nan)
    bb_pos = (close - mid) / (band / 2.0)
    ema_gap = (ind.ema(close, 12) - ind.ema(close, 26)) / ind.ema(close, 26).replace(0, np.nan)
    ret_1 = close.pct_change(1)
    ret_5 = close.pct_change(5)
    vol_ratio = volume / ind.sma(volume, 20).replace(0, np.nan) - 1.0
    k, _ = ind.stochastic(high, low, close)
    stoch_k = k / 100.0 - 0.5

    out = pd.DataFrame({
        "rsi": rsi, "macd_hist": macd_hist, "adx": adx_n, "atr_pct": atr_pct,
        "bb_pos": bb_pos, "ema_gap": ema_gap, "ret_1": ret_1, "ret_5": ret_5,
        "vol_ratio": vol_ratio, "stoch_k": stoch_k,
    }, index=df.index)
    return out.replace([np.inf, -np.inf], np.nan).fillna(0.0)


def latest_features(df: pd.DataFrame) -> Dict[str, float]:
    feats = build_features(df)
    if feats.empty:
        return {f: 0.0 for f in FEATURES}
    row = feats.iloc[-1]
    return {f: float(row.get(f, 0.0)) for f in FEATURES}


@dataclass
class MetaModel:
    weights: List[float] = field(default_factory=list)
    bias: float = 0.0
    means: List[float] = field(default_factory=list)
    stds: List[float] = field(default_factory=list)
    features: List[str] = field(default_factory=lambda: list(FEATURES))
    info: Dict = field(default_factory=dict)

    @property
    def is_trained(self) -> bool:
        return bool(self.weights)

    def predict_proba(self, feat: Dict[str, float]) -> float:
        if not self.is_trained:
            return 0.5
        x = np.array([feat.get(f, 0.0) for f in self.features], dtype=float)
        mean = np.array(self.means, dtype=float)
        std = np.array(self.stds, dtype=float)
        std = np.where(std == 0, 1.0, std)
        xn = (x - mean) / std
        z = float(np.dot(xn, np.array(self.weights, dtype=float)) + self.bias)
        return float(1.0 / (1.0 + np.exp(-z)))

    def save(self, path: Optional[Path] = None) -> None:
        path = path or _MODEL_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "weights": self.weights, "bias": self.bias, "means": self.means,
            "stds": self.stds, "features": self.features, "info": self.info,
        }, indent=2))

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "MetaModel":
        path = path or _MODEL_PATH
        if not path.exists():
            return cls()
        try:
            d = json.loads(path.read_text())
            return cls(
                weights=d.get("weights", []), bias=d.get("bias", 0.0),
                means=d.get("means", []), stds=d.get("stds", []),
                features=d.get("features", list(FEATURES)), info=d.get("info", {}),
            )
        except Exception:  # noqa: BLE001
            return cls()


def _train_logreg(X: np.ndarray, y: np.ndarray, epochs: int = 400, lr: float = 0.1):
    """Standardize + gradient-descent logistic regression. Returns (w, b, mean, std)."""
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std = np.where(std == 0, 1.0, std)
    Xn = (X - mean) / std
    n, d = Xn.shape
    w = np.zeros(d)
    b = 0.0
    # class balance weighting
    pos = max(1, int(y.sum()))
    neg = max(1, int(len(y) - y.sum()))
    w_pos = len(y) / (2.0 * pos)
    w_neg = len(y) / (2.0 * neg)
    sample_w = np.where(y == 1, w_pos, w_neg)
    for _ in range(epochs):
        z = Xn.dot(w) + b
        p = 1.0 / (1.0 + np.exp(-z))
        grad = (p - y) * sample_w
        gw = Xn.T.dot(grad) / n + 0.001 * w  # small L2
        gb = grad.mean()
        w -= lr * gw
        b -= lr * gb
    return w, b, mean, std


def train_meta_model(
    market,
    symbols: List[str],
    strategy_name: str,
    params: Dict,
    timeframe: str = "1h",
    limit: int = 1000,
    *,
    period: Optional[str] = None,
    save_symbol: Optional[str] = None,
) -> Dict:
    """Fetch history, label with triple-barrier, train, and persist the model."""
    from backend.strategies.base import get_strategy

    strategy = get_strategy(strategy_name)
    threshold = float(params.get("signal_threshold", 60.0))
    allow_short = bool(params.get("market_type") == "futures")
    pt = float(params.get("atr_target_mult", 3.0))
    sl = float(params.get("atr_stop_mult", 2.0))
    bars = period_to_bars(period, timeframe) if period else limit
    vertical_bars = label_vertical_bars(timeframe, strategy_name, params)
    thresholds = training_threshold_candidates(strategy_name, threshold)

    X_rows: List[List[float]] = []
    y_rows: List[int] = []
    used_symbols: List[str] = []
    train_threshold_used = threshold
    fetch_errors: List[str] = []
    max_single_events = 0

    for sym in symbols:
        try:
            if period:
                df = market.fetch_ohlcv_history(sym, timeframe, bars=bars)
            else:
                df = market.fetch_ohlcv(sym, timeframe, limit=limit)
        except Exception as exc:  # noqa: BLE001
            fetch_errors.append(f"{sym}: {exc}")
            continue
        if len(df) < 100:
            fetch_errors.append(f"{sym}: only {len(df)} bars")
            continue
        sig = strategy.signal_series(df, allow_short=allow_short)
        xs, ys, used_thr, n_events = _best_labeled_rows(
            df, sig, thresholds, pt, sl, vertical_bars,
        )
        max_single_events = max(max_single_events, n_events)
        if n_events < MIN_SIGNAL_BARS:
            continue
        X_rows.extend(xs)
        y_rows.extend(ys)
        used_symbols.append(sym)
        train_threshold_used = used_thr

    if len(y_rows) < MIN_TRAIN_SAMPLES:
        hints = [
            f"Not enough labeled events to train ({len(y_rows)}; need {MIN_TRAIN_SAMPLES}).",
            "Try 90 days or longer history, a lower calibration signal threshold, or futures mode for short trends.",
        ]
        if max_single_events:
            hints.append(f"Best single-symbol count: {max_single_events}.")
        if fetch_errors:
            hints.append("Data: " + "; ".join(fetch_errors[:3]))
        return {"ok": False, "error": " ".join(hints)}

    X = np.array(X_rows, dtype=float)
    y = np.array(y_rows, dtype=float)

    # Hold out last 20% for out-of-sample metrics (chronological order preserved).
    split = max(1, int(len(y) * 0.8))
    if len(y) - split < 5:
        split = len(y)
    X_train, y_train = X[:split], y[:split]
    X_test, y_test = X[split:], y[split:]

    w, b, mean, std = _train_logreg(X_train, y_train)

    def _accuracy(Xs: np.ndarray, ys: np.ndarray) -> float:
        if len(ys) == 0:
            return 0.0
        Xn = (Xs - mean) / np.where(std == 0, 1.0, std)
        p = 1.0 / (1.0 + np.exp(-(Xn.dot(w) + b)))
        pred = (p >= 0.5).astype(float)
        return float((pred == ys).mean())

    train_acc = _accuracy(X_train, y_train)
    test_acc = _accuracy(X_test, y_test) if len(y_test) else train_acc
    base_rate = float(y_train.mean())

    period_meta = HISTORY_PERIODS.get(period or "", {})
    info = {
        "strategy": strategy_name,
        "timeframe": timeframe,
        "symbols": used_symbols,
        "symbol": save_symbol or (used_symbols[0] if len(used_symbols) == 1 else None),
        "period": period,
        "period_label": period_meta.get("label"),
        "bars": bars if period else limit,
        "n_samples": len(y_rows),
        "train_threshold": round(train_threshold_used, 1),
        "calibration_threshold": round(threshold, 1),
        "relaxed_threshold": train_threshold_used < threshold,
        "base_win_rate": round(base_rate, 3),
        "train_accuracy": round(train_acc, 3),
        "test_accuracy": round(test_acc, 3),
        "holdout_samples": len(y_test),
    }

    model = MetaModel(
        weights=w.tolist(), bias=float(b), means=mean.tolist(), stds=std.tolist(),
        features=list(FEATURES),
        info=info,
    )
    out_path = model_path_for_symbol(save_symbol)
    model.save(out_path)
    return {"ok": True, **info, "model_path": str(out_path)}


def load_meta_model(symbol: Optional[str] = None) -> MetaModel:
    if symbol:
        sym_path = model_path_for_symbol(symbol)
        if sym_path.exists():
            return MetaModel.load(sym_path)
    return MetaModel.load(_MODEL_PATH)


def list_meta_models() -> List[Dict]:
    out: List[Dict] = []
    global_m = MetaModel.load(_MODEL_PATH)
    if global_m.is_trained:
        out.append({
            "symbol": None,
            "scope": "global",
            **global_m.info,
        })
    if _MODELS_DIR.exists():
        for path in sorted(_MODELS_DIR.glob("*.json")):
            m = MetaModel.load(path)
            if not m.is_trained:
                continue
            sym = m.info.get("symbol") or path.stem.replace("_", "/")
            out.append({"symbol": sym, "scope": "symbol", **m.info})
    return out
