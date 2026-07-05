#!/usr/bin/env python3
"""Sweep signal_threshold (confidence) for futures demo backtests over ~6 months."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.backtest.engine import Backtester
from backend.config import get_settings
from backend.data.market_data import get_market_data
from backend.storage.db import session_scope
from backend.storage.models import SettingsProfile
from backend.strategies import get_strategy

MONTHS = 6
DEFAULT_LEVELS = [25, 40, 45, 50, 55, 60, 65, 70, 75, 80]


def _bars_for_months(tf: str, months: int) -> int:
    hours = months * 30 * 24
    per_bar = {"1m": 1 / 60, "5m": 5 / 60, "15m": 15 / 60, "1h": 1, "4h": 4, "1d": 24}.get(tf, 1)
    return int(hours / per_bar) + 50


def _load_data(md, symbols: List[str], tf: str, bars: int) -> Dict[str, object]:
    data: Dict[str, object] = {}
    for sym in symbols:
        try:
            df = md.fetch_ohlcv_history(sym, tf, bars=bars)
            if len(df) >= 200:
                data[sym] = df
                print(f"  Loaded {sym}: {len(df)} bars ({tf})", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"  Skip {sym} ({tf}): {exc}", file=sys.stderr)
    return data


def run_sweep(
    *,
    strategy_name: str,
    tf: str,
    levels: List[float],
    base_params: dict,
    symbols: List[str],
    md,
) -> dict:
    bars = _bars_for_months(tf, MONTHS)
    strategy = get_strategy(strategy_name)
    print(f"\n=== {strategy_name} @ {tf} ({MONTHS}mo, {bars} bars) ===", file=sys.stderr)
    data = _load_data(md, symbols, tf, bars)
    if not data:
        return {"error": f"No OHLCV for {strategy_name}/{tf}"}

    results = []
    for threshold in levels:
        params = dict(base_params)
        params["signal_threshold"] = float(threshold)
        bt = Backtester(params, timeframe=tf)

        sym_rows = []
        total_trades = 0
        total_wins = 0
        total_pnl = 0.0
        returns_pct = []

        for sym, df in data.items():
            res = bt.run(df, strategy, sym, curve_max_points=0)
            m = res.metrics
            n = int(m.get("num_trades") or 0)
            wr = float(m.get("win_rate_pct") or 0)
            wins = round(n * wr / 100.0) if n else 0
            total_trades += n
            total_wins += wins
            pnl = float(m.get("net_pnl") or 0)
            total_pnl += pnl
            ret = float(m.get("total_return_pct") or 0)
            returns_pct.append(ret)
            sym_rows.append({
                "symbol": sym,
                "trades": n,
                "win_rate_pct": m.get("win_rate_pct"),
                "return_pct": m.get("total_return_pct"),
                "net_pnl": m.get("net_pnl"),
                "max_drawdown_pct": m.get("max_drawdown_pct"),
                "sharpe": m.get("sharpe"),
            })

        n_sym = len(returns_pct)
        agg_wr = (total_wins / total_trades * 100.0) if total_trades else 0.0
        mean_ret = sum(returns_pct) / n_sym if n_sym else 0.0
        profitable = sum(1 for r in returns_pct if r > 0)

        agg = {
            "symbols_tested": n_sym,
            "total_trades": total_trades,
            "hit_rate_pct": round(agg_wr, 1),
            "mean_return_pct": round(mean_ret, 2),
            "median_return_pct": round(sorted(returns_pct)[n_sym // 2], 2) if returns_pct else 0,
            "total_net_pnl_usd": round(total_pnl, 2),
            "profitable_symbols": profitable,
            "avg_trades_per_symbol": round(total_trades / n_sym, 1) if n_sym else 0,
        }
        results.append({
            "confidence_threshold": threshold,
            "aggregate": agg,
            "by_symbol": sym_rows,
        })
        print(
            f"  thr={threshold:>4.0f}  trades={total_trades:>4}  hit={agg_wr:5.1f}%  "
            f"mean={mean_ret:+6.2f}%  pnl=${total_pnl:+,.0f}  profitable={profitable}/{n_sym}",
            file=sys.stderr,
        )

    return {
        "strategy": strategy_name,
        "timeframe": tf,
        "bars_per_symbol": bars,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Futures confidence-threshold backtest sweep")
    parser.add_argument("--strategy", default=None, help="Strategy or comma-list (default: profile)")
    parser.add_argument("--timeframe", default=None, help="Timeframe or comma-list (default: profile/1h)")
    parser.add_argument("--levels", default=None, help="Comma-separated thresholds, e.g. 50,55,60")
    parser.add_argument("--compact", action="store_true", help="Summary table only (no JSON)")
    args = parser.parse_args()
    levels = [float(x) for x in args.levels.split(",")] if args.levels else DEFAULT_LEVELS

    settings = get_settings()
    with session_scope() as db:
        profile = db.get(SettingsProfile, 1)
        base_params = profile.as_dict() if profile else {}

    default_tf = settings.timeframe or "1h"
    default_strat = base_params.get("strategy", "ensemble")
    strategies = [s.strip() for s in (args.strategy or default_strat).split(",") if s.strip()]
    timeframes = [t.strip() for t in (args.timeframe or default_tf).split(",") if t.strip()]

    base_params["market_type"] = "futures"
    base_params["allow_short"] = True
    base_params["starting_equity"] = float(settings.paper_balance)
    symbols = list(settings.symbols)
    md = get_market_data()

    sweeps = []
    for strat in strategies:
        for tf in timeframes:
            sweeps.append(run_sweep(
                strategy_name=strat,
                tf=tf,
                levels=levels,
                base_params=base_params,
                symbols=symbols,
                md=md,
            ))

    # Compact summary table to stderr
    print("\n========== SUMMARY ==========", file=sys.stderr)
    print(f"{'strategy':<12} {'tf':<4} {'thr':>4} {'trades':>6} {'hit%':>6} {'mean%':>8} {'pnl':>10} {'win_sym':>8}", file=sys.stderr)
    for sw in sweeps:
        if sw.get("error"):
            continue
        for row in sw["results"]:
            a = row["aggregate"]
            print(
                f"{sw['strategy']:<12} {sw['timeframe']:<4} {row['confidence_threshold']:>4.0f} "
                f"{a['total_trades']:>6} {a['hit_rate_pct']:>5.1f}% {a['mean_return_pct']:>+7.2f}% "
                f"${a['total_net_pnl_usd']:>+9,.0f} {a['profitable_symbols']:>3}/{a['symbols_tested']:<3}",
                file=sys.stderr,
            )

    if args.compact:
        return

    out = {
        "meta": {
            "period_months": MONTHS,
            "market_type": "futures",
            "leverage": base_params.get("leverage"),
            "starting_equity_per_symbol": base_params["starting_equity"],
            "symbols": symbols,
            "levels": levels,
        },
        "sweeps": sweeps,
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
