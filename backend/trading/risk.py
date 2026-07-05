"""Risk management and trade-frequency gating.

All user-tunable calibration lives on ``SettingsProfile``. The risk manager
turns those knobs into concrete decisions:

  * Should we be allowed to open a new trade right now? (frequency + concurrency
    + daily drawdown kill-switch)
  * How large should the position be? (risk-per-trade vs stop distance, capped
    by max position size)
  * Where are the stop-loss / take-profit levels?
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional

from backend.storage.models import SettingsProfile

# Match engine: above this confidence, frequency/threshold gates are skipped.
_HIGH_CONF_BYPASS = 50.0


@dataclass
class RiskDecision:
    allowed: bool
    reason: str
    qty: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    notional: float = 0.0
    margin: float = 0.0      # collateral required (== notional for spot)


def _today_bounds() -> tuple[dt.datetime, dt.datetime]:
    now = dt.datetime.now(dt.timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, now


class RiskManager:
    def __init__(self, profile: SettingsProfile) -> None:
        self.p = profile

    # -- gating checks ----------------------------------------------------
    def can_open(
        self,
        *,
        confidence: float,
        equity: float,
        day_start_equity: float,
        open_symbols: set,
        open_position_count: int | None = None,
        trades_today: int,
        last_trade_time: Optional[dt.datetime],
        symbol: str,
        skip_min_interval: bool = False,
        is_add_to_position: bool = False,
    ) -> RiskDecision:
        # Confidence threshold (signals above 50 bypass this gate — see engine fast path).
        if confidence <= _HIGH_CONF_BYPASS and confidence < self.p.signal_threshold:
            return RiskDecision(False, f"Confidence {confidence:.0f} < threshold {self.p.signal_threshold:.0f}")

        # Daily drawdown kill-switch
        if day_start_equity > 0:
            drawdown = (day_start_equity - equity) / day_start_equity * 100.0
            if drawdown >= self.p.daily_max_drawdown_pct:
                return RiskDecision(False, f"Daily drawdown {drawdown:.1f}% hit kill-switch")

        # Max trades per day
        if trades_today >= self.p.max_trades_per_day:
            return RiskDecision(False, f"Daily trade cap reached ({trades_today}/{self.p.max_trades_per_day})")

        # Min interval between trades (bypassed after a manual close frees capacity).
        if not skip_min_interval and last_trade_time is not None:
            last = last_trade_time
            if last.tzinfo is None:
                last = last.replace(tzinfo=dt.timezone.utc)
            elapsed_min = (dt.datetime.now(dt.timezone.utc) - last).total_seconds() / 60.0
            if elapsed_min < self.p.min_interval_minutes:
                return RiskDecision(
                    False,
                    f"Min interval not met ({elapsed_min:.0f}m < {self.p.min_interval_minutes}m)",
                )

        # Concurrency cap applies to new symbols only; adding to an existing position is allowed.
        if not is_add_to_position:
            open_n = open_position_count if open_position_count is not None else len(open_symbols)
            if open_n >= self.p.max_concurrent_positions:
                return RiskDecision(
                    False,
                    f"Max concurrent positions reached ({open_n}/{self.p.max_concurrent_positions})",
                )

        return RiskDecision(True, "ok")

    def check_safety_rails(
        self,
        *,
        consecutive_losses: int,
        loss_streak_paused_until: Optional[dt.datetime],
        api_errors: int,
        circuit_paused_until: Optional[dt.datetime],
        spread_bps: float,
        live_read_only: bool,
        mode: str,
    ) -> RiskDecision:
        now = dt.datetime.now(dt.timezone.utc)
        if circuit_paused_until and circuit_paused_until > now:
            return RiskDecision(False, "API circuit breaker active — pausing new entries")
        if api_errors >= int(getattr(self.p, "max_api_errors", 5) or 5):
            return RiskDecision(False, f"Too many API errors ({api_errors}) — circuit breaker")
        if loss_streak_paused_until and loss_streak_paused_until > now:
            return RiskDecision(False, "Loss-streak cooldown active")
        if self.p.max_consecutive_losses > 0 and consecutive_losses >= self.p.max_consecutive_losses:
            return RiskDecision(
                False,
                f"Consecutive loss limit ({consecutive_losses}/{self.p.max_consecutive_losses})",
            )
        max_spread = float(getattr(self.p, "max_spread_bps", 0.0) or 0.0)
        if max_spread > 0 and spread_bps > max_spread:
            return RiskDecision(False, f"Spread {spread_bps:.1f} bps > max {max_spread:.0f} bps")
        if mode == "live" and getattr(self.p, "live_read_only", False):
            return RiskDecision(False, "Live read-only mode — entries disabled")
        return RiskDecision(True, "ok")

    # -- sizing -----------------------------------------------------------
    def size_position(
        self,
        *,
        price: float,
        equity: float,
        side: str = "long",
        market_type: str = "spot",
        leverage: float = 1.0,
        atr: float = 0.0,
        size_multiplier: float = 1.0,
    ) -> RiskDecision:
        if price <= 0 or equity <= 0:
            return RiskDecision(False, "Invalid price/equity for sizing")

        lev = leverage if market_type == "futures" else 1.0
        lev = max(1.0, lev)

        # Stop / target levels: ATR-based when enabled and ATR available,
        # otherwise fixed-percentage. Inverted for shorts.
        use_atr = bool(getattr(self.p, "use_atr_exits", False)) and atr > 0
        if use_atr:
            stop_dist = self.p.atr_stop_mult * atr
            target_dist = self.p.atr_target_mult * atr
        else:
            stop_dist = price * (self.p.stop_loss_pct / 100.0)
            target_dist = price * (self.p.take_profit_pct / 100.0)

        if side == "short":
            stop_loss = price + stop_dist
            take_profit = price - target_dist
        else:
            stop_loss = price - stop_dist
            take_profit = price + target_dist

        # Risk-based sizing: risk_amount = equity * risk_per_trade% * multiplier.
        # qty = risk_amount / per-unit risk (distance to stop).
        risk_amount = equity * (self.p.risk_per_trade_pct / 100.0) * max(0.0, size_multiplier)
        per_unit_risk = abs(price - stop_loss)
        if per_unit_risk <= 0:
            return RiskDecision(False, "Stop distance is zero")
        qty = risk_amount / per_unit_risk

        notional = qty * price

        # Cap notional by max position size. Leverage lets the notional exceed
        # equity (futures); margin is what actually gets locked up.
        max_notional = equity * (self.p.max_position_pct / 100.0) * lev
        if notional > max_notional:
            notional = max_notional
            qty = notional / price

        margin = notional / lev

        # Margin can't exceed available equity.
        if margin > equity:
            margin = equity
            notional = margin * lev
            qty = notional / price

        if qty <= 0 or notional <= 0:
            return RiskDecision(False, "Computed non-positive position size")

        return RiskDecision(
            allowed=True,
            reason="ok",
            qty=qty,
            stop_loss=stop_loss,
            take_profit=take_profit,
            notional=notional,
            margin=margin,
        )
