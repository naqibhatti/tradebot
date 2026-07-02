"""Recommended calibration presets for live trading.

Applied automatically when switching to Live mode (and when enabling Futures
on a live account) so real-money trading starts with conservative, research-
backed defaults rather than demo-oriented values.
"""
from __future__ import annotations

from typing import Any, Dict

from backend.storage.models import SettingsProfile

# Shared live baseline (spot or futures).
_LIVE_BASE: Dict[str, Any] = {
    "strategy": "ensemble",
    "signal_threshold": 70.0,
    "max_trades_per_day": 6,
    "min_interval_minutes": 60,
    "max_concurrent_positions": 2,
    "risk_per_trade_pct": 1.0,
    "max_position_pct": 12.0,
    "stop_loss_pct": 3.0,
    "take_profit_pct": 6.0,
    "daily_max_drawdown_pct": 10.0,
    "ta_weight": 0.75,
    "sentiment_weight": 0.25,
    "use_regime_filter": True,
    "use_atr_exits": True,
    "atr_stop_mult": 2.0,
    "atr_target_mult": 3.0,
    "use_trailing_stop": True,
    "trailing_atr_mult": 2.5,
    "use_signal_reversal_exit": True,
    "breakeven_at_r": 1.0,
    "use_partial_tp": True,
    "partial_tp_pct": 50.0,
    "max_hold_hours": 48.0,
    "use_maker_orders": True,
    "use_vol_target": False,
    "vol_target_pct": 2.0,
    "use_kelly": False,
    "kelly_fraction": 0.25,
    "use_correlation_cap": True,
    "use_meta_filter": False,
    "meta_threshold": 0.55,
    "use_mtf": True,
    "higher_timeframe": "4h",
    "use_funding_filter": False,
}

LIVE_SPOT_PRESET: Dict[str, Any] = {
    **_LIVE_BASE,
    "market_type": "spot",
    "leverage": 1.0,
}

LIVE_FUTURES_PRESET: Dict[str, Any] = {
    **_LIVE_BASE,
    "market_type": "futures",
    "leverage": 2.0,
    "use_funding_filter": True,
}

SCALPING_FUTURES_PRESET: Dict[str, Any] = {
    "strategy": "scalping",
    "market_type": "futures",
    "leverage": 3.0,
    "signal_threshold": 45.0,
    "max_trades_per_day": 30,
    "min_interval_minutes": 0,
    "max_concurrent_positions": 2,
    "risk_per_trade_pct": 2.5,
    "max_position_pct": 20.0,
    "stop_loss_pct": 1.5,
    "take_profit_pct": 2.5,
    "daily_max_drawdown_pct": 15.0,
    "use_regime_filter": True,
    "use_atr_exits": True,
    "atr_stop_mult": 1.2,
    "atr_target_mult": 1.8,
    "use_trailing_stop": True,
    "trailing_atr_mult": 1.5,
    "use_signal_reversal_exit": True,
    "breakeven_at_r": 0.8,
    "use_partial_tp": True,
    "partial_tp_pct": 60.0,
    "max_hold_hours": 0.0,
    "use_maker_orders": True,
    "use_mtf": False,
    "use_meta_filter": False,
    "use_exchange_stops": True,
    "scalping_timeframe": "5m",
    "scalping_loop_seconds": 15,
    "scalping_max_hold_minutes": 90,
    "use_funding_filter": True,
    "use_correlation_cap": True,
}


LONG_TERM_HOLD_PRESET: Dict[str, Any] = {
    "strategy": "long_term_hold",
    "market_type": "spot",
    "leverage": 1.0,
    "signal_threshold": 60.0,
    "exit_signal_threshold": 38.0,
    "max_trades_per_day": 1,
    "min_interval_minutes": 1440,
    "max_concurrent_positions": 1,
    "risk_per_trade_pct": 20.0,
    "max_position_pct": 85.0,
    "stop_loss_pct": 15.0,
    "take_profit_pct": 0.0,
    "daily_max_drawdown_pct": 20.0,
    "use_regime_filter": True,
    "use_atr_exits": True,
    "atr_stop_mult": 4.0,
    "atr_target_mult": 8.0,
    "use_trailing_stop": True,
    "trailing_atr_mult": 4.0,
    "use_signal_reversal_exit": False,
    "breakeven_at_r": 1.5,
    "use_partial_tp": False,
    "partial_tp_pct": 0.0,
    "max_hold_hours": 0.0,
    "use_maker_orders": True,
    "use_mtf": True,
    "higher_timeframe": "1w",
    "use_meta_filter": False,
    "use_funding_filter": False,
    "use_correlation_cap": False,
    "ta_weight": 0.85,
    "sentiment_weight": 0.15,
    "hold_timeframe": "1d",
    "hold_entry_score": 62.0,
    "hold_exit_score": 38.0,
    "hold_check_interval_seconds": 3600,
}


def apply_live_calibration(profile: SettingsProfile, market_type: str | None = None) -> None:
    """Overwrite profile fields with the live preset for spot or futures."""
    mt = market_type or profile.market_type or "spot"
    preset = LIVE_FUTURES_PRESET if mt == "futures" else LIVE_SPOT_PRESET
    for key, value in preset.items():
        if hasattr(profile, key):
            setattr(profile, key, value)


def apply_scalping_calibration(profile: SettingsProfile) -> None:
    """Apply fast scalping defaults (futures recommended)."""
    for key, value in SCALPING_FUTURES_PRESET.items():
        if hasattr(profile, key):
            setattr(profile, key, value)


def apply_long_term_hold_calibration(profile: SettingsProfile) -> None:
    """Spot accumulation: research-driven buy-and-hold."""
    for key, value in LONG_TERM_HOLD_PRESET.items():
        if hasattr(profile, key):
            setattr(profile, key, value)
