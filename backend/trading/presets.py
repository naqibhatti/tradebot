"""Named calibration preset save/load."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.storage.models import CalibrationPreset, SettingsProfile
from backend.trading.calibration import LIVE_FUTURES_PRESET, LIVE_SPOT_PRESET

# Fields stored in a preset (subset of SettingsProfile).
PRESET_FIELDS = (
    "strategy", "signal_threshold", "max_trades_per_day", "min_interval_minutes",
    "risk_per_trade_pct", "max_position_pct", "stop_loss_pct", "take_profit_pct",
    "max_concurrent_positions", "daily_max_drawdown_pct", "ta_weight", "sentiment_weight",
    "use_regime_filter", "use_atr_exits", "atr_stop_mult", "atr_target_mult",
    "use_trailing_stop", "trailing_atr_mult", "use_signal_reversal_exit", "use_exchange_stops",
    "scalping_timeframe", "scalping_loop_seconds", "scalping_max_hold_minutes",
    "breakeven_at_r", "use_partial_tp",
    "partial_tp_pct", "max_hold_hours", "use_maker_orders", "use_vol_target",
    "vol_target_pct", "use_kelly", "kelly_fraction", "use_correlation_cap",
    "use_meta_filter", "meta_threshold", "use_mtf", "higher_timeframe", "use_funding_filter",
    "max_consecutive_losses", "loss_streak_cooldown_minutes", "max_spread_bps",
    "net_exposure_limit_pct", "use_onchain",
)


def profile_to_preset_dict(profile: SettingsProfile) -> Dict[str, Any]:
    return {k: getattr(profile, k) for k in PRESET_FIELDS if hasattr(profile, k)}


def apply_preset_to_profile(profile: SettingsProfile, data: Dict[str, Any]) -> None:
    for key, value in data.items():
        if hasattr(profile, key):
            setattr(profile, key, value)


def list_presets(db: Session) -> List[dict]:
    rows = db.scalars(select(CalibrationPreset).order_by(CalibrationPreset.name)).all()
    return [r.as_dict() for r in rows]


def save_preset(db: Session, name: str, profile: SettingsProfile) -> dict:
    data = profile_to_preset_dict(profile)
    existing = db.scalars(
        select(CalibrationPreset).where(CalibrationPreset.name == name)
    ).first()
    if existing:
        existing.settings_json = json.dumps(data)
        db.flush()
        return existing.as_dict()
    row = CalibrationPreset(name=name, settings_json=json.dumps(data))
    db.add(row)
    db.flush()
    return row.as_dict()


def load_preset(db: Session, name: str, profile: SettingsProfile) -> dict:
    row = db.scalars(select(CalibrationPreset).where(CalibrationPreset.name == name)).first()
    if not row:
        raise KeyError(name)
    apply_preset_to_profile(profile, json.loads(row.settings_json or "{}"))
    db.flush()
    return profile.as_dict()


def delete_preset(db: Session, name: str) -> bool:
    row = db.scalars(select(CalibrationPreset).where(CalibrationPreset.name == name)).first()
    if not row:
        return False
    db.delete(row)
    return True


def seed_default_presets(db: Session) -> None:
    """Insert built-in presets if the table is empty."""
    if db.scalars(select(CalibrationPreset).limit(1)).first():
        return
    builtins = {
        "Live Spot (conservative)": LIVE_SPOT_PRESET,
        "Live Futures (conservative)": LIVE_FUTURES_PRESET,
        "Demo Aggressive": {
            "strategy": "ensemble",
            "signal_threshold": 55.0,
            "max_trades_per_day": 15,
            "min_interval_minutes": 15,
            "risk_per_trade_pct": 2.5,
            "max_position_pct": 30.0,
            "use_kelly": False,
            "use_meta_filter": False,
        },
    }
    for name, data in builtins.items():
        db.add(CalibrationPreset(name=name, settings_json=json.dumps(data)))
