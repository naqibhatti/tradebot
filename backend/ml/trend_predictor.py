"""Next-bar price distribution + direction predictors (numpy MLP)."""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind
from backend.config import DATA_DIR
from backend.data.history_cache import fetch_history_days, load_cached, meta_path
from backend.ml.mlp_numpy import MLPModel

DEFAULT_SYMBOL = "BTC/USDT"
DEFAULT_TIMEFRAME = "1m"
DEFAULT_DAYS = 1095
ALLOWED_TIMEFRAMES = ("1m", "3m", "5m", "15m", "30m", "1h", "4h")
SEQUENCE_LEN = 48
FEATURES_PER_BAR = 12
MODELS_DIR = DATA_DIR / "trend_models"
LEGACY_MODEL_PATH = DATA_DIR / "trend_predictor_btc_1m.json"

PRICE_BIN_COUNT = 41
PRICE_BIN_STEP_BPS = 1.0
PRICE_BIN_HALF_WIDTH_BPS = 20.0
FLAT_BIN_IDX = int(round(PRICE_BIN_HALF_WIDTH_BPS / PRICE_BIN_STEP_BPS))
MODEL_TYPE = "price_distribution"
DIRECTION_MODEL_SUFFIX = "_dir"
DIRECTION_CONFIDENCE = 0.55

FEATURE_NAMES = [
    "ret_1", "ret_3", "ret_5", "body", "upper_wick", "lower_wick",
    "rsi", "macd", "atr_pct", "bb_pos", "vol_ratio", "hour_sin",
]

_TF_MINUTES = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240,
}


@dataclass
class TrainJobState:
    status: str = "idle"
    progress_pct: float = 0.0
    phase: str = ""
    message: str = ""
    symbol: str = ""
    timeframe: str = ""
    days: int = 0
    result: Dict = field(default_factory=dict)
    error: str = ""


_train_lock = threading.Lock()
_train_state = TrainJobState()
_BIN_CENTERS = None


def _centers() -> np.ndarray:
    global _BIN_CENTERS  # noqa: PLW0603
    if _BIN_CENTERS is None:
        _BIN_CENTERS = bin_centers()
    return _BIN_CENTERS


def price_bin_spec() -> Dict:
    return {
        "count": PRICE_BIN_COUNT,
        "step_bps": PRICE_BIN_STEP_BPS,
        "half_width_bps": PRICE_BIN_HALF_WIDTH_BPS,
        "flat_bin_idx": FLAT_BIN_IDX,
    }


def return_to_bin(ret: float) -> int:
    bps = ret * 10000.0
    idx = int(round((bps + PRICE_BIN_HALF_WIDTH_BPS) / PRICE_BIN_STEP_BPS))
    return int(max(0, min(PRICE_BIN_COUNT - 1, idx)))


def bin_to_return(bin_idx: int) -> float:
    bps = -PRICE_BIN_HALF_WIDTH_BPS + bin_idx * PRICE_BIN_STEP_BPS
    return bps / 10000.0


def bin_centers() -> np.ndarray:
    return np.array([bin_to_return(i) for i in range(PRICE_BIN_COUNT)], dtype=float)


def prob_up_from_distribution(probs: np.ndarray) -> float:
    """P(next return > 0) by summing bins above zero."""
    p = np.asarray(probs, dtype=float)
    p = p / (p.sum() + 1e-12)
    centers = _centers()
    up = centers > 0
    if not np.any(up):
        return 0.5
    return float(p[up].sum())


def is_price_distribution_model(model: MLPModel) -> bool:
    info = model.info or {}
    if info.get("model_type") == MODEL_TYPE:
        return True
    return model.num_classes == PRICE_BIN_COUNT


def normalize_timeframe(timeframe: str) -> str:
    tf = (timeframe or DEFAULT_TIMEFRAME).strip().lower()
    if tf not in ALLOWED_TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe {timeframe!r}; use one of {', '.join(ALLOWED_TIMEFRAMES)}")
    return tf


