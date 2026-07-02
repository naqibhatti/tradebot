"""SQLAlchemy ORM models for the trade bot.

Tables
------
SettingsProfile  : single-row, user-tunable risk / frequency / weight knobs.
Signal           : every market evaluation + confidence breakdown (the "why").
Trade            : individual fills (entry / exit) produced by a broker.
Position         : open or closed positions with live/realized P&L.
BalanceSnapshot  : periodic equity snapshots for the equity curve chart.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Base(DeclarativeBase):
    pass


class SettingsProfile(Base):
    """Single-row table holding all runtime-tunable parameters."""

    __tablename__ = "settings_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)

    # --- Mode ---
    mode: Mapped[str] = mapped_column(String(8), default="demo")  # "demo" | "live"
    engine_running: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- Market type (spot or futures; both supported in demo and live) ---
    market_type: Mapped[str] = mapped_column(String(8), default="spot")  # "spot" | "futures"
    leverage: Mapped[float] = mapped_column(Float, default=3.0)  # futures leverage multiplier

    # --- Active strategy (Phase 4) ---
    # blended|trend|mean_reversion|breakout|grid|dca|scalping|funding_arb|market_making
    strategy: Mapped[str] = mapped_column(String(24), default="blended")

    # --- Frequency calibration ---
    max_trades_per_day: Mapped[int] = mapped_column(Integer, default=10)
    min_interval_minutes: Mapped[int] = mapped_column(Integer, default=30)
    signal_threshold: Mapped[float] = mapped_column(Float, default=60.0)  # confidence 0-100

    # --- Risk calibration ---
    risk_per_trade_pct: Mapped[float] = mapped_column(Float, default=2.0)   # % of equity risked
    max_position_pct: Mapped[float] = mapped_column(Float, default=25.0)    # % equity cap / position
    stop_loss_pct: Mapped[float] = mapped_column(Float, default=3.0)
    take_profit_pct: Mapped[float] = mapped_column(Float, default=6.0)
    max_concurrent_positions: Mapped[int] = mapped_column(Integer, default=3)
    daily_max_drawdown_pct: Mapped[float] = mapped_column(Float, default=15.0)  # kill-switch

    # --- Decision weights (TA vs sentiment blend) ---
    ta_weight: Mapped[float] = mapped_column(Float, default=0.7)
    sentiment_weight: Mapped[float] = mapped_column(Float, default=0.3)

    # --- Phase 1: regime + dynamic exits ---
    use_regime_filter: Mapped[bool] = mapped_column(Boolean, default=True)
    use_atr_exits: Mapped[bool] = mapped_column(Boolean, default=True)
    atr_stop_mult: Mapped[float] = mapped_column(Float, default=2.0)
    atr_target_mult: Mapped[float] = mapped_column(Float, default=3.0)
    use_trailing_stop: Mapped[bool] = mapped_column(Boolean, default=True)
    trailing_atr_mult: Mapped[float] = mapped_column(Float, default=2.5)
    use_signal_reversal_exit: Mapped[bool] = mapped_column(Boolean, default=True)
    breakeven_at_r: Mapped[float] = mapped_column(Float, default=1.0)    # move stop to BE after +Nx risk
    use_partial_tp: Mapped[bool] = mapped_column(Boolean, default=True)
    partial_tp_pct: Mapped[float] = mapped_column(Float, default=50.0)   # % of qty closed at first target
    max_hold_hours: Mapped[float] = mapped_column(Float, default=0.0)    # 0 = disabled (time-based exit)
    use_maker_orders: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- Phase 2: advanced sizing ---
    use_vol_target: Mapped[bool] = mapped_column(Boolean, default=False)
    vol_target_pct: Mapped[float] = mapped_column(Float, default=2.0)    # target daily vol per position
    use_kelly: Mapped[bool] = mapped_column(Boolean, default=False)
    kelly_fraction: Mapped[float] = mapped_column(Float, default=0.25)
    use_correlation_cap: Mapped[bool] = mapped_column(Boolean, default=True)

    # --- Phase 3: ML meta-filter + multi-timeframe + funding ---
    use_meta_filter: Mapped[bool] = mapped_column(Boolean, default=False)
    meta_threshold: Mapped[float] = mapped_column(Float, default=0.5)
    use_mtf: Mapped[bool] = mapped_column(Boolean, default=False)
    higher_timeframe: Mapped[str] = mapped_column(String(8), default="4h")
    use_funding_filter: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- Safety rails ---
    max_consecutive_losses: Mapped[int] = mapped_column(Integer, default=3)
    loss_streak_cooldown_minutes: Mapped[int] = mapped_column(Integer, default=120)
    max_api_errors: Mapped[int] = mapped_column(Integer, default=5)
    api_error_cooldown_minutes: Mapped[int] = mapped_column(Integer, default=15)
    max_spread_bps: Mapped[float] = mapped_column(Float, default=20.0)  # 0 = disabled
    net_exposure_limit_pct: Mapped[float] = mapped_column(Float, default=80.0)
    live_read_only: Mapped[bool] = mapped_column(Boolean, default=False)
    use_onchain: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- Symbol universe (JSON list; empty = all from .env) ---
    enabled_symbols_json: Mapped[str] = mapped_column(Text, default="")

    # --- New coin offering (NCO) launch trading ---
    nco_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    nco_allocation_pct: Mapped[float] = mapped_column(Float, default=5.0)
    nco_peak_trail_pct: Mapped[float] = mapped_column(Float, default=8.0)
    nco_stop_loss_pct: Mapped[float] = mapped_column(Float, default=12.0)
    nco_entry_confidence: Mapped[float] = mapped_column(Float, default=55.0)
    nco_watch_minutes: Mapped[int] = mapped_column(Integer, default=30)
    nco_max_hold_hours: Mapped[float] = mapped_column(Float, default=24.0)

    # --- Live execution + scalping ---
    use_exchange_stops: Mapped[bool] = mapped_column(Boolean, default=True)
    scalping_timeframe: Mapped[str] = mapped_column(String(8), default="5m")
    scalping_loop_seconds: Mapped[int] = mapped_column(Integer, default=15)
    scalping_max_hold_minutes: Mapped[int] = mapped_column(Integer, default=120)

    # --- Long-term hold ---
    hold_timeframe: Mapped[str] = mapped_column(String(8), default="1d")
    hold_entry_score: Mapped[float] = mapped_column(Float, default=62.0)
    hold_exit_score: Mapped[float] = mapped_column(Float, default=38.0)
    hold_check_interval_seconds: Mapped[int] = mapped_column(Integer, default=3600)

    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)

    def enabled_symbols(self) -> list:
        import json
        if not self.enabled_symbols_json:
            return []
        try:
            return json.loads(self.enabled_symbols_json)
        except Exception:  # noqa: BLE001
            return []

    def set_enabled_symbols(self, symbols: list) -> None:
        import json
        self.enabled_symbols_json = json.dumps(symbols)

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "engine_running": self.engine_running,
            "market_type": self.market_type,
            "leverage": self.leverage,
            "strategy": self.strategy,
            "max_trades_per_day": self.max_trades_per_day,
            "min_interval_minutes": self.min_interval_minutes,
            "signal_threshold": self.signal_threshold,
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "max_position_pct": self.max_position_pct,
            "stop_loss_pct": self.stop_loss_pct,
            "take_profit_pct": self.take_profit_pct,
            "max_concurrent_positions": self.max_concurrent_positions,
            "daily_max_drawdown_pct": self.daily_max_drawdown_pct,
            "ta_weight": self.ta_weight,
            "sentiment_weight": self.sentiment_weight,
            "use_regime_filter": self.use_regime_filter,
            "use_atr_exits": self.use_atr_exits,
            "atr_stop_mult": self.atr_stop_mult,
            "atr_target_mult": self.atr_target_mult,
            "use_trailing_stop": self.use_trailing_stop,
            "trailing_atr_mult": self.trailing_atr_mult,
            "use_signal_reversal_exit": self.use_signal_reversal_exit,
            "breakeven_at_r": self.breakeven_at_r,
            "use_partial_tp": self.use_partial_tp,
            "partial_tp_pct": self.partial_tp_pct,
            "max_hold_hours": self.max_hold_hours,
            "use_maker_orders": self.use_maker_orders,
            "use_vol_target": self.use_vol_target,
            "vol_target_pct": self.vol_target_pct,
            "use_kelly": self.use_kelly,
            "kelly_fraction": self.kelly_fraction,
            "use_correlation_cap": self.use_correlation_cap,
            "use_meta_filter": self.use_meta_filter,
            "meta_threshold": self.meta_threshold,
            "use_mtf": self.use_mtf,
            "higher_timeframe": self.higher_timeframe,
            "use_funding_filter": self.use_funding_filter,
            "max_consecutive_losses": self.max_consecutive_losses,
            "loss_streak_cooldown_minutes": self.loss_streak_cooldown_minutes,
            "max_api_errors": self.max_api_errors,
            "api_error_cooldown_minutes": self.api_error_cooldown_minutes,
            "max_spread_bps": self.max_spread_bps,
            "net_exposure_limit_pct": self.net_exposure_limit_pct,
            "live_read_only": self.live_read_only,
            "use_onchain": self.use_onchain,
            "enabled_symbols": self.enabled_symbols(),
            "symbols_filter_active": bool(self.enabled_symbols_json),
            "nco_enabled": self.nco_enabled,
            "nco_allocation_pct": self.nco_allocation_pct,
            "nco_peak_trail_pct": self.nco_peak_trail_pct,
            "nco_stop_loss_pct": self.nco_stop_loss_pct,
            "nco_entry_confidence": self.nco_entry_confidence,
            "nco_watch_minutes": self.nco_watch_minutes,
            "nco_max_hold_hours": self.nco_max_hold_hours,
            "use_exchange_stops": self.use_exchange_stops,
            "scalping_timeframe": self.scalping_timeframe,
            "scalping_loop_seconds": self.scalping_loop_seconds,
            "scalping_max_hold_minutes": self.scalping_max_hold_minutes,
            "hold_timeframe": self.hold_timeframe,
            "hold_entry_score": self.hold_entry_score,
            "hold_exit_score": self.hold_exit_score,
            "hold_check_interval_seconds": self.hold_check_interval_seconds,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class CalibrationPreset(Base):
    """Named calibration snapshots (save/load from the UI)."""

    __tablename__ = "calibration_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow)

    def as_dict(self) -> dict:
        import json
        try:
            settings = json.loads(self.settings_json or "{}")
        except Exception:  # noqa: BLE001
            settings = {}
        return {
            "id": self.id,
            "name": self.name,
            "field_count": len(settings),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Signal(Base):
    """A single evaluation of a symbol with its confidence breakdown."""

    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    price: Mapped[float] = mapped_column(Float)

    direction: Mapped[str] = mapped_column(String(8))  # "long" | "flat"
    confidence: Mapped[float] = mapped_column(Float)   # 0-100
    ta_score: Mapped[float] = mapped_column(Float)     # -1..1
    sentiment_score: Mapped[float] = mapped_column(Float)  # -1..1

    acted: Mapped[bool] = mapped_column(Boolean, default=False)  # did it produce a trade?

    # JSON-encoded per-indicator and per-source contributions for the dashboard.
    breakdown_json: Mapped[str] = mapped_column(Text, default="{}")

    # Phase 3/4: engineered features (for ML meta-labeling), the meta model's
    # probability of success, the generating strategy, and detected regime.
    features_json: Mapped[str] = mapped_column(Text, default="{}")
    meta_prob: Mapped[float] = mapped_column(Float, default=0.0)
    strategy: Mapped[str] = mapped_column(String(24), default="blended")
    regime: Mapped[str] = mapped_column(String(16), default="")

    def as_dict(self) -> dict:
        import json

        breakdown = json.loads(self.breakdown_json or "{}")
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "symbol": self.symbol,
            "price": self.price,
            "direction": self.direction,
            "confidence": self.confidence,
            "ta_score": self.ta_score,
            "sentiment_score": self.sentiment_score,
            "acted": self.acted,
            "action_reason": breakdown.get("action_reason"),
            "meta_prob": self.meta_prob,
            "strategy": self.strategy,
            "regime": self.regime,
            "breakdown": breakdown,
        }


class Position(Base):
    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    side: Mapped[str] = mapped_column(String(8), default="long")

    qty: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float, default=0.0)
    take_profit: Mapped[float] = mapped_column(Float, default=0.0)

    status: Mapped[str] = mapped_column(String(8), default="open")  # "open" | "closed"
    opened_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow)
    closed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)

    exit_price: Mapped[float] = mapped_column(Float, default=0.0)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    mode: Mapped[str] = mapped_column(String(8), default="demo")

    # --- Market type / leverage (futures) ---
    market_type: Mapped[str] = mapped_column(String(8), default="spot")  # "spot" | "futures"
    leverage: Mapped[float] = mapped_column(Float, default=1.0)
    margin: Mapped[float] = mapped_column(Float, default=0.0)            # collateral locked (futures)
    liquidation_price: Mapped[float] = mapped_column(Float, default=0.0)

    # --- Phase 1: dynamic exit bookkeeping ---
    strategy: Mapped[str] = mapped_column(String(24), default="blended")
    initial_stop: Mapped[float] = mapped_column(Float, default=0.0)     # for R-multiple math
    extreme_price: Mapped[float] = mapped_column(Float, default=0.0)    # best price seen (trailing)
    atr_at_entry: Mapped[float] = mapped_column(Float, default=0.0)
    partial_done: Mapped[bool] = mapped_column(Boolean, default=False)

    exchange_stop_order_id: Mapped[str] = mapped_column(String(64), default="")
    exchange_tp_order_id: Mapped[str] = mapped_column(String(64), default="")
    funding_accrued: Mapped[float] = mapped_column(Float, default=0.0)

    signal_id: Mapped[Optional[int]] = mapped_column(ForeignKey("signals.id"), nullable=True)
    signal = relationship("Signal")

    def as_dict(self, last_price: float | None = None, equity: float | None = None) -> dict:
        from backend.config import TAKER_FEE

        sign = 1.0 if self.side == "long" else -1.0
        unrealized = 0.0
        unrealized_pct = 0.0
        price = last_price or self.entry_price
        notional = price * self.qty if price else 0.0
        # Capital tied up: margin for futures, cost basis for spot.
        if self.market_type == "futures" and self.margin:
            capital_invested = self.margin
        else:
            capital_invested = self.entry_price * self.qty
        capital_pct = (capital_invested / equity * 100.0) if equity and equity > 0 else 0.0
        if self.status == "open" and last_price:
            gross = sign * (last_price - self.entry_price) * self.qty
            # Net of fees, mirroring how the position is realized on close so the
            # live number flows smoothly into the realized P&L. Exit fee is always
            # charged; futures also nets the entry fee (spot's entry fee is already
            # reflected in cash).
            exit_fee = last_price * self.qty * TAKER_FEE
            if self.market_type == "futures":
                entry_fee = self.entry_price * self.qty * TAKER_FEE
                unrealized = gross - exit_fee - entry_fee
            else:
                unrealized = gross - exit_fee
            # Futures: return on locked margin (leveraged %). Spot: return on cost.
            basis = self.margin if (self.market_type == "futures" and self.margin) else (self.entry_price * self.qty)
            if basis:
                unrealized_pct = unrealized / basis * 100.0
        return {
            "id": self.id,
            "symbol": self.symbol,
            "side": self.side,
            "qty": self.qty,
            "entry_price": self.entry_price,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "status": self.status,
            "opened_at": self.opened_at.isoformat() if self.opened_at else None,
            "closed_at": self.closed_at.isoformat() if self.closed_at else None,
            "exit_price": self.exit_price,
            "realized_pnl": self.realized_pnl,
            "unrealized_pnl": unrealized,
            "unrealized_pnl_pct": unrealized_pct,
            "last_price": last_price,
            "confidence": self.confidence,
            "mode": self.mode,
            "market_type": self.market_type,
            "leverage": self.leverage,
            "margin": self.margin,
            "liquidation_price": self.liquidation_price,
            "strategy": self.strategy,
            "signal_id": self.signal_id,
            "notional": round(notional, 2),
            "capital_invested": round(capital_invested, 2),
            "capital_pct": round(capital_pct, 2),
        }


class Trade(Base):
    """An individual fill (open or close leg)."""

    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    side: Mapped[str] = mapped_column(String(8))  # "buy" | "sell"
    qty: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    fee: Mapped[float] = mapped_column(Float, default=0.0)
    mode: Mapped[str] = mapped_column(String(8), default="demo")
    market_type: Mapped[str] = mapped_column(String(8), default="spot")  # "spot" | "futures"
    kind: Mapped[str] = mapped_column(String(16), default="entry")  # entry|exit
    reason: Mapped[str] = mapped_column(String(32), default="")     # signal|stop_loss|take_profit|manual|liquidation
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)

    position_id: Mapped[Optional[int]] = mapped_column(ForeignKey("positions.id"), nullable=True)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "symbol": self.symbol,
            "side": self.side,
            "qty": self.qty,
            "price": self.price,
            "fee": self.fee,
            "mode": self.mode,
            "market_type": self.market_type,
            "kind": self.kind,
            "reason": self.reason,
            "realized_pnl": self.realized_pnl,
            "confidence": self.confidence,
            "position_id": self.position_id,
        }


class NcoListing(Base):
    """Scheduled new-coin listing launch — watched, entered, and exited by the NCO runner."""

    __tablename__ = "nco_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)

    symbol: Mapped[str] = mapped_column(String(32), index=True)
    base_currency: Mapped[str] = mapped_column(String(16), default="")
    launch_at: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(16), default="scheduled", index=True)
    source: Mapped[str] = mapped_column(String(16), default="manual")

    entry_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    entry_reason: Mapped[str] = mapped_column(Text, default="")
    exit_reason: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")

    position_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("positions.id"), nullable=True)
    entry_price: Mapped[float] = mapped_column(Float, default=0.0)
    exit_price: Mapped[float] = mapped_column(Float, default=0.0)
    peak_price: Mapped[float] = mapped_column(Float, default=0.0)
    mode: Mapped[str] = mapped_column(String(8), default="demo")

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "symbol": self.symbol,
            "base_currency": self.base_currency,
            "launch_at": self.launch_at.isoformat() if self.launch_at else None,
            "status": self.status,
            "source": self.source,
            "entry_confidence": self.entry_confidence,
            "entry_reason": self.entry_reason,
            "exit_reason": self.exit_reason,
            "notes": self.notes,
            "position_id": self.position_id,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "peak_price": self.peak_price,
            "mode": self.mode,
        }


class BalanceSnapshot(Base):
    __tablename__ = "balance_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_utcnow, index=True)
    mode: Mapped[str] = mapped_column(String(8), default="demo")
    cash: Mapped[float] = mapped_column(Float)
    equity: Mapped[float] = mapped_column(Float)  # cash + open position value

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "mode": self.mode,
            "cash": self.cash,
            "equity": self.equity,
        }
