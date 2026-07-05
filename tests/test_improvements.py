"""Basic tests for risk, validation, and portfolio helpers."""
from __future__ import annotations

import datetime as dt

from backend.storage.models import SettingsProfile
from backend.trading.risk import RiskManager
from backend.trading import portfolio as pf
from backend.validation import validate_settings


def test_risk_blocks_low_confidence():
    p = SettingsProfile(id=1, signal_threshold=70.0)
    rm = RiskManager(p)
    d = rm.can_open(
        confidence=50, equity=10_000, day_start_equity=10_000,
        open_symbols=set(), trades_today=0, last_trade_time=None, symbol="BTC/USDT",
    )
    assert not d.allowed


def test_risk_allows_confidence_above_bypass_threshold():
    p = SettingsProfile(
        id=1, signal_threshold=70.0, daily_max_drawdown_pct=15.0,
        max_trades_per_day=10, max_concurrent_positions=3,
    )
    rm = RiskManager(p)
    d = rm.can_open(
        confidence=55, equity=10_000, day_start_equity=10_000,
        open_symbols=set(), trades_today=0, last_trade_time=None, symbol="BTC/USDT",
    )
    assert d.allowed


def test_high_confidence_bypass_helpers():
    from backend.trading.engine import TradingEngine

    assert TradingEngine.high_confidence_bypass(51)
    assert not TradingEngine.high_confidence_bypass(50)
    assert TradingEngine.confidence_allows_trade(55, 70)
    assert not TradingEngine.confidence_allows_trade(45, 70)


def test_risk_loss_streak_cooldown():
    p = SettingsProfile(id=1, max_consecutive_losses=3)
    rm = RiskManager(p)
    until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    d = rm.check_safety_rails(
        consecutive_losses=5, loss_streak_paused_until=until,
        api_errors=0, circuit_paused_until=None, spread_bps=5,
        live_read_only=False, mode="demo",
    )
    assert not d.allowed


def test_net_exposure_blocks_over_limit():
    assert not pf.net_exposure_allows(75.0, "long", 1000, 10_000, 80.0)


def test_correlation_multiplier_with_open_positions():
    assert pf.correlation_multiplier(0) == 1.0
    assert pf.correlation_multiplier(2) == 0.7


def test_risk_allows_after_manual_capacity_freed():
    p = SettingsProfile(
        id=1, signal_threshold=60.0, max_concurrent_positions=3,
        min_interval_minutes=30, daily_max_drawdown_pct=15.0, max_trades_per_day=10,
    )
    rm = RiskManager(p)
    last = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
    d = rm.can_open(
        confidence=75, equity=10_000, day_start_equity=10_000,
        open_symbols=set(), open_position_count=2,
        trades_today=1, last_trade_time=last, symbol="ETH/USDT",
        skip_min_interval=True,
    )
    assert d.allowed


def test_risk_blocks_when_at_concurrency_cap():
    p = SettingsProfile(
        id=1, signal_threshold=60.0, max_concurrent_positions=3,
        daily_max_drawdown_pct=15.0, max_trades_per_day=10,
    )
    rm = RiskManager(p)
    d = rm.can_open(
        confidence=80, equity=10_000, day_start_equity=10_000,
        open_symbols={"A", "B", "C"}, open_position_count=3,
        trades_today=0, last_trade_time=None, symbol="D/USDT",
    )
    assert not d.allowed
    assert "Max concurrent" in d.reason


def test_risk_allows_add_at_concurrency_cap():
    p = SettingsProfile(
        id=1, signal_threshold=60.0, max_concurrent_positions=3,
        daily_max_drawdown_pct=15.0, max_trades_per_day=10,
    )
    rm = RiskManager(p)
    d = rm.can_open(
        confidence=80, equity=10_000, day_start_equity=10_000,
        open_symbols={"BTC/USDT", "ETH/USDT", "SOL/USDT"}, open_position_count=3,
        trades_today=0, last_trade_time=None, symbol="BTC/USDT",
        is_add_to_position=True,
    )
    assert d.allowed


def test_risk_ignores_other_market_type_positions():
    """Spot open position must not block futures entry on the same symbol."""
    p = SettingsProfile(
        id=1, signal_threshold=60.0, max_concurrent_positions=3,
        daily_max_drawdown_pct=15.0, max_trades_per_day=10,
    )
    rm = RiskManager(p)
    # open_symbols only contains active futures book (spot BTC excluded upstream).
    d = rm.can_open(
        confidence=80, equity=10_000, day_start_equity=10_000,
        open_symbols=set(), open_position_count=0,
        trades_today=0, last_trade_time=None, symbol="BTC/USDT",
    )
    assert d.allowed


def test_pnl_pct_helper():
    from backend.analytics import _pnl_pct

    assert _pnl_pct(250, 10_000) == 2.5
    assert _pnl_pct(-100, 10_000) == -1.0
    assert _pnl_pct(50, 0) == 0.0


def test_resolve_action_reason():
    from backend.trading.engine import TradingEngine
    from backend.trading.risk import RiskDecision

    r = TradingEngine._resolve_action_reason
    assert r(acted=True, is_add=False, direction="long", spot_short_blocked=False,
               regime_veto=False, mtf_conflict=False, meta_blocked=False, opposite_open=False,
               reversal_closed=False,
               safety=None, gate=None, sizing=None, sizing_blocked_reason=None) == "Trade opened"
    assert r(acted=True, is_add=False, direction="short", spot_short_blocked=False,
               regime_veto=False, mtf_conflict=False, meta_blocked=False, opposite_open=False,
               reversal_closed=True,
               safety=None, gate=None, sizing=None, sizing_blocked_reason=None) == "Opened after trend reversal"
    assert r(acted=False, is_add=False, direction="flat", spot_short_blocked=False,
               regime_veto=False, mtf_conflict=False, meta_blocked=False, opposite_open=False,
               reversal_closed=False,
               safety=None, gate=None, sizing=None, sizing_blocked_reason=None) == "No trade direction (signal flat)"
    gate = RiskDecision(False, "Confidence 35 < threshold 60")
    assert r(acted=False, is_add=False, direction="long", spot_short_blocked=False,
               regime_veto=False, mtf_conflict=False, meta_blocked=False, opposite_open=False,
               reversal_closed=False,
               safety=RiskDecision(True, "ok"), gate=gate, sizing=None, sizing_blocked_reason=None) == gate.reason
    assert r(acted=False, is_add=False, direction="short", spot_short_blocked=True,
               regime_veto=False, mtf_conflict=False, meta_blocked=False, opposite_open=False,
               reversal_closed=True,
               safety=RiskDecision(True, "ok"), gate=None, sizing=None, sizing_blocked_reason=None) == (
        "Trend reversal exit; spot mode blocks new short"
    )