def bars_per_day(timeframe: str) -> float:
    return (24 * 60) / _TF_MINUTES[normalize_timeframe(timeframe)]


def max_bars_for_days(days: int, timeframe: str) -> int:
    return min(int(days * bars_per_day(timeframe)), 500_000)


def model_path(symbol: str, timeframe: str, days: int) -> Path:
    sym = symbol.replace("/", "_").upper()
    tf = normalize_timeframe(timeframe)
    return MODELS_DIR / f"{sym}_{tf}_{int(days)}d.json"


def direction_model_path(symbol: str, timeframe: str, days: int) -> Path:
    return model_path(symbol, timeframe, days).with_name(
        model_path(symbol, timeframe, days).stem + f"{DIRECTION_MODEL_SUFFIX}.json"
    )


def list_trained_models() -> List[Dict]:
    if not MODELS_DIR.exists():
        return []

    models: List[Dict] = []
    pattern = re.compile(r"^(.+)_(1m|3m|5m|15m|30m|1h|4h)_(\d+)d\.json$", re.I)
    for path in sorted(MODELS_DIR.glob("*.json")):
        if path.stem.endswith(DIRECTION_MODEL_SUFFIX):
            continue
        match = pattern.match(path.name)
        if not match:
            continue
        sym_key, tf, days_s = match.groups()
        info: Dict = {
            "symbol": sym_key.replace("_", "/"),
            "timeframe": tf.lower(),
            "days": int(days_s),
            "path": str(path),
        }
        try:
            data = json.loads(path.read_text())
            info["trained"] = bool(data.get("weights"))
            info["info"] = data.get("info") or {}
            info["model_type"] = info["info"].get("model_type", "legacy")
            info["has_direction_model"] = direction_model_path(
                info["symbol"], info["timeframe"], info["days"]
            ).exists()
        except Exception:  # noqa: BLE001
            info["trained"] = False
        models.append(info)
    return models


def get_train_state() -> Dict:
    with _train_lock:
        return {
            "status": _train_state.status,
            "progress_pct": _train_state.progress_pct,
            "phase": _train_state.phase,
            "message": _train_state.message,
            "symbol": _train_state.symbol,
            "timeframe": _train_state.timeframe,
            "days": _train_state.days,
            "result": dict(_train_state.result),
            "error": _train_state.error,
        }


def _set_state(**kwargs) -> None:
    with _train_lock:
        for k, v in kwargs.items():
            setattr(_train_state, k, v)


def build_bar_features(df: pd.DataFrame) -> pd.DataFrame:
    close = df["close"]
    open_ = df["open"]
    high = df["high"]
    low = df["low"]
    volume = df["volume"]

    ret_1 = close.pct_change(1).clip(-0.05, 0.05)
    ret_3 = close.pct_change(3).clip(-0.08, 0.08)
    ret_5 = close.pct_change(5).clip(-0.12, 0.12)
    body = ((close - open_) / close.replace(0, np.nan)).clip(-0.03, 0.03)
    upper_wick = ((high - np.maximum(open_, close)) / close.replace(0, np.nan)).clip(0, 0.03)
    lower_wick = ((np.minimum(open_, close) - low) / close.replace(0, np.nan)).clip(0, 0.03)
    rsi = (ind.rsi(close) / 100.0 - 0.5).clip(-0.5, 0.5)
    _, _, hist = ind.macd(close)
    macd = np.tanh(hist / (close * 0.002 + 1e-9)).clip(-1, 1)
    atr = ind.atr(high, low, close)
    atr_pct = (atr / close.replace(0, np.nan)).clip(0, 0.05)
    upper, mid, lower = ind.bollinger_bands(close)
    band = (upper - lower).replace(0, np.nan)
    bb_pos = ((close - mid) / (band / 2.0)).clip(-1.5, 1.5)
    vol_ratio = (volume / ind.sma(volume, 20).replace(0, np.nan) - 1.0).clip(-2, 4)
    hour = df.index.hour + df.index.minute / 60.0
    hour_sin = np.sin(2 * np.pi * hour / 24.0)

    out = pd.DataFrame(
        {
            "ret_1": ret_1, "ret_3": ret_3, "ret_5": ret_5,
            "body": body, "upper_wick": upper_wick, "lower_wick": lower_wick,
            "rsi": rsi, "macd": macd, "atr_pct": atr_pct,
            "bb_pos": bb_pos, "vol_ratio": vol_ratio, "hour_sin": hour_sin,
        },
        index=df.index,
    )
    return out.replace([np.inf, -np.inf], np.nan).fillna(0.0)


