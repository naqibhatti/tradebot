"""Pydantic request/response schemas for the API."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


_STRATEGY_RE = "^(blended|trend|mean_reversion|breakout|grid|dca|scalping|funding_arb|market_making|ensemble|long_term_hold)$"


class SettingsUpdate(BaseModel):
    """All fields optional -> partial update of the calibration profile."""

    market_type: Optional[str] = Field(default=None, pattern="^(spot|futures)$")
    leverage: Optional[float] = Field(default=None, ge=1, le=125)
    strategy: Optional[str] = Field(default=None, pattern=_STRATEGY_RE)

    max_trades_per_day: Optional[int] = Field(default=None, ge=0, le=1000)
    min_interval_minutes: Optional[int] = Field(default=None, ge=0, le=10_000)
    signal_threshold: Optional[float] = Field(default=None, ge=0, le=100)

    risk_per_trade_pct: Optional[float] = Field(default=None, ge=0, le=100)
    max_position_pct: Optional[float] = Field(default=None, ge=0, le=100)
    stop_loss_pct: Optional[float] = Field(default=None, gt=0, le=100)
    take_profit_pct: Optional[float] = Field(default=None, gt=0, le=1000)
    max_concurrent_positions: Optional[int] = Field(default=None, ge=1, le=100)
    daily_max_drawdown_pct: Optional[float] = Field(default=None, gt=0, le=100)

    ta_weight: Optional[float] = Field(default=None, ge=0, le=1)
    sentiment_weight: Optional[float] = Field(default=None, ge=0, le=1)

    # Phase 1: regime + dynamic exits
    use_regime_filter: Optional[bool] = None
    use_atr_exits: Optional[bool] = None
    atr_stop_mult: Optional[float] = Field(default=None, ge=0.5, le=10)
    atr_target_mult: Optional[float] = Field(default=None, ge=0.5, le=20)
    use_trailing_stop: Optional[bool] = None
    use_signal_reversal_exit: Optional[bool] = None
    trailing_atr_mult: Optional[float] = Field(default=None, ge=0.5, le=10)
    breakeven_at_r: Optional[float] = Field(default=None, ge=0, le=10)
    use_partial_tp: Optional[bool] = None
    partial_tp_pct: Optional[float] = Field(default=None, ge=0, le=100)
    max_hold_hours: Optional[float] = Field(default=None, ge=0, le=10_000)
    use_maker_orders: Optional[bool] = None

    # Phase 2: sizing
    use_vol_target: Optional[bool] = None
    vol_target_pct: Optional[float] = Field(default=None, gt=0, le=50)
    use_kelly: Optional[bool] = None
    kelly_fraction: Optional[float] = Field(default=None, ge=0, le=1)
    use_correlation_cap: Optional[bool] = None

    # Phase 3: ML + MTF + funding
    use_meta_filter: Optional[bool] = None
    meta_threshold: Optional[float] = Field(default=None, ge=0, le=1)
    use_mtf: Optional[bool] = None
    higher_timeframe: Optional[str] = Field(default=None, pattern="^(15m|30m|1h|2h|4h|6h|12h|1d)$")
    use_funding_filter: Optional[bool] = None

    max_consecutive_losses: Optional[int] = Field(default=None, ge=0, le=50)
    loss_streak_cooldown_minutes: Optional[int] = Field(default=None, ge=0, le=10_000)
    max_api_errors: Optional[int] = Field(default=None, ge=1, le=50)
    api_error_cooldown_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    max_spread_bps: Optional[float] = Field(default=None, ge=0, le=500)
    net_exposure_limit_pct: Optional[float] = Field(default=None, ge=0, le=500)
    live_read_only: Optional[bool] = None
    use_onchain: Optional[bool] = None
    enabled_symbols: Optional[List[str]] = None

    nco_enabled: Optional[bool] = None
    nco_allocation_pct: Optional[float] = Field(default=None, ge=0.5, le=50)
    nco_peak_trail_pct: Optional[float] = Field(default=None, ge=1, le=50)
    nco_stop_loss_pct: Optional[float] = Field(default=None, ge=1, le=50)
    nco_entry_confidence: Optional[float] = Field(default=None, ge=0, le=100)
    nco_watch_minutes: Optional[int] = Field(default=None, ge=5, le=240)
    nco_max_hold_hours: Optional[float] = Field(default=None, ge=1, le=168)

    use_exchange_stops: Optional[bool] = None
    scalping_timeframe: Optional[str] = Field(default=None, pattern="^(1m|3m|5m|15m|30m)$")
    scalping_loop_seconds: Optional[int] = Field(default=None, ge=10, le=300)
    scalping_max_hold_minutes: Optional[int] = Field(default=None, ge=5, le=480)


class NcoCreate(BaseModel):
    symbol: str = Field(min_length=2, max_length=32)
    launch_at: str = Field(description="ISO-8601 UTC launch time")
    notes: Optional[str] = ""


class NcoUpdate(BaseModel):
    launch_at: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = Field(default=None, pattern="^(scheduled|cancelled)$")


class PresetSave(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class PresetLoad(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class CredentialsSave(BaseModel):
    api_key: str = Field(min_length=1)
    api_secret: str = Field(min_length=1)
    api_passphrase: str = Field(min_length=1)


class OpenAICredentialsSave(BaseModel):
    api_key: str = Field(min_length=8, max_length=256)


class PsxLlmValidateRequest(BaseModel):
    symbol: Optional[str] = Field(default=None, max_length=16)
    refresh: bool = False


class ModeUpdate(BaseModel):
    mode: str = Field(pattern="^(demo|live)$")


class EngineControl(BaseModel):
    action: str = Field(pattern="^(start|stop)$")


class BacktestRequest(BaseModel):
    symbol: str
    strategy: Optional[str] = Field(default=None, pattern=_STRATEGY_RE)
    timeframe: Optional[str] = None
    limit: int = Field(default=800, ge=100, le=1500)
    walk_forward: bool = True


class MetaTrainRequest(BaseModel):
    strategy: Optional[str] = Field(default=None, pattern=_STRATEGY_RE)
    timeframe: Optional[str] = None
    limit: int = Field(default=1000, ge=200, le=1500)
    symbol: Optional[str] = None
    period: Optional[str] = Field(
        default=None,
        pattern="^(30d|90d|180d|365d|730d)$",
    )
    all_symbols: bool = False


class TrendTrainRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")
    timeframe: str = Field(default="1m", pattern="^(1m|3m|5m|15m|30m|1h|4h)$")
    days: int = Field(default=1095, ge=30, le=1095)


class EvaluatorRunRequest(BaseModel):
    budget: int = Field(default=20, ge=4, le=120)
    months: int = Field(default=6, ge=1, le=24)
    apply: bool = False
    train_meta: bool = False


class EvaluatorStartRequest(BaseModel):
    budget: int = Field(default=16, ge=4, le=120)
    months: int = Field(default=6, ge=1, le=24)
    auto_apply: bool = False
    train_meta: bool = True
    pause_seconds: int = Field(default=45, ge=5, le=600)


class DailyPickSimulate(BaseModel):
    symbol: str = Field(min_length=6, max_length=32)
    horizon_days: int = Field(default=180, ge=30, le=730)
    investment_usd: float = Field(gt=0, le=10_000_000)
    score: float = Field(default=50.0, ge=0, le=100)
    leverage: float = Field(default=1.0, ge=1, le=10)


class DailyPickInvest(BaseModel):
    symbol: str = Field(min_length=6, max_length=32)
    amount_usd: Optional[float] = Field(default=None, gt=0, le=10_000_000)
    score: Optional[float] = Field(default=None, ge=0, le=100)
    mode: Optional[str] = Field(default=None, pattern="^(demo|live)$")
    market_type: Optional[str] = Field(default="spot", pattern="^(spot|futures)$")
    leverage: Optional[float] = Field(default=1.0, ge=1, le=10)
