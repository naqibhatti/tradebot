"""Event-driven backtest simulator (Phase 0).

Replays historical OHLCV bar-by-bar through a strategy's signal series, applying
the same fee + slippage model as the live paper broker plus the Phase-1 exit
logic (ATR stop/target, trailing stop, breakeven, partial take-profit, time
exit). One position per symbol at a time, mirroring the live engine.

Not a vectorized approximation of P&L — it simulates each fill so results line
up with live paper trading.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd

from backend.backtest.metrics import compute_metrics
from backend.config import MAKER_FEE, TAKER_FEE
from backend.strategies.base import Strategy, get_strategy
from backend.trading import portfolio as pf

PAPER_SLIPPAGE = 0.0005

# Approximate number of bars per year for annualization.
_BARS_PER_YEAR = {
    "1m": 525_600, "3m": 175_200, "5m": 105_120, "15m": 35_040, "30m": 17_520,
    "1h": 8_760, "2h": 4_380, "4h": 2_190, "6h": 1_460, "8h": 1_095,
    "12h": 730, "1d": 365, "1w": 52,
}

_TF_HOURS = {
    "1m": 1 / 60, "3m": 3 / 60, "5m": 5 / 60, "15m": 15 / 60, "30m": 30 / 60,
    "1h": 1, "2h": 2, "4h": 4, "6h": 6, "8h": 8, "12h": 12, "1d": 24, "1w": 168,
}


@dataclass
class BacktestResult:
    symbol: str
    strategy: str
    timeframe: str
    metrics: Dict = field(default_factory=dict)
    equity_curve: List[Dict] = field(default_factory=list)
    trades: List[Dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "strategy": self.strategy,
            "timeframe": self.timeframe,
            "metrics": self.metrics,
            "equity_curve": self.equity_curve,
            "trades": self.trades[-200:],  # cap payload
        }


class Backtester:
    def __init__(self, params: Optional[Dict] = None, timeframe: str = "1h") -> None:
        self.p = params or {}
        self.timeframe = timeframe
        self.fee = MAKER_FEE if self.p.get("use_maker_orders") else TAKER_FEE
        self.slip = 0.0 if self.p.get("use_maker_orders") else PAPER_SLIPPAGE

    def run(self, df: pd.DataFrame, strategy: Strategy, symbol: str = "?", curve_max_points: int = 400) -> BacktestResult:
        p = self.p
        allow_short = bool(p.get("allow_short", p.get("market_type") == "futures"))
        threshold = float(p.get("signal_threshold", 60.0))
        risk_pct = float(p.get("risk_per_trade_pct", 2.0)) / 100.0
        max_pos_pct = float(p.get("max_position_pct", 25.0)) / 100.0
        leverage = float(p.get("leverage", 1.0)) if p.get("market_type") == "futures" else 1.0
        atr_stop_mult = float(p.get("atr_stop_mult", 2.0))
        atr_target_mult = float(p.get("atr_target_mult", 3.0))
        use_atr = bool(p.get("use_atr_exits", True))
        use_trailing = bool(p.get("use_trailing_stop", True))
        trail_mult = float(p.get("trailing_atr_mult", 2.5))
        breakeven_r = float(p.get("breakeven_at_r", 1.0))
        use_partial = bool(p.get("use_partial_tp", True))
        partial_pct = float(p.get("partial_tp_pct", 50.0)) / 100.0
        sl_pct = float(p.get("stop_loss_pct", 3.0)) / 100.0
        tp_pct = float(p.get("take_profit_pct", 6.0)) / 100.0
        max_hold_hours = float(p.get("max_hold_hours", 0.0))
        tf_hours = _TF_HOURS.get(self.timeframe, 1.0)
        max_hold_bars = int(max_hold_hours / tf_hours) if max_hold_hours > 0 else 0

        equity = float(p.get("starting_equity", 10_000.0))

        from backend.analysis import indicators as ind
        atr_series = ind.atr(df["high"], df["low"], df["close"]).bfill().fillna(0.0)
        sig = strategy.signal_series(df, allow_short=allow_short)

        closes = df["close"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        atrs = atr_series.to_numpy(dtype=float)
        sigs = sig.reindex(df.index).fillna(0.0).to_numpy(dtype=float)
        index = df.index

        pos = None  # dict with side, qty, entry, stop, target, initial_risk, extreme, bars, partial_done, risk_amt
        trades: List[Dict] = []
        curve: List[Dict] = []

        def fee_of(notional: float) -> float:
            return abs(notional) * self.fee

        for i in range(len(df)):
            price = closes[i]
            hi = highs[i]
            lo = lows[i]
            atr = atrs[i] if atrs[i] > 0 else price * sl_pct

            # ---- manage open position ----
            if pos is not None:
                pos["bars"] += 1
                exit_price = None
                reason = None
                if pos["side"] == "long":
                    pos["extreme"] = max(pos["extreme"], hi)
                    # trailing stop
                    if use_trailing:
                        trail = pos["extreme"] - trail_mult * atr
                        if trail > pos["stop"]:
                            pos["stop"] = trail
                    # breakeven
                    if breakeven_r > 0 and hi >= pos["entry"] + breakeven_r * pos["risk_per_unit"]:
                        pos["stop"] = max(pos["stop"], pos["entry"])
                    # partial TP
                    if use_partial and not pos["partial_done"] and pos["target"] and hi >= pos["target"]:
                        qclose = pos["qty"] * partial_pct
                        fill = pos["target"] * (1 - self.slip)
                        pnl = (fill - pos["entry"]) * qclose - fee_of(fill * qclose)
                        equity += pnl
                        trades.append(_trade(index[i], pos, fill, qclose, pnl, "partial_tp", self.fee))
                        pos["qty"] -= qclose
                        pos["partial_done"] = True
                    # stop / target / time
                    if lo <= pos["stop"]:
                        exit_price, reason = pos["stop"] * (1 - self.slip), "stop_loss"
                    elif not use_partial and pos["target"] and hi >= pos["target"]:
                        exit_price, reason = pos["target"] * (1 - self.slip), "take_profit"
                    elif max_hold_bars and pos["bars"] >= max_hold_bars:
                        exit_price, reason = price * (1 - self.slip), "time_exit"
                else:  # short
                    pos["extreme"] = min(pos["extreme"], lo)
                    if use_trailing:
                        trail = pos["extreme"] + trail_mult * atr
                        if trail < pos["stop"]:
                            pos["stop"] = trail
                    if breakeven_r > 0 and lo <= pos["entry"] - breakeven_r * pos["risk_per_unit"]:
                        pos["stop"] = min(pos["stop"], pos["entry"])
                    if use_partial and not pos["partial_done"] and pos["target"] and lo <= pos["target"]:
                        qclose = pos["qty"] * partial_pct
                        fill = pos["target"] * (1 + self.slip)
                        pnl = (pos["entry"] - fill) * qclose - fee_of(fill * qclose)
                        equity += pnl
                        trades.append(_trade(index[i], pos, fill, qclose, pnl, "partial_tp", self.fee))
                        pos["qty"] -= qclose
                        pos["partial_done"] = True
                    if hi >= pos["stop"]:
                        exit_price, reason = pos["stop"] * (1 + self.slip), "stop_loss"
                    elif not use_partial and pos["target"] and lo <= pos["target"]:
                        exit_price, reason = pos["target"] * (1 + self.slip), "take_profit"
                    elif max_hold_bars and pos["bars"] >= max_hold_bars:
                        exit_price, reason = price * (1 + self.slip), "time_exit"

                if exit_price is not None:
                    if pos["side"] == "long":
                        pnl = (exit_price - pos["entry"]) * pos["qty"] - fee_of(exit_price * pos["qty"])
                    else:
                        pnl = (pos["entry"] - exit_price) * pos["qty"] - fee_of(exit_price * pos["qty"])
                    equity += pnl
                    trades.append(_trade(index[i], pos, exit_price, pos["qty"], pnl, reason, self.fee))
                    pos = None

            # ---- exit on weak / flat signal (long-term hold) ----
            exit_weak = float(p.get("exit_signal_threshold", p.get("hold_exit_score", 0.0)))
            if exit_weak > 0 and pos is not None and pos["side"] == "long":
                conf = abs(sigs[i]) * 100.0
                if conf < exit_weak:
                    exit_price = price * (1 - self.slip)
                    pnl = (exit_price - pos["entry"]) * pos["qty"] - fee_of(exit_price * pos["qty"])
                    equity += pnl
                    trades.append(_trade(index[i], pos, exit_price, pos["qty"], pnl, "thesis_exit", self.fee))
                    pos = None

            # ---- entry ----
            if pos is None:
                s = sigs[i]
                conf = abs(s) * 100.0
                if conf >= threshold and price > 0:
                    side = "long" if s > 0 else ("short" if (s < 0 and allow_short) else None)
                    if side:
                        if use_atr:
                            risk_per_unit = atr_stop_mult * atr
                            target_dist = atr_target_mult * atr
                        else:
                            risk_per_unit = price * sl_pct
                            target_dist = price * tp_pct
                        if risk_per_unit > 0:
                            entry = price * (1 + self.slip) if side == "long" else price * (1 - self.slip)
                            conf_mult = pf.confidence_multiplier(conf, threshold)
                            risk_amt = equity * risk_pct * conf_mult
                            qty = risk_amt / risk_per_unit
                            # notional cap
                            max_notional = equity * max_pos_pct * leverage
                            if qty * entry > max_notional:
                                qty = max_notional / entry
                            entry_fee = fee_of(entry * qty)
                            equity -= entry_fee
                            if side == "long":
                                stop = entry - risk_per_unit
                                target = entry + target_dist
                            else:
                                stop = entry + risk_per_unit
                                target = entry - target_dist
                            pos = {
                                "side": side, "qty": qty, "entry": entry, "stop": stop,
                                "target": target, "risk_per_unit": risk_per_unit,
                                "risk_amt": risk_amt, "extreme": entry, "bars": 0,
                                "partial_done": False, "entry_time": index[i],
                                "entry_fee": entry_fee,
                            }
                            trades.append({
                                "time": _iso(index[i]), "side": side, "kind": "entry",
                                "price": round(entry, 6), "qty": round(qty, 8),
                                "reason": "signal", "pnl": 0.0, "r": 0.0, "fee": round(entry_fee, 4),
                            })

            # mark-to-market equity
            mtm = equity
            if pos is not None:
                if pos["side"] == "long":
                    mtm += (price - pos["entry"]) * pos["qty"]
                else:
                    mtm += (pos["entry"] - price) * pos["qty"]
            curve.append({"time": _iso(index[i]), "equity": round(mtm, 2)})

        equities = [c["equity"] for c in curve] or [equity]
        exit_trades = [t for t in trades if t["kind"] == "exit"]
        metrics = compute_metrics(
            equities, exit_trades,
            bars_per_year=_BARS_PER_YEAR.get(self.timeframe, 8760.0),
            starting_equity=float(p.get("starting_equity", 10_000.0)),
        )
        # thin the curve for payload (max ~400 points); study scripts pass curve_max_points=0 for full series
        step = 1 if curve_max_points <= 0 else max(1, len(curve) // curve_max_points)
        thin_curve = curve[::step]
        return BacktestResult(
            symbol=symbol, strategy=strategy.name, timeframe=self.timeframe,
            metrics=metrics, equity_curve=thin_curve, trades=trades,
        )


def _iso(ts) -> str:
    try:
        return pd.Timestamp(ts).isoformat()
    except Exception:  # noqa: BLE001
        return str(ts)


def _trade(ts, pos, fill, qty, pnl, reason, fee) -> Dict:
    risk = pos["risk_per_unit"] * qty
    r = (pnl / risk) if risk > 0 else 0.0
    return {
        "time": _iso(ts), "side": pos["side"], "kind": "exit",
        "price": round(fill, 6), "qty": round(qty, 8), "reason": reason,
        "pnl": round(pnl, 4), "r": round(r, 3), "fee": round(abs(fill * qty) * fee, 4),
    }


def walk_forward(df: pd.DataFrame, strategy_name: str, params: Dict, timeframe: str = "1h",
                 folds: int = 4) -> Dict:
    """Split the sample into ``folds`` sequential out-of-sample segments and
    report per-fold metrics + an aggregate. Guards against a result that only
    works on one lucky period.
    """
    strategy = get_strategy(strategy_name)
    n = len(df)
    if n < folds * 50:
        folds = max(1, n // 100)
    fold_size = n // max(1, folds)
    results = []
    for k in range(folds):
        start = k * fold_size
        end = n if k == folds - 1 else (k + 1) * fold_size
        seg = df.iloc[start:end]
        if len(seg) < 50:
            continue
        res = Backtester(params, timeframe).run(seg, strategy, "walk")
        results.append({"fold": k + 1, "bars": len(seg), "metrics": res.metrics})
    sharpes = [r["metrics"]["sharpe"] for r in results] or [0.0]
    returns = [r["metrics"]["total_return_pct"] for r in results] or [0.0]
    return {
        "folds": results,
        "avg_sharpe": round(sum(sharpes) / len(sharpes), 2),
        "avg_return_pct": round(sum(returns) / len(returns), 2),
        "positive_folds": sum(1 for r in returns if r > 0),
        "total_folds": len(results),
    }