def _build_sequences(
    feats: pd.DataFrame,
    close: pd.Series,
    *,
    stride: int = 1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    arr = feats.to_numpy(dtype=np.float32)
    closes = close.to_numpy(dtype=float)
    n = len(arr)
    seq = SEQUENCE_LEN
    if n <= seq + 1:
        empty_i = np.empty(0, dtype=int)
        return (
            np.empty((0, seq * FEATURES_PER_BAR)),
            np.empty(0, dtype=int),
            np.empty(0, dtype=int),
            empty_i,
        )

    xs: List[np.ndarray] = []
    ys: List[int] = []
    ys_dir: List[int] = []
    ref_idx: List[int] = []
    for i in range(seq, n - 1, stride):
        window = arr[i - seq : i].reshape(-1)
        nxt_ret = (closes[i + 1] - closes[i]) / max(closes[i], 1e-9)
        xs.append(window)
        ys.append(return_to_bin(float(nxt_ret)))
        ys_dir.append(1 if closes[i + 1] > closes[i] else 0)
        ref_idx.append(i)
    return (
        np.array(xs, dtype=float),
        np.array(ys, dtype=int),
        np.array(ys_dir, dtype=int),
        np.array(ref_idx, dtype=int),
    )


def decode_price_distribution(probs: np.ndarray, ref_close: float) -> Dict:
    centers = _centers()
    prices = ref_close * (1.0 + centers)
    p = np.asarray(probs, dtype=float)
    p = p / (p.sum() + 1e-12)

    mode_idx = int(np.argmax(p))
    likely_price = float(prices[mode_idx])
    expected_price = float(np.sum(prices * p))
    peak_prob = float(p[mode_idx])
    prob_up = prob_up_from_distribution(p)
    expected_ret = float(np.sum(centers * p))
    likely_ret = float(centers[mode_idx])

    cdf = np.cumsum(p)

    def _price_at_quantile(q: float) -> float:
        idx = int(np.searchsorted(cdf, q, side="left"))
        idx = max(0, min(PRICE_BIN_COUNT - 1, idx))
        return float(prices[idx])

    price_low = _price_at_quantile(0.10)
    price_high = _price_at_quantile(0.90)

    top_idx = np.argsort(p)[::-1][:5]
    top_bins = [
        {
            "return_pct": round(float(centers[i] * 100), 4),
            "prob": round(float(p[i]), 4),
        }
        for i in top_idx
    ]

    return {
        "likely_price": round(likely_price, 2),
        "expected_price": round(expected_price, 2),
        "peak_prob": round(peak_prob, 4),
        "prob_up": round(prob_up, 4),
        "prob_down": round(1.0 - prob_up, 4),
        "likely_return_pct": round(likely_ret * 100, 4),
        "expected_return_pct": round(expected_ret * 100, 4),
        "price_low": round(price_low, 2),
        "price_high": round(price_high, 2),
        "current_close": round(float(ref_close), 2),
        "top_bins": top_bins,
    }


def _direction_from_prob_up(prob_up: float) -> str:
    return "up" if prob_up >= 0.5 else "down"


def _is_confident_prob_up(prob_up: float) -> bool:
    return prob_up >= DIRECTION_CONFIDENCE or prob_up <= (1.0 - DIRECTION_CONFIDENCE)


def _is_confident_binary(prob_up: float) -> bool:
    return abs(prob_up - 0.5) >= (DIRECTION_CONFIDENCE - 0.5)


def _pct_return(from_price: float, to_price: float) -> float:
    return (to_price / max(from_price, 1e-9) - 1.0) * 100.0


def _evaluate_holdout(
    X: np.ndarray,
    y_bins: np.ndarray,
    y_dir: np.ndarray,
    ref_idx: np.ndarray,
    closes: np.ndarray,
    price_model: MLPModel,
    direction_model: MLPModel,
) -> Dict:
    if len(X) == 0:
        return {}

    price_probs = price_model.predict_proba(X)
    dir_prob_up = direction_model.predict_proba_up(X) if direction_model.is_trained else np.full(len(X), 0.5)

    mode_hits = 0
    mode_dir_hits = 0
    prob_up_hits = 0
    prob_up_conf_hits = 0
    prob_up_conf_n = 0
    binary_hits = 0
    binary_conf_hits = 0
    binary_conf_n = 0
    abs_err_pct: List[float] = []
    abs_err_bps: List[float] = []

    for i in range(len(X)):
        ref_close = float(closes[ref_idx[i]])
        actual_next = float(closes[ref_idx[i] + 1])
        actual_up = actual_next > ref_close

        decoded = decode_price_distribution(price_probs[i], ref_close)
        mode_hits += int(np.argmax(price_probs[i]) == y_bins[i])

        pred_mode_up = decoded["likely_price"] > ref_close
        mode_dir_hits += int(pred_mode_up == actual_up)

        p_up = decoded["prob_up"]
        pred_prob_up = p_up >= 0.5
        prob_up_hits += int(pred_prob_up == actual_up)
        if _is_confident_prob_up(p_up):
            prob_up_conf_n += 1
            prob_up_conf_hits += int(pred_prob_up == actual_up)

        p_bin = float(dir_prob_up[i])
        pred_bin_up = p_bin >= 0.5
        binary_hits += int(pred_bin_up == actual_up)
        if _is_confident_binary(p_bin):
            binary_conf_n += 1
            binary_conf_hits += int(pred_bin_up == actual_up)

        err_pct = decoded["likely_return_pct"] - _pct_return(ref_close, actual_next)
        abs_err_pct.append(abs(err_pct))
        abs_err_bps.append(abs(err_pct * 100.0))

    n = len(X)
    return {
        "holdout_samples": n,
        "holdout_bin_top1": round(mode_hits / n, 4),
        "holdout_direction_mode": round(mode_dir_hits / n, 4),
        "holdout_direction_prob_up": round(prob_up_hits / n, 4),
        "holdout_direction_prob_up_confident": round(
            prob_up_conf_hits / prob_up_conf_n, 4
        ) if prob_up_conf_n else None,
        "holdout_direction_prob_up_confident_n": prob_up_conf_n,
        "holdout_direction_binary": round(binary_hits / n, 4),
        "holdout_direction_binary_confident": round(
            binary_conf_hits / binary_conf_n, 4
        ) if binary_conf_n else None,
        "holdout_direction_binary_confident_n": binary_conf_n,
        "holdout_mean_abs_error_pct": round(float(np.mean(abs_err_pct)), 4),
        "holdout_mean_abs_error_bps": round(float(np.mean(abs_err_bps)), 2),
        "holdout_rmse_pct": round(float(np.sqrt(np.mean(np.array(abs_err_pct) ** 2))), 4),
        "base_rate_up": round(float(y_dir.mean()), 4),
        "direction_confidence_threshold": DIRECTION_CONFIDENCE,
    }


def load_model(
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    days: int = DEFAULT_DAYS,
) -> MLPModel:
    path = model_path(symbol, timeframe, days)
    if not path.exists():
        if (
            symbol.upper() == DEFAULT_SYMBOL
            and normalize_timeframe(timeframe) == DEFAULT_TIMEFRAME
            and int(days) == DEFAULT_DAYS
            and LEGACY_MODEL_PATH.exists()
        ):
            path = LEGACY_MODEL_PATH
        else:
            return MLPModel()
    try:
        return MLPModel.from_dict(json.loads(path.read_text()))
    except Exception:  # noqa: BLE001
        return MLPModel()


def load_direction_model(
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    days: int = DEFAULT_DAYS,
) -> MLPModel:
    path = direction_model_path(symbol, timeframe, days)
    if not path.exists():
        return MLPModel()
    try:
        return MLPModel.from_dict(json.loads(path.read_text()))
    except Exception:  # noqa: BLE001
        return MLPModel()


def save_model(model: MLPModel, symbol: str, timeframe: str, days: int) -> Path:
    path = model_path(symbol, timeframe, days)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(model.save_dict(), indent=2))
    return path


