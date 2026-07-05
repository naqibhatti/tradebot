"""The trading engine: a background loop that orchestrates everything.

Each cycle:
  1. Load the user's calibration (SettingsProfile).
  2. Refresh real-time prices for the universe.
  3. Manage open positions (stop-loss / take-profit exits).
  4. For each symbol: run technical + sentiment analysis -> confidence decision,
     persist the Signal (with full breakdown), and open a position if risk rules
     allow.
  5. Snapshot equity for the P&L curve and emit an activity event.

Runs in a daemon thread (ccxt is synchronous) and is controlled via
start()/stop(). The web layer reads state from the database; near-real-time
updates are pushed over WebSocket by polling the latest snapshot.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional

from sqlalchemy import func, select

from backend.analysis import regime as regime_mod
from backend.analysis.sentiment import analyze_symbol, warm_sentiment_cache
from backend.config import get_settings
from backend.data.market_data import get_market_data
from backend.notifications import notify_circuit_breaker, notify_drawdown_kill, notify_engine_error, notify_trade
from backend.storage.db import get_settings_profile, session_scope
from backend.storage.models import BalanceSnapshot, NcoListing, Position, Signal, Trade
from backend.trading.nco import NcoRunner
from backend.trading import portfolio as pf
from backend.trading.brokers import BrokerBase, make_broker, normalize_symbol
from backend.trading.risk import RiskDecision, RiskManager
import backend.strategies  # noqa: F401  (registers all strategies)
from backend.strategies.base import StrategyContext, get_strategy

# Regime -> default strategy when the user leaves strategy on "blended".
_REGIME_ROUTE = {
    "trend_up": "trend",
    "trend_down": "trend",
    "range": "mean_reversion",
    "volatile": "breakout",
}

# Signals above this confidence skip regime/MTF/meta filters and risk-frequency gates.
_HIGH_CONF_BYPASS = 50.0

_TF_HOURS = {
    "1m": 1 / 60, "3m": 3 / 60, "5m": 5 / 60, "15m": 15 / 60, "30m": 30 / 60,
    "1h": 1, "2h": 2, "4h": 4, "6h": 6, "8h": 8, "12h": 12, "1d": 24, "1w": 168,
}


def sig_price(df) -> float:
    """Latest close from an OHLCV frame."""
    try:
        return float(df["close"].iloc[-1])
    except Exception:  # noqa: BLE001
        return 0.0


@dataclass
class EngineEvent:
    ts: str
    level: str  # info|trade|warn|error
    message: str

    def as_dict(self) -> dict:
        return {"ts": self.ts, "level": self.level, "message": self.message}


class TradingEngine:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.market = get_market_data()
        self._thread: Optional[threading.Thread] = None
        self._stop_flag = threading.Event()
        self._lock = threading.Lock()
        self.events: Deque[EngineEvent] = deque(maxlen=200)
        self.last_cycle_at: Optional[str] = None
        self.last_error: Optional[str] = None
        self.cycle_count = 0
        self._running_thread = False
        self.started_at: Optional[str] = None
        self._api_errors = 0
        self._circuit_paused_until: Optional[dt.datetime] = None
        self._loss_streak_paused_until: Optional[dt.datetime] = None
        self._capacity_freed_at: Optional[dt.datetime] = None
        self._drawdown_notified_date: Optional[str] = None
        self._last_loop_interval: int = 60

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._running_thread:
                return
            self._stop_flag.clear()
            self._running_thread = True
            self.started_at = dt.datetime.now(dt.timezone.utc).isoformat()
            self._thread = threading.Thread(target=self._run, name="TradingEngine", daemon=True)
            self._thread.start()
            self._log("info", "Engine thread started")
            syms = self.settings.symbols
            threading.Thread(
                target=lambda: warm_sentiment_cache(syms), name="SentimentWarm", daemon=True,
            ).start()

    def stop(self) -> None:
        with self._lock:
            self._stop_flag.set()
            self._running_thread = False
            self._log("info", "Engine stop requested")

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _log(self, level: str, message: str) -> None:
        evt = EngineEvent(dt.datetime.now(dt.timezone.utc).isoformat(), level, message)
        self.events.appendleft(evt)

    def recent_events(self, limit: int = 50) -> List[dict]:
        return [e.as_dict() for e in list(self.events)[:limit]]

    def note_external_close(self, symbol: str, pnl: float, reason: str = "manual") -> None:
        """Called when a position is closed outside the engine loop (e.g. dashboard)."""
        self._log(
            "trade",
            f"CLOSE {symbol} ({reason}) pnl={pnl:.2f} — position slot available",
        )

    def mark_capacity_freed(self) -> None:
        """Manual close freed a slot — refresh gating and allow immediate re-entry."""
        self._capacity_freed_at = dt.datetime.now(dt.timezone.utc)
        self._loss_streak_paused_until = None

    def status(self) -> dict:
        with session_scope() as db:
            profile = get_settings_profile(db)
            running = profile.engine_running
            mode = profile.mode
            market_type = profile.market_type
            leverage = profile.leverage
            strategy = profile.strategy
        return {
            "thread_alive": self.is_alive(),
            "engine_running": running,
            "mode": mode,
            "market_type": market_type,
            "leverage": leverage,
            "strategy": strategy,
            "loop_interval_seconds": self._last_loop_interval,
            "last_cycle_at": self.last_cycle_at,
            "started_at": self.started_at,
            "uptime_seconds": self._uptime_seconds(),
            "cycle_count": self.cycle_count,
            "last_error": self.last_error,
            "api_errors": self._api_errors,
            "circuit_breaker": self._circuit_paused_until.isoformat() if self._circuit_paused_until else None,
            "loss_streak_cooldown": self._loss_streak_paused_until.isoformat() if self._loss_streak_paused_until else None,
            "symbols": self.settings.symbols,
            "has_live_credentials": get_settings().has_live_credentials,
        }

    def _uptime_seconds(self) -> int:
        if not self.started_at:
            return 0
        try:
            start = dt.datetime.fromisoformat(self.started_at)
            if start.tzinfo is None:
                start = start.replace(tzinfo=dt.timezone.utc)
            return int((dt.datetime.now(dt.timezone.utc) - start).total_seconds())
        except Exception:  # noqa: BLE001
            return 0

    # -- main loop --------------------------------------------------------
    @staticmethod
    def _effective_loop_interval(strategy_name: str, params: dict, default: int) -> int:
        if strategy_name == "scalping":
            return max(10, int(params.get("scalping_loop_seconds", 15)))
        if strategy_name == "long_term_hold":
            return max(300, int(params.get("hold_check_interval_seconds", 3600)))
        return max(5, default)

    def _run(self) -> None:
        while not self._stop_flag.is_set():
            try:
                self._last_loop_interval = self._cycle()
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{exc}"
                self._log("error", f"Cycle error: {exc}")
                notify_engine_error(str(exc))
                traceback.print_exc()
            interval = self._last_loop_interval
            for _ in range(interval):
                if self._stop_flag.is_set():
                    break
                time.sleep(1)

    def _cycle(self) -> int:
        # --- Read config in a short transaction (detached afterwards) ---
        with session_scope() as db:
            profile = get_settings_profile(db)
            if not profile.engine_running:
                return self._last_loop_interval
            params = profile.as_dict()
            mode = profile.mode
            market_type = profile.market_type
            leverage = profile.leverage
            strategy_name = profile.strategy
            risk = RiskManager(profile)
        loop_iv = self._effective_loop_interval(
            strategy_name, params, int(self.settings.loop_interval),
        )
        allow_short = market_type == "futures"
        enabled = params.get("enabled_symbols") or []
        if params.get("symbols_filter_active"):
            symbols = [s for s in self.settings.symbols if s in enabled]
        else:
            symbols = list(self.settings.symbols)
        if not symbols:
            symbols = list(self.settings.symbols)
        if strategy_name == "scalping":
            timeframe = params.get("scalping_timeframe", "5m")
        elif strategy_name == "long_term_hold":
            timeframe = params.get("hold_timeframe", "1d")
        else:
            timeframe = self.settings.timeframe
        tf_hours = _TF_HOURS.get(timeframe, 1.0)
        bars_per_day = 24.0 / tf_hours if tf_hours > 0 else 24.0
        maker = bool(params.get("use_maker_orders"))

        with session_scope() as db:
            nco_rows = db.scalars(
                select(NcoListing).where(NcoListing.status.in_(("scheduled", "watching", "entered")))
            ).all()
            for row in nco_rows:
                sym = normalize_symbol(row.symbol)
                if sym not in symbols:
                    symbols.append(sym)

        if strategy_name == "long_term_hold":
            from backend.analysis.coin_research import rank_coins

            hold_rankings = rank_coins(self.market, symbols, timeframe=timeframe)
            focus = hold_rankings[0].symbol if hold_rankings else None
            with session_scope() as db:
                open_syms = {
                    normalize_symbol(p.symbol)
                    for p in BrokerBase.active_open_positions(db, mode, market_type=market_type)
                }
            eval_syms: list[str] = []
            if focus:
                eval_syms.append(focus)
            for sym in open_syms:
                if sym not in eval_syms:
                    eval_syms.append(sym)
            if eval_syms:
                symbols = eval_syms

        broker = make_broker(mode)

        # --- Network: prices (no DB lock held) ---
        prices = self.market.fetch_prices(symbols)
        if not prices:
            self._api_errors += 1
            self._maybe_trip_circuit(params)
            self._log("warn", "No prices fetched this cycle")
            return loop_iv
        self._api_errors = 0
        self._circuit_paused_until = None

        with session_scope() as db:
            from backend.trading.reconcile import reconcile_live_positions
            reconcile_live_positions(
                db, broker, self.market, mode, market_type, prices, log_fn=self._log,
            )

        # --- Manage open positions (advanced exits) in a short txn ---
        with session_scope() as db:
            self._manage_open_positions(db, broker, prices, params, tf_hours, strategy_name)
            NcoRunner(self).process(
                db=db,
                broker=broker,
                market=self.market,
                prices=prices,
                params=params,
                mode=mode,
                market_type=market_type,
                leverage=leverage,
            )

        # --- Account + daily references (short txn) ---
        with session_scope() as db:
            account = broker.get_account(db, prices)
            day_start_equity = self._day_start_equity(db, mode, account.equity)
            trades_today = self._entry_trades_today(db, mode)
            last_trade_time = self._last_entry_time(db, mode)
            open_positions = BrokerBase.active_open_positions(db, mode, market_type=market_type)
            open_symbols = {normalize_symbol(p.symbol) for p in open_positions}
            open_count = len(open_symbols)
            consecutive_losses = self._consecutive_losses(db, mode)
        equity = account.equity
        cash = account.cash
        drawdown_pct = ((day_start_equity - equity) / day_start_equity * 100.0) if day_start_equity > 0 else 0.0
        net_exp_pct = pf.net_exposure_pct(open_positions, prices, equity)

        # --- Phase 3: meta-labeling model (global fallback + per-symbol models) ---
        meta_default = None
        if params.get("use_meta_filter"):
            from backend.ml.meta_model import load_meta_model
            meta_default = load_meta_model()
            if not meta_default.is_trained:
                self._log("warn", "Meta-filter on but no global model — train per-symbol in Strategy Lab.")
        meta_cache: Dict[str, object] = {}

        # --- Phase 2: fractional Kelly multiplier from rolling results ---
        kelly_mult = 1.0
        if params.get("use_kelly"):
            with session_scope() as db:
                recent = db.scalars(
                    select(Position).where(Position.mode == mode, Position.status == "closed")
                    .order_by(Position.closed_at.desc()).limit(50)
                ).all()
                pnls = [p.realized_pnl for p in recent]
            wr, payoff = pf.rolling_trade_stats(pnls)
            kelly_mult = pf.kelly_multiplier(wr, payoff, float(params.get("kelly_fraction", 0.25)))

        # --- Evaluate each symbol: network OUTSIDE the DB transaction ---
        for symbol in symbols:
            try:
                df = self.market.fetch_ohlcv(symbol, timeframe, limit=300)
            except Exception as exc:  # noqa: BLE001
                self._log("warn", f"{symbol}: data error {exc}")
                continue

            # Regime detection + strategy routing.
            regime = regime_mod.detect(df) if params.get("use_regime_filter") else None
            strat = get_strategy(strategy_name)
            regime_veto = False
            if regime is not None:
                if strategy_name == "blended":
                    strat = get_strategy(_REGIME_ROUTE.get(regime.label, "blended"))
                elif regime.label not in strat.good_regimes:
                    regime_veto = True

            # Optional higher-timeframe + funding + sentiment inputs.
            higher_df = None
            if params.get("use_mtf"):
                try:
                    higher_df = self.market.fetch_ohlcv(symbol, params.get("higher_timeframe", "4h"), limit=200)
                except Exception:  # noqa: BLE001
                    higher_df = None
            funding = 0.0
            if params.get("use_funding_filter") or strat.name == "funding_arb":
                funding = self.market.fetch_funding_rate(symbol)
            sentiment_score = 0.0
            sentiment_detail = None
            use_sent = strat.name in ("blended", "ensemble", "long_term_hold") and float(params.get("sentiment_weight", 0.0)) > 0
            if use_sent:
                try:
                    sentiment_detail = analyze_symbol(symbol)
                    sentiment_score = sentiment_detail.score
                except Exception:  # noqa: BLE001
                    sentiment_score = 0.0

            onchain_score = 0.0
            if params.get("use_onchain"):
                from backend.analysis.onchain import fetch_onchain_score
                oc = fetch_onchain_score(symbol)
                onchain_score = oc.score if oc.available else 0.0
                if oc.available and strat.name == "blended":
                    tw = float(params.get("ta_weight", 0.7))
                    sw = float(params.get("sentiment_weight", 0.3))
                    ow = 0.1
                    total = tw + sw + ow
                    sentiment_score = (sentiment_score * sw + onchain_score * ow) / (sw + ow) if (sw + ow) else sentiment_score

            ctx = StrategyContext(
                symbol=symbol, df=df, higher_df=higher_df,
                sentiment_score=sentiment_score, funding_rate=funding,
                allow_short=allow_short, params=params,
            )
            try:
                sig = strat.generate(ctx)
            except Exception as exc:  # noqa: BLE001
                self._log("warn", f"{symbol}: {strat.name} error {exc}")
                continue

            if strategy_name == "long_term_hold":
                thesis_score = float((sig.meta or {}).get("composite_score", 100.0))
                if self._maybe_exit_on_thesis_break(
                    broker=broker,
                    mode=mode,
                    market_type=market_type,
                    symbol=symbol,
                    score=thesis_score,
                    params=params,
                    prices=prices,
                    maker=maker,
                ):
                    continue

            direction = sig.direction
            confidence = sig.confidence
            high_conf = self.high_confidence_bypass(confidence)
            atr_val = float(regime.atr_pct / 100.0 * float(df["close"].iloc[-1])) if regime else self._atr(df)

            want_trade = direction != "flat"
            spot_short_blocked = market_type == "spot" and direction == "short"
            if spot_short_blocked:
                want_trade = False
            if regime_veto and not high_conf:
                want_trade = False

            # Multi-timeframe agreement filter.
            mtf_align = None
            mtf_conflict = False
            if want_trade and higher_df is not None:
                htrend = self._trend_dir(higher_df)
                mtf_align = "aligned" if (direction == "long" and htrend > 0) or (direction == "short" and htrend < 0) else (
                    "conflict" if htrend != 0 else "neutral"
                )
                if ((direction == "long" and htrend < 0) or (direction == "short" and htrend > 0)) and not high_conf:
                    want_trade = False
                    mtf_conflict = True
                elif high_conf and htrend != 0 and mtf_align == "conflict":
                    mtf_align = "bypassed"

            # Meta-labeling filter.
            meta_prob = 0.0
            meta_blocked = False
            if want_trade and params.get("use_meta_filter") and not high_conf:
                from backend.ml.meta_model import latest_features, load_meta_model
                if symbol not in meta_cache:
                    sym_model = load_meta_model(symbol)
                    meta_cache[symbol] = sym_model if sym_model.is_trained else meta_default
                active_meta = meta_cache.get(symbol)
                if active_meta is not None and active_meta.is_trained:
                    meta_prob = active_meta.predict_proba(latest_features(df))
                    if meta_prob < float(params.get("meta_threshold", 0.5)):
                        want_trade = False
                        meta_blocked = True

            spread_bps = self.market.fetch_spread_bps(symbol) if want_trade else 0.0

            # Position gating — always refresh so reversals can exit even when entry filters block.
            skip_interval = self._capacity_freed_at is not None
            existing_pos = None
            is_add = False
            opposite_open = False
            reversal_closed = False
            with session_scope() as db:
                open_positions = BrokerBase.active_open_positions(
                    db, mode, market_type=market_type
                )
                open_symbols = {normalize_symbol(p.symbol) for p in open_positions}
                open_count = len(open_symbols)
                existing_pos = BrokerBase.find_open_position(db, mode, symbol, market_type)
                account = broker.get_account(db, prices)
                cash, equity = account.cash, account.equity
                trades_today = self._entry_trades_today(db, mode)
                last_trade_time = self._last_entry_time(db, mode)
                consecutive_losses = self._consecutive_losses(db, mode)
                drawdown_pct = (
                    (day_start_equity - equity) / day_start_equity * 100.0
                ) if day_start_equity > 0 else 0.0
                net_exp_pct = pf.net_exposure_pct(open_positions, prices, equity)

            if existing_pos and direction != "flat" and existing_pos.side != direction:
                if self._maybe_exit_on_reversal(
                    broker=broker,
                    mode=mode,
                    market_type=market_type,
                    symbol=symbol,
                    direction=direction,
                    confidence=confidence,
                    params=params,
                    prices=prices,
                    maker=maker,
                    sig_reason=sig.reason,
                ):
                    reversal_closed = True
                    skip_interval = True
                    with session_scope() as db:
                        open_positions = BrokerBase.active_open_positions(
                            db, mode, market_type=market_type
                        )
                        open_symbols = {normalize_symbol(p.symbol) for p in open_positions}
                        open_count = len(open_symbols)
                        existing_pos = None
                        account = broker.get_account(db, prices)
                        cash, equity = account.cash, account.equity
                        net_exp_pct = pf.net_exposure_pct(open_positions, prices, equity)
                else:
                    want_trade = False
                    opposite_open = True
                    self._log(
                        "info",
                        f"{symbol}: skipped — {existing_pos.side} open, signal is {direction}",
                    )
            elif existing_pos and existing_pos.side == direction:
                is_add = True

            if high_conf and want_trade:
                safety = RiskDecision(True, "high-confidence bypass (>50)")
                gate = RiskDecision(True, "high-confidence bypass (>50)")
            else:
                safety = risk.check_safety_rails(
                    consecutive_losses=consecutive_losses,
                    loss_streak_paused_until=self._loss_streak_paused_until,
                    api_errors=self._api_errors,
                    circuit_paused_until=self._circuit_paused_until,
                    spread_bps=spread_bps,
                    live_read_only=bool(params.get("live_read_only")),
                    mode=mode,
                ) if want_trade else None

                gate = risk.can_open(
                    confidence=confidence, equity=equity, day_start_equity=day_start_equity,
                    open_symbols=open_symbols, open_position_count=open_count,
                    trades_today=trades_today,
                    last_trade_time=last_trade_time, symbol=normalize_symbol(symbol),
                    skip_min_interval=skip_interval or is_add,
                    is_add_to_position=is_add,
                ) if want_trade and safety and safety.allowed else None
                if want_trade and safety and not safety.allowed:
                    gate = safety
                elif want_trade and gate and not gate.allowed and self.confidence_allows_trade(
                    confidence, float(params.get("signal_threshold", 60.0))
                ):
                    self._log("info", f"{symbol}: entry blocked — {gate.reason}")
                    if "drawdown" in gate.reason.lower():
                        today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
                        if self._drawdown_notified_date != today:
                            self._drawdown_notified_date = today
                            notify_drawdown_kill(drawdown_pct, equity)

            use_exchange_stops = bool(params.get("use_exchange_stops")) and mode == "live"

            # Portfolio sizing multiplier (Phase 2) + confidence scaling.
            size_mult = 1.0
            if want_trade:
                if high_conf:
                    size_mult = pf.confidence_multiplier(confidence, _HIGH_CONF_BYPASS)
                else:
                    size_mult *= pf.confidence_multiplier(
                        confidence, float(params.get("signal_threshold", 60.0))
                    )
                    if params.get("use_kelly"):
                        size_mult *= kelly_mult
                    if params.get("use_vol_target"):
                        rv = pf.realized_daily_vol_pct(df["close"].tail(60).tolist(), bars_per_day)
                        size_mult *= pf.vol_target_multiplier(float(params.get("vol_target_pct", 2.0)), rv)
                    if params.get("use_correlation_cap"):
                        size_mult *= pf.correlation_multiplier(open_count)
                    size_mult *= pf.drawdown_multiplier(drawdown_pct)
                    if params.get("use_meta_filter") and meta_prob > 0:
                        size_mult *= min(1.5, 0.5 + meta_prob)

            sizing = None
            sizing_blocked_reason: str | None = None
            if want_trade and gate and gate.allowed:
                sizing = risk.size_position(
                    price=sig_price(df), equity=equity, side=direction,
                    market_type=market_type, leverage=leverage, atr=atr_val,
                    size_multiplier=max(0.05, size_mult),
                )
                if sizing.allowed:
                    required = sizing.margin if market_type == "futures" else sizing.notional
                    if (
                        not high_conf
                        and not pf.net_exposure_allows(
                            net_exp_pct, direction, sizing.notional, equity,
                            float(params.get("net_exposure_limit_pct", 80.0)),
                        )
                    ):
                        sizing_blocked_reason = (
                            f"Net exposure limit ({float(params.get('net_exposure_limit_pct', 80.0)):.0f}%) would be exceeded"
                        )
                        sizing = None
                    elif required > cash:
                        if cash <= 0:
                            sizing_blocked_reason = "Insufficient cash for position"
                            sizing = None
                        else:
                            scale = cash / required
                            sizing.qty *= scale
                            sizing.notional *= scale
                            sizing.margin *= scale
                            if sizing.qty <= 0:
                                sizing_blocked_reason = "Insufficient cash for position"
                                sizing = None
                else:
                    sizing_blocked_reason = sizing.reason
                    sizing = None
                if sizing and is_add and existing_pos:
                    sizing_before_cap = sizing
                    sizing = self._cap_add_sizing(
                        sizing, existing_pos, sig_price(df), equity,
                        float(params.get("max_position_pct", 25.0)),
                        leverage, market_type,
                    )
                    if sizing is None and sizing_before_cap is not None:
                        sizing_blocked_reason = "Max position size reached (no room to add)"

            price_now = sig_price(df)
            breakdown = dict(sig.meta)
            breakdown.update({"strength": round(sig.strength, 3), "reason": sig.reason,
                              "strategy": strat.name, "regime": regime.as_dict() if regime else None,
                              "mtf_alignment": mtf_align, "meta_prob": round(meta_prob, 3),
                              "spread_bps": round(spread_bps, 2), "onchain_score": round(onchain_score, 4),
                              "high_confidence_bypass": high_conf})
            if sentiment_detail is not None:
                breakdown["sentiment"] = sentiment_detail.as_dict()

            # --- Persist signal (+ open position) in a short txn ---
            opened = False
            trade_is_add = False
            entry_price = price_now
            with session_scope() as db:
                signal = Signal(
                    symbol=symbol, price=price_now, direction=direction,
                    confidence=confidence,
                    ta_score=float(sig.meta.get("ta_score", 0.0)),
                    sentiment_score=sentiment_score, acted=False,
                    breakdown_json=json.dumps(breakdown),
                    features_json="{}", meta_prob=meta_prob, strategy=strat.name,
                    regime=regime.label if regime else "",
                )
                db.add(signal)
                db.flush()

                if sizing is not None and sizing.allowed:
                    existing = BrokerBase.find_open_position(db, mode, symbol, market_type)
                    if existing and existing.side == direction:
                        broker.add_to_position(
                            db, existing, qty=sizing.qty, price=price_now,
                            stop_loss=sizing.stop_loss, take_profit=sizing.take_profit,
                            confidence=confidence, signal_id=signal.id, atr=atr_val, maker=maker,
                        )
                        signal.acted = True
                        opened = True
                        trade_is_add = True
                        entry_price = existing.entry_price
                    elif existing is None:
                        position = broker.open_position(
                            db, symbol=symbol, side=direction, qty=sizing.qty, price=price_now,
                            stop_loss=sizing.stop_loss, take_profit=sizing.take_profit,
                            confidence=confidence, signal_id=signal.id, market_type=market_type,
                            leverage=leverage, margin=sizing.margin, strategy=strat.name,
                            atr=atr_val, maker=maker, use_exchange_stops=use_exchange_stops,
                        )
                        signal.acted = True
                        opened = True
                        entry_price = position.entry_price

                action_reason = self._resolve_action_reason(
                    acted=opened,
                    is_add=trade_is_add,
                    direction=direction,
                    spot_short_blocked=spot_short_blocked,
                    regime_veto=regime_veto,
                    mtf_conflict=mtf_conflict,
                    meta_blocked=meta_blocked,
                    opposite_open=opposite_open,
                    reversal_closed=reversal_closed,
                    safety=safety,
                    gate=gate,
                    sizing=sizing,
                    sizing_blocked_reason=sizing_blocked_reason,
                )
                breakdown["action_reason"] = action_reason
                signal.breakdown_json = json.dumps(breakdown)

            if opened and sizing is not None:
                trades_today += 1
                last_trade_time = dt.datetime.now(dt.timezone.utc)
                self._capacity_freed_at = None
                with session_scope() as db:
                    account = broker.get_account(db, prices)
                cash, equity = account.cash, account.equity
                lev_txt = f" {leverage:g}x" if market_type == "futures" else ""
                mp_txt = f" p={meta_prob:.2f}" if meta_prob > 0 else ""
                action = "ADD" if trade_is_add else "OPEN"
                self._log(
                    "trade",
                    f"{action} {direction.upper()}{lev_txt} {symbol} [{strat.name}] qty={sizing.qty:.6f} "
                    f"@ {entry_price:.4f} conf={confidence:.0f}%{mp_txt} ({mode}/{market_type})",
                )
                notify_trade(action, symbol, direction, entry_price, f"conf={confidence:.0f}%")

        # --- Final equity snapshot (short txn) ---
        with session_scope() as db:
            account = broker.get_account(db, prices)
            db.add(BalanceSnapshot(mode=mode, cash=account.cash, equity=account.equity))

        self.cycle_count += 1
        self.last_cycle_at = dt.datetime.now(dt.timezone.utc).isoformat()
        self.last_error = None
        return loop_iv

    # -- indicator helpers ------------------------------------------------
    @staticmethod
    def high_confidence_bypass(confidence: float) -> bool:
        return confidence > _HIGH_CONF_BYPASS

    @staticmethod
    def confidence_allows_trade(confidence: float, signal_threshold: float) -> bool:
        return confidence > _HIGH_CONF_BYPASS or confidence >= signal_threshold

    def _maybe_exit_on_reversal(
        self,
        *,
        broker,
        mode: str,
        market_type: str,
        symbol: str,
        direction: str,
        confidence: float,
        params: dict,
        prices: dict,
        maker: bool,
        sig_reason: str,
    ) -> bool:
        """Close an open position when the active strategy flips to the opposite side."""
        threshold = float(params.get("signal_threshold", 60.0))
        if direction == "flat":
            return False
        if not self.confidence_allows_trade(confidence, threshold):
            return False
        if not params.get("use_signal_reversal_exit", True) and not self.high_confidence_bypass(confidence):
            return False
        exit_price = prices.get(symbol)
        if exit_price is None:
            return False
        closed_side = None
        with session_scope() as db:
            pos = BrokerBase.find_open_position(db, mode, symbol, market_type)
            if not pos or pos.side == direction:
                return False
            if getattr(pos, "strategy", "") == "nco_launch":
                return False
            closed_side = pos.side
            broker.close_position(db, pos, exit_price, "trend_reversal", maker=maker)
        self._log(
            "trade",
            f"REVERSAL CLOSE {closed_side.upper()} {symbol} @ {exit_price:.4f} "
            f"→ signal {direction} ({sig_reason})",
        )
        self._capacity_freed_at = dt.datetime.now(dt.timezone.utc)
        return True

    def _maybe_exit_on_thesis_break(
        self,
        *,
        broker,
        mode: str,
        market_type: str,
        symbol: str,
        score: float,
        params: dict,
        prices: dict,
        maker: bool,
    ) -> bool:
        """Close a long-term hold when research score falls below the hold floor."""
        floor = float(params.get("hold_exit_score", 38.0))
        if score >= floor:
            return False
        exit_price = prices.get(symbol)
        if exit_price is None:
            return False
        with session_scope() as db:
            pos = BrokerBase.find_open_position(db, mode, symbol, market_type)
            if not pos or pos.side != "long":
                return False
            if getattr(pos, "strategy", "") == "nco_launch":
                return False
            broker.close_position(db, pos, exit_price, "thesis_exit", maker=maker)
        self._log(
            "trade",
            f"THESIS EXIT {symbol} @ {exit_price:.4f} (research score {score:.0f} < {floor:.0f})",
        )
        self._capacity_freed_at = dt.datetime.now(dt.timezone.utc)
        return True

    @staticmethod
    def _resolve_action_reason(
        *,
        acted: bool,
        is_add: bool,
        direction: str,
        spot_short_blocked: bool,
        regime_veto: bool,
        mtf_conflict: bool,
        meta_blocked: bool,
        opposite_open: bool,
        reversal_closed: bool = False,
        safety,
        gate,
        sizing,
        sizing_blocked_reason: str | None,
    ) -> str:
        if acted:
            return "Opened after trend reversal" if reversal_closed and not is_add else (
                "Added to existing position" if is_add else "Trade opened"
            )
        if direction == "flat":
            return "No trade direction (signal flat)"
        if reversal_closed:
            if spot_short_blocked:
                return "Trend reversal exit; spot mode blocks new short"
            if regime_veto:
                return "Trend reversal exit; regime filter blocks new entry"
            if mtf_conflict:
                return "Trend reversal exit; higher timeframe blocks new entry"
            if meta_blocked:
                return "Trend reversal exit; meta filter blocks new entry"
            if safety is not None and not safety.allowed:
                return f"Trend reversal exit; {safety.reason}"
            if gate is not None and not gate.allowed:
                return f"Trend reversal exit; {gate.reason}"
            if sizing_blocked_reason:
                return f"Trend reversal exit; {sizing_blocked_reason}"
            return "Trend reversal exit"
        if regime_veto:
            return "Regime filter — strategy not suited to current market"
        if spot_short_blocked:
            return "Spot mode — short signals ignored"
        if mtf_conflict:
            return "Higher timeframe conflicts with signal direction"
        if meta_blocked:
            return "Meta filter probability below threshold"
        if opposite_open:
            return "Opposite side already open — enable trend reversal exit in calibration"
        if safety is not None and not safety.allowed:
            return safety.reason
        if gate is not None and not gate.allowed:
            return gate.reason
        if sizing_blocked_reason:
            return sizing_blocked_reason
        if sizing is not None and not sizing.allowed:
            return sizing.reason
        if gate is None and safety is not None and safety.allowed:
            return "Risk gate not evaluated"
        return "Not executed"

    @staticmethod
    def _cap_add_sizing(sizing, existing, price: float, equity: float, max_position_pct: float, leverage: float, market_type: str):
        """Scale an add-down so total symbol exposure stays within max position %."""
        if sizing is None or not sizing.allowed:
            return sizing
        lev = leverage if market_type == "futures" else 1.0
        max_notional = equity * (max_position_pct / 100.0) * lev
        current_notional = existing.qty * price
        room = max_notional - current_notional
        if room <= 0:
            return None
        if sizing.notional > room:
            scale = room / sizing.notional
            sizing.qty *= scale
            sizing.notional = room
            sizing.margin *= scale
            if sizing.qty <= 0:
                return None
        return sizing

    @staticmethod
    def _atr(df) -> float:
        from backend.analysis import indicators as ind
        try:
            a = ind.atr(df["high"], df["low"], df["close"]).iloc[-1]
            return float(a) if a == a else 0.0  # NaN check
        except Exception:  # noqa: BLE001
            return 0.0

    @staticmethod
    def _trend_dir(df) -> int:
        from backend.analysis import indicators as ind
        try:
            ema = ind.ema(df["close"], 50)
            if len(ema) < 6:
                return 0
            slope = float(ema.iloc[-1] - ema.iloc[-5])
            return 1 if slope > 0 else (-1 if slope < 0 else 0)
        except Exception:  # noqa: BLE001
            return 0

    # -- position management ----------------------------------------------
    def _manage_open_positions(
        self, db, broker, prices, params, tf_hours: float, strategy_name: str = "",
    ) -> None:
        use_trailing = bool(params.get("use_trailing_stop"))
        trail_mult = float(params.get("trailing_atr_mult", 2.5))
        breakeven_r = float(params.get("breakeven_at_r", 0.0))
        use_partial = bool(params.get("use_partial_tp"))
        partial_pct = float(params.get("partial_tp_pct", 50.0)) / 100.0
        max_hold_hours = float(params.get("max_hold_hours", 0.0))
        if strategy_name == "scalping" or params.get("strategy") == "scalping":
            max_hold_hours = float(params.get("scalping_max_hold_minutes", 120)) / 60.0
        maker = bool(params.get("use_maker_orders"))
        now = dt.datetime.now(dt.timezone.utc)

        for pos in broker.open_positions(db, broker.mode):
            if getattr(pos, "strategy", "") == "nco_launch":
                continue
            price = prices.get(pos.symbol)
            if price is None:
                continue

            atr = pos.atr_at_entry or 0.0
            risk_per_unit = abs(pos.entry_price - pos.initial_stop) if pos.initial_stop else (
                atr * float(params.get("atr_stop_mult", 2.0)) if atr else 0.0)

            # Accrue perpetual funding on open futures legs.
            if pos.market_type == "futures":
                try:
                    fr = self.market.fetch_funding_rate(pos.symbol)
                    notional = pos.entry_price * pos.qty
                    sign = 1.0 if pos.side == "long" else -1.0
                    cycle_hours = max(tf_hours, 1.0 / 60.0)
                    pos.funding_accrued = float(getattr(pos, "funding_accrued", 0.0) or 0.0)
                    pos.funding_accrued += sign * fr * notional * (cycle_hours / 8.0)
                except Exception:  # noqa: BLE001
                    pass

            # Track the extreme favourable price for trailing.
            if pos.side == "long":
                pos.extreme_price = max(pos.extreme_price or pos.entry_price, price)
            else:
                pos.extreme_price = min(pos.extreme_price or pos.entry_price, price)

            # Move stop to breakeven after +Nx risk.
            if breakeven_r > 0 and risk_per_unit > 0:
                if pos.side == "long" and price >= pos.entry_price + breakeven_r * risk_per_unit:
                    pos.stop_loss = max(pos.stop_loss, pos.entry_price)
                elif pos.side == "short" and price <= pos.entry_price - breakeven_r * risk_per_unit:
                    pos.stop_loss = pos.entry_price if not pos.stop_loss else min(pos.stop_loss, pos.entry_price)

            # ATR trailing stop.
            if use_trailing and atr > 0:
                if pos.side == "long":
                    trail = pos.extreme_price - trail_mult * atr
                    if trail > pos.stop_loss:
                        pos.stop_loss = trail
                else:
                    trail = pos.extreme_price + trail_mult * atr
                    if pos.stop_loss == 0 or trail < pos.stop_loss:
                        pos.stop_loss = trail

            # Partial take-profit: bank part of the position at the first target.
            if use_partial and not pos.partial_done and pos.take_profit:
                hit = (pos.side == "long" and price >= pos.take_profit) or \
                      (pos.side == "short" and price <= pos.take_profit)
                if hit:
                    broker.close_partial(db, pos, price, pos.qty * partial_pct, "take_profit", maker=maker)
                    pos.stop_loss = pos.entry_price  # protect remainder at breakeven
                    self._log("trade", f"PARTIAL {pos.side.upper()} {pos.symbol} {partial_pct*100:.0f}% "
                                       f"@ {price:.4f} (banked, trailing rest)")

            # Full-exit checks.
            reason = None
            if pos.side == "long":
                if pos.liquidation_price and price <= pos.liquidation_price:
                    reason = "liquidation"
                elif pos.stop_loss and price <= pos.stop_loss:
                    reason = "stop_loss"
                elif pos.take_profit and not use_partial and price >= pos.take_profit:
                    reason = "take_profit"
            else:
                if pos.liquidation_price and price >= pos.liquidation_price:
                    reason = "liquidation"
                elif pos.stop_loss and price >= pos.stop_loss:
                    reason = "stop_loss"
                elif pos.take_profit and not use_partial and price <= pos.take_profit:
                    reason = "take_profit"

            if reason is None and max_hold_hours > 0 and pos.opened_at:
                opened = pos.opened_at if pos.opened_at.tzinfo else pos.opened_at.replace(tzinfo=dt.timezone.utc)
                if (now - opened).total_seconds() / 3600.0 >= max_hold_hours:
                    reason = "time_exit"

            if reason:
                broker.close_position(db, pos, price, reason, maker=maker)
                self._log(
                    "trade",
                    f"CLOSE {pos.side.upper()} {pos.symbol} @ {price:.4f} reason={reason} "
                    f"pnl={pos.realized_pnl:.2f}",
                )
                notify_trade("CLOSE", pos.symbol, pos.side, price, f"{reason} pnl={pos.realized_pnl:.2f}")
                if pos.realized_pnl < 0:
                    self._on_loss(params, broker.mode)
                else:
                    self._loss_streak_paused_until = None

    def _exit_reason(self, db, position_id: int) -> str:
        row = db.scalars(
            select(Trade)
            .where(Trade.position_id == position_id, Trade.kind == "exit")
            .order_by(Trade.created_at.desc())
            .limit(1)
        ).first()
        return row.reason if row else ""

    def _consecutive_losses(self, db, mode: str) -> int:
        recent = db.scalars(
            select(Position).where(Position.mode == mode, Position.status == "closed")
            .order_by(Position.closed_at.desc()).limit(20)
        ).all()
        streak = 0
        for p in recent:
            if self._exit_reason(db, p.id) == "manual":
                break
            if p.realized_pnl < 0:
                streak += 1
            else:
                break
        return streak

    def _maybe_trip_circuit(self, params: dict) -> None:
        limit = int(params.get("max_api_errors", 5) or 5)
        if self._api_errors >= limit:
            mins = int(params.get("api_error_cooldown_minutes", 15) or 15)
            self._circuit_paused_until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=mins)
            msg = f"API circuit breaker tripped for {mins}m after {self._api_errors} errors"
            self._log("warn", msg)
            notify_circuit_breaker(msg)

    def _on_loss(self, params: dict, mode: str) -> None:
        limit = int(params.get("max_consecutive_losses", 3) or 3)
        if limit <= 0:
            return
        with session_scope() as db:
            streak = self._consecutive_losses(db, mode)
        if streak >= limit:
            mins = int(params.get("loss_streak_cooldown_minutes", 120) or 120)
            self._loss_streak_paused_until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=mins)
            self._log("warn", f"Loss streak cooldown {mins}m after {streak} consecutive losses")

    def _day_start_equity(self, db, mode: str, current_equity: float) -> float:
        start, _ = self._today_bounds()
        row = db.scalars(
            select(BalanceSnapshot)
            .where(BalanceSnapshot.mode == mode, BalanceSnapshot.created_at >= start)
            .order_by(BalanceSnapshot.created_at.asc())
            .limit(1)
        ).first()
        return row.equity if row else current_equity

    def _entry_trades_today(self, db, mode: str) -> int:
        start, _ = self._today_bounds()
        count = db.scalar(
            select(func.count(Trade.id)).where(
                Trade.mode == mode, Trade.kind == "entry", Trade.created_at >= start
            )
        )
        return int(count or 0)

    def _last_entry_time(self, db, mode: str):
        row = db.scalars(
            select(Trade)
            .where(Trade.mode == mode, Trade.kind == "entry")
            .order_by(Trade.created_at.desc())
            .limit(1)
        ).first()
        return row.created_at if row else None

    @staticmethod
    def _today_bounds():
        now = dt.datetime.now(dt.timezone.utc)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, now


# Singleton accessor
_engine: Optional[TradingEngine] = None
_engine_lock = threading.Lock()


def get_engine() -> TradingEngine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = TradingEngine()
        return _engine