def save_direction_model(model: MLPModel, symbol: str, timeframe: str, days: int) -> Path:
    path = direction_model_path(symbol, timeframe, days)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(model.save_dict(), indent=2))
    return path


def train_trend_predictor(
    market,
    *,
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    days: int = DEFAULT_DAYS,
    max_train_samples: int = 120_000,
    progress: Optional[Callable[[dict], None]] = None,
) -> Dict:
    tf = normalize_timeframe(timeframe)
    days = int(days)
    symbol = symbol.upper()

    def _prog(p: dict) -> None:
        if progress:
            progress(p)
        _set_state(
            progress_pct=p.get("pct", 0),
            phase=p.get("phase", ""),
            message=f"{p.get('phase', '')}: {p.get('bars', '')}/{p.get('target', '')} bars",
        )

    _set_state(
        status="running", progress_pct=0, phase="init", message="Starting…",
        error="", result={}, symbol=symbol, timeframe=tf, days=days,
    )

    max_bars = max_bars_for_days(days, tf)
    min_bars = SEQUENCE_LEN + 200

    df = fetch_history_days(market, symbol, tf, days, progress=_prog, max_bars=max_bars)
    if len(df) < min_bars:
        err = f"Not enough {tf} bars ({len(df)}); need at least {min_bars}"
        _set_state(status="error", error=err)
        return {"ok": False, "error": err}

    _set_state(phase="features", message="Building features…", progress_pct=50)
    feats = build_bar_features(df)
    closes = df["close"].to_numpy(dtype=float)
    stride = max(1, (len(df) - SEQUENCE_LEN) // max_train_samples)
    X, y_bins, y_dir, ref_idx = _build_sequences(feats, df["close"], stride=stride)
    min_windows = min(2000, max(200, len(df) // 20))
    if len(y_bins) < min_windows:
        err = f"Not enough training windows ({len(y_bins)}); need at least {min_windows}"
        _set_state(status="error", error=err)
        return {"ok": False, "error": err}

    split = int(len(y_bins) * 0.85)
    X_train, X_hold = X[:split], X[split:]
    y_train, y_hold = y_bins[:split], y_bins[split:]
    y_dir_train, y_dir_hold = y_dir[:split], y_dir[split:]
    ref_hold = ref_idx[split:]

    _set_state(phase="training", message=f"Training price model ({len(y_train):,} samples)…", progress_pct=65)
    price_model = MLPModel(layer_sizes=[128, 64, PRICE_BIN_COUNT])
    price_metrics = price_model.fit(X_train, y_train, epochs=35, batch_size=1024, learning_rate=0.002)

    _set_state(phase="training", message="Training direction model…", progress_pct=80)
    direction_model = MLPModel(layer_sizes=[128, 64, 2])
    direction_metrics = direction_model.fit(
        X_train, y_dir_train.astype(float), epochs=35, batch_size=1024, learning_rate=0.002,
    )

    holdout = _evaluate_holdout(
        X_hold, y_hold, y_dir_hold, ref_hold, closes, price_model, direction_model,
    )

    info = {
        "model_type": MODEL_TYPE,
        "symbol": symbol,
        "timeframe": tf,
        "days_requested": days,
        "bars_used": len(df),
        "history_start": df.index[0].isoformat(),
        "history_end": df.index[-1].isoformat(),
        "train_samples": len(y_bins),
        "stride": stride,
        "sequence_len": SEQUENCE_LEN,
        "features_per_bar": FEATURES_PER_BAR,
        "price_bins": price_bin_spec(),
        "price_model_metrics": price_metrics,
        "direction_model_metrics": direction_metrics,
        "training_metrics": holdout,
        **holdout,
    }
    price_model.info = info
    direction_model.info = {**info, "model_role": "direction_binary"}

    price_path = save_model(price_model, symbol, tf, days)
    dir_path = save_direction_model(direction_model, symbol, tf, days)

    result = {
        "ok": True,
        "model_path": str(price_path),
        "direction_model_path": str(dir_path),
        **info,
    }
    _set_state(status="done", progress_pct=100, phase="done", message="Training complete", result=result)
    return result


def start_train_async(market, **kwargs) -> Dict:
    with _train_lock:
        if _train_state.status == "running":
            return {"ok": False, "error": "Training already in progress"}

    def _run() -> None:
        try:
            train_trend_predictor(market, **kwargs)
        except Exception as exc:  # noqa: BLE001
            _set_state(status="error", error=str(exc), message=str(exc))

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "message": "Training started"}


def predict_timeline(
    market,
    *,
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    days: int = DEFAULT_DAYS,
    limit: int = 480,
    model: Optional[MLPModel] = None,
    direction_model: Optional[MLPModel] = None,
) -> Dict:
    tf = normalize_timeframe(timeframe)
    symbol = symbol.upper()
    days = int(days)
    m = model or load_model(symbol, tf, days)
    d_m = direction_model if direction_model is not None else load_direction_model(symbol, tf, days)

    if not m.is_trained:
        return {
            "trained": False, "symbol": symbol, "timeframe": tf, "days": days,
            "error": "Model not trained yet for this symbol/timeframe/duration",
            "points": [],
        }

    if not is_price_distribution_model(m):
        return {
            "trained": False, "symbol": symbol, "timeframe": tf, "days": days,
            "error": "Saved model uses old up/down format — retrain for price distribution",
            "legacy_model": True,
            "points": [],
        }

    fetch_limit = min(1500, limit + SEQUENCE_LEN + 10)
    df = market.fetch_ohlcv(symbol, tf, limit=fetch_limit)
    if len(df) < SEQUENCE_LEN + 2:
        return {"trained": True, "error": "Insufficient live data", "points": []}

    feats = build_bar_features(df)
    arr = feats.to_numpy(dtype=np.float32)
    closes = df["close"].to_numpy(dtype=float)
    times = df.index

    start_i = max(SEQUENCE_LEN, len(df) - limit)
    windows = []
    indices = []
    for i in range(start_i, len(df)):
        windows.append(arr[i - SEQUENCE_LEN : i].reshape(-1))
        indices.append(i)

    if not windows:
        return {"trained": True, "points": []}

    X = np.array(windows, dtype=float)
    prob_matrix = m.predict_proba(X)
    dir_prob_up = d_m.predict_proba_up(X) if d_m.is_trained else np.full(len(X), 0.5)

    points: List[Dict] = []
    for idx, probs, bin_p in zip(indices, prob_matrix, dir_prob_up):
        decoded = decode_price_distribution(probs, float(closes[idx]))
        point = {
            "time": times[idx].isoformat(),
            "close": decoded["current_close"],
            "likely_price": decoded["likely_price"],
            "expected_price": decoded["expected_price"],
            "peak_prob": decoded["peak_prob"],
            "prob_up": decoded["prob_up"],
            "prob_down": decoded["prob_down"],
            "binary_prob_up": round(float(bin_p), 4),
            "likely_return_pct": decoded["likely_return_pct"],
            "expected_return_pct": decoded["expected_return_pct"],
            "price_low": decoded["price_low"],
            "price_high": decoded["price_high"],
            "top_bins": decoded["top_bins"],
            "direction_predicted": _direction_from_prob_up(decoded["prob_up"]),
            "direction_binary": _direction_from_prob_up(float(bin_p)),
            "confident_prob_up": _is_confident_prob_up(decoded["prob_up"]),
            "confident_binary": _is_confident_binary(float(bin_p)),
        }
        _attach_outcome_fields(point, idx, closes, times)
        if point.get("prediction_error_pct") is not None:
            point["error_color"] = _error_to_color_bps(abs(point["prediction_error_bps"]))
        points.append(point)

    latest = points[-1] if points else {}
    evaluation = summarize_forecast_evaluation(points)
    training_metrics = (m.info or {}).get("training_metrics") or {
        k: v for k, v in (m.info or {}).items() if k.startswith("holdout_") or k == "base_rate_up"
    }
    return {
        "trained": True,
        "model_type": MODEL_TYPE,
        "has_direction_model": d_m.is_trained,
        "symbol": symbol,
        "timeframe": tf,
        "days": days,
        "price_bins": price_bin_spec(),
        "model_info": m.info,
        "training_metrics": training_metrics,
        "evaluation": evaluation,
        "latest": latest,
        "points": points,
    }


def _attach_outcome_fields(point: Dict, idx: int, closes: np.ndarray, times) -> None:
    if idx + 1 >= len(closes):
        point.update({
            "outcome_time": None,
            "actual_next_close": None,
            "actual_return_pct": None,
            "predicted_return_pct": point.get("likely_return_pct"),
            "prediction_error_pct": None,
            "prediction_error_bps": None,
            "direction_actual": None,
            "direction_correct_prob_up": None,
            "direction_correct_binary": None,
            "direction_correct_mode": None,
        })
        return

    current = float(closes[idx])
    actual_next = float(closes[idx + 1])
    actual_ret_pct = _pct_return(current, actual_next)
    pred_ret_pct = float(point["likely_return_pct"])
    err_pct = pred_ret_pct - actual_ret_pct
    err_bps = err_pct * 100.0
    actual_up = actual_next > current

    prob_up = float(point["prob_up"])
    bin_p = float(point["binary_prob_up"])
    pred_mode_up = float(point["likely_price"]) > current

    point.update({
        "outcome_time": times[idx + 1].isoformat(),
        "actual_next_close": round(actual_next, 2),
        "actual_return_pct": round(actual_ret_pct, 4),
        "predicted_return_pct": round(pred_ret_pct, 4),
        "prediction_error_pct": round(err_pct, 4),
        "prediction_error_bps": round(err_bps, 2),
        "direction_actual": "up" if actual_up else "down",
        "direction_correct_prob_up": (prob_up >= 0.5) == actual_up,
        "direction_correct_binary": (bin_p >= 0.5) == actual_up,
        "direction_correct_mode": pred_mode_up == actual_up,
        # Legacy keys for compatibility
        "direction_predicted": point.get("direction_predicted"),
        "direction_correct": (prob_up >= 0.5) == actual_up,
    })


def summarize_forecast_evaluation(points: List[Dict]) -> Dict:
    evaluated = [p for p in points if p.get("actual_next_close") is not None]
    if not evaluated:
        return {"evaluated_points": 0}

    def _acc(key: str, subset: Optional[List[Dict]] = None) -> Optional[float]:
        rows = subset if subset is not None else evaluated
        hits = [p for p in rows if p.get(key)]
        if not rows:
            return None
        return round(sum(1 for p in rows if p.get(key)) / len(rows), 4)

    prob_conf = [p for p in evaluated if p.get("confident_prob_up")]
    bin_conf = [p for p in evaluated if p.get("confident_binary")]

    err_pct = np.array([abs(p["prediction_error_pct"]) for p in evaluated], dtype=float)
    err_bps = np.array([abs(p["prediction_error_bps"]) for p in evaluated], dtype=float)
    actual_up_rate = sum(1 for p in evaluated if p.get("direction_actual") == "up") / len(evaluated)

    return {
        "evaluated_points": len(evaluated),
        "direction_accuracy_prob_up": _acc("direction_correct_prob_up"),
        "direction_accuracy_prob_up_confident": _acc("direction_correct_prob_up", prob_conf),
        "direction_accuracy_prob_up_confident_n": len(prob_conf),
        "direction_accuracy_binary": _acc("direction_correct_binary"),
        "direction_accuracy_binary_confident": _acc("direction_correct_binary", bin_conf),
        "direction_accuracy_binary_confident_n": len(bin_conf),
        "direction_accuracy_mode": _acc("direction_correct_mode"),
        "direction_accuracy": _acc("direction_correct_prob_up"),
        "actual_up_rate": round(actual_up_rate, 4),
        "mean_abs_error_pct": round(float(np.mean(err_pct)), 4),
        "mean_abs_error_bps": round(float(np.mean(err_bps)), 2),
        "rmse_pct": round(float(np.sqrt(np.mean(err_pct ** 2))), 4),
        "direction_confidence_threshold": DIRECTION_CONFIDENCE,
    }


def _error_to_color_bps(abs_bps: float) -> str:
    t = min(1.0, abs_bps / 8.0)
    r = int(34 + t * 205)
    g = int(197 - t * 129)
    b = int(94 - t * 26)
    return f"rgb({r},{g},{b})"


def _error_to_color(error: float, ref_price: float) -> str:
    bps = abs(error / max(ref_price, 1e-9) * 10000.0)
    return _error_to_color_bps(bps)


def _peak_prob_to_color(peak_prob: float) -> str:
    p = max(0.0, min(1.0, peak_prob))
    t = min(1.0, max(0.0, (p - 0.025) / 0.075))
    r = int(239 - t * 180)
    g = int(68 + t * 127)
    b = int(68 + t * 20)
    return f"rgb({r},{g},{b})"


def _prob_to_color(prob_up: float) -> str:
    p = max(0.0, min(1.0, prob_up))
    if p >= 0.5:
        t = (p - 0.5) * 2.0
        r = int(245 - t * 200)
        g = int(158 + t * 39)
        b = int(11 + t * 20)
    else:
        t = (0.5 - p) * 2.0
        r = int(239)
        g = int(68 - t * 40)
        b = int(68 - t * 30)
    return f"rgb({r},{g},{b})"


def model_status(
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    days: int = DEFAULT_DAYS,
) -> Dict:
    tf = normalize_timeframe(timeframe)
    symbol = symbol.upper()
    days = int(days)
    m = load_model(symbol, tf, days)
    d_m = load_direction_model(symbol, tf, days)
    cache_meta = {}
    mp = meta_path(symbol, tf, days)
    if mp.exists():
        try:
            cache_meta = json.loads(mp.read_text())
        except Exception:  # noqa: BLE001
            pass
    cached = load_cached(symbol, tf, days)
    trained = m.is_trained and is_price_distribution_model(m)
    legacy = m.is_trained and not is_price_distribution_model(m)
    training_metrics = (m.info or {}).get("training_metrics") or {
        k: v for k, v in (m.info or {}).items() if k.startswith("holdout_") or k == "base_rate_up"
    }
    return {
        "symbol": symbol,
        "timeframe": tf,
        "days": days,
        "trained": trained,
        "has_direction_model": d_m.is_trained,
        "legacy_model": legacy,
        "model_type": MODEL_TYPE if trained else ("legacy" if legacy else None),
        "info": m.info,
        "training_metrics": training_metrics,
        "cache": cache_meta,
        "cache_bars": len(cached) if cached is not None else 0,
        "train_job": get_train_state(),
        "models": list_trained_models(),
        "price_bins": price_bin_spec(),
    }
