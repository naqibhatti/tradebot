#!/usr/bin/env python3
"""Multi-symbol probabilistic return study ($2000 start, expanded KuCoin universe)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.backtest.engine import Backtester, walk_forward
from backend.config import get_settings
from backend.data.market_data import get_market_data
from backend.ml.meta_model import period_to_bars
from backend.strategies import get_strategy, list_strategies
from backend.trading.calibration import LONG_TERM_HOLD_PRESET, SCALPING_FUTURES_PRESET

STARTING_EQUITY = 2000.0
TOP_SYMBOLS = int(os.environ.get("STUDY_TOP_SYMBOLS", "40"))

SPOT_PARAMS: Dict = {
    "starting_equity": STARTING_EQUITY,
    "market_type": "spot",
    "leverage": 1.0,
    "allow_short": False,
    "signal_threshold": 60.0,
    "risk_per_trade_pct": 2.0,
    "max_position_pct": 25.0,
    "stop_loss_pct": 4.0,
    "take_profit_pct": 8.0,
    "use_regime_filter": True,
    "use_atr_exits": True,
    "atr_stop_mult": 2.5,
    "atr_target_mult": 4.0,
    "use_trailing_stop": True,
    "trailing_atr_mult": 2.5,
    "use_partial_tp": True,
    "partial_tp_pct": 50.0,
    "max_hold_hours": 72.0,
    "use_maker_orders": True,
    "max_trades_per_day": 8,
}

HORIZONS = {
    "1_day": {"label": "1 day", "days": 1},
    "1_week": {"label": "1 week", "days": 7},
    "1_month": {"label": "1 month", "days": 30},
    "1_year": {"label": "1 year", "days": 365},
}

_TF_DEFAULT = {
    "scalping": "5m",
    "long_term_hold": "1d",
}

_STRATEGY_PARAMS = {
    "scalping": {**SCALPING_FUTURES_PRESET, "starting_equity": STARTING_EQUITY, "allow_short": True},
    "long_term_hold": {**LONG_TERM_HOLD_PRESET, "starting_equity": STARTING_EQUITY, "allow_short": False},
    "ensemble": {**SPOT_PARAMS, "signal_threshold": 35.0},
}

# Extra liquid alts beyond .env.example (merged with exchange top list).
_EXTRA_SYMBOLS = [
    "BNB/USDT", "TRX/USDT", "TON/USDT", "SHIB/USDT", "BCH/USDT", "UNI/USDT",
    "APT/USDT", "FIL/USDT", "ICP/USDT", "ARB/USDT", "OP/USDT", "INJ/USDT",
    "SUI/USDT", "SEI/USDT", "PEPE/USDT", "WIF/USDT", "FET/USDT", "RENDER/USDT",
    "TIA/USDT", "STX/USDT", "IMX/USDT", "AAVE/USDT", "MKR/USDT", "GRT/USDT",
    "ALGO/USDT", "VET/USDT", "HBAR/USDT", "XLM/USDT", "ETC/USDT", "MATIC/USDT",
]


def _all_symbols(md) -> List[str]:
    settings = get_settings()
    seen: set[str] = set()
    out: List[str] = []

    def add(sym: str) -> None:
        sym = sym.strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)

    for sym in settings.symbols:
        add(sym)
    example = ROOT / ".env.example"
    if example.exists():
        for line in example.read_text().splitlines():
            if line.startswith("TRADEBOT_SYMBOLS="):
                for sym in line.split("=", 1)[1].split(","):
                    add(sym)
    for sym in _EXTRA_SYMBOLS:
        add(sym)
    try:
        for sym in md.list_top_usdt_symbols(TOP_SYMBOLS):
            add(sym)
    except Exception as exc:  # noqa: BLE001
        print(f"Warning: could not fetch top symbols: {exc}", file=sys.stderr)
    return out


def _rolling_horizon_returns(equity: List[float], horizon_bars: int) -> List[float]:
    if len(equity) < horizon_bars + 1:
        return []
    out: List[float] = []
    for i in range(horizon_bars, len(equity)):
        start = equity[i - horizon_bars]
        end = equity[i]
        if start > 0:
            out.append(end / start - 1.0)
    return out


def _summarize_returns(rets: List[float]) -> Dict:
    if not rets:
        return {
            "samples": 0,
            "p_positive_pct": None,
            "mean_usd": None,
            "median_usd": None,
            "p10_usd": None,
            "p90_usd": None,
            "worst_usd": None,
            "best_usd": None,
        }
    arr = np.array(rets, dtype=float)
    dollars = arr * STARTING_EQUITY
    return {
        "samples": int(len(arr)),
        "p_positive_pct": round(float((arr > 0).mean() * 100), 1),
        "mean_usd": round(float(dollars.mean()), 2),
        "median_usd": round(float(np.median(dollars)), 2),
        "p10_usd": round(float(np.percentile(dollars, 10)), 2),
        "p90_usd": round(float(np.percentile(dollars, 90)), 2),
        "worst_usd": round(float(dollars.min()), 2),
        "best_usd": round(float(dollars.max()), 2),
    }


def _scale_exp(total_pct: float, history_days: float, days: float) -> float:
    if history_days <= 0:
        return 0.0
    return STARTING_EQUITY * ((1.0 + total_pct / 100.0) ** (days / history_days) - 1.0)


def _tf_hours(timeframe: str) -> float:
    return {"1m": 1 / 60, "5m": 5 / 60, "15m": 0.25, "1h": 1, "4h": 4, "1d": 24, "1w": 168}.get(timeframe, 1)


def run_one(md, symbol: str, strategy_name: str, strategy_meta: Dict) -> Optional[Dict]:
    if not strategy_meta.get("backtestable", True):
        return None

    tf = _TF_DEFAULT.get(strategy_name, "1h")
    params = dict(_STRATEGY_PARAMS.get(strategy_name, SPOT_PARAMS))
    bars_needed = min(5000, period_to_bars("365d", tf))
    try:
        df = md.fetch_ohlcv_history(symbol, tf, bars=bars_needed)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}

    if len(df) < 200:
        return {"error": f"insufficient data ({len(df)} bars)"}

    strategy = get_strategy(strategy_name)
    bt = Backtester(params, timeframe=tf)
    res = bt.run(df, strategy, symbol, curve_max_points=0)
    eq = [c["equity"] for c in res.equity_curve]
    tf_h = _tf_hours(tf)
    history_days = len(df) * tf_h / 24.0
    m = res.metrics
    total_pct = float(m.get("total_return_pct") or 0.0)

    horizons_out = {}
    for key, meta in HORIZONS.items():
        h_bars = max(1, int(meta["days"] * 24 / tf_h))
        horizons_out[key] = {
            "horizon": meta["label"],
            "horizon_bars": h_bars,
            **_summarize_returns(_rolling_horizon_returns(eq, h_bars)),
        }

    wf = walk_forward(df, strategy_name, params, timeframe=tf, folds=4)
    return {
        "timeframe": tf,
        "history_bars": len(df),
        "history_days_approx": round(history_days, 1),
        "full_period": {
            "total_return_usd": round(m.get("net_pnl", 0), 2),
            "total_return_pct": m.get("total_return_pct"),
            "win_rate_pct": m.get("win_rate_pct"),
            "sharpe": m.get("sharpe"),
            "max_drawdown_pct": m.get("max_drawdown_pct"),
            "num_trades": m.get("num_trades"),
            "expectancy_usd": m.get("expectancy"),
            "profit_factor": m.get("profit_factor"),
        },
        "walk_forward": {
            "avg_return_pct": wf.get("avg_return_pct"),
            "positive_folds": wf.get("positive_folds"),
            "total_folds": wf.get("total_folds"),
        },
        "probabilistic_horizons": horizons_out,
        "scaled_from_full_period_usd": {
            "1_month": round(_scale_exp(total_pct, history_days, 30), 2),
            "1_year": round(_scale_exp(total_pct, history_days, 365), 2),
        },
    }


def _row_tuple(symbol: str, name: str, row: Dict) -> Optional[Tuple]:
    if row.get("error") or not row.get("full_period"):
        return None
    fp = row["full_period"]
    h1d = row.get("probabilistic_horizons", {}).get("1_day", {})
    h1w = row.get("probabilistic_horizons", {}).get("1_week", {})
    h1m = row.get("probabilistic_horizons", {}).get("1_month", {})
    return (
        float(fp.get("total_return_usd", 0)),
        symbol,
        name,
        fp.get("total_return_pct"),
        fp.get("num_trades"),
        fp.get("max_drawdown_pct"),
        fp.get("win_rate_pct"),
        h1d.get("mean_usd"),
        h1w.get("mean_usd"),
        h1m.get("mean_usd"),
        row.get("history_days_approx"),
    )


def _build_strategy_tables(by_symbol: Dict, symbols: List[str], strategies: List[str]) -> Dict:
    tables: Dict[str, List[Dict]] = {}
    for name in strategies:
        rows: List[Dict] = []
        for symbol in symbols:
            row = by_symbol.get(symbol, {}).get("strategies", {}).get(name, {})
            t = _row_tuple(symbol, name, row)
            if t is None:
                if row.get("error"):
                    rows.append({"symbol": symbol, "error": row["error"]})
                continue
            rows.append({
                "symbol": symbol,
                "total_return_usd": round(t[0], 2),
                "total_return_pct": t[3],
                "num_trades": t[4],
                "max_drawdown_pct": t[5],
                "win_rate_pct": t[6],
                "mean_1d_usd": t[7],
                "mean_1w_usd": t[8],
                "mean_1m_usd": t[9],
                "history_days": t[10],
            })
        rows.sort(key=lambda r: r.get("total_return_usd", -1e18), reverse=True)
        tables[name] = rows
    return tables


def _scalping_summary(scalping_rows: List[Dict]) -> Dict:
    valid = [r for r in scalping_rows if "total_return_usd" in r and r.get("error") is None]
    if not valid:
        return {"tested": 0, "note": "No scalping results"}
    pnls = [r["total_return_usd"] for r in valid]
    positive = [r for r in valid if r["total_return_usd"] > 0]
    return {
        "calibration": "futures 3x, 5m bars, scalping preset (max 30 trades/day)",
        "history_note": "5m data capped at ~5000 bars (~17 days); horizons beyond 1 week are extrapolated",
        "tested": len(valid),
        "profitable_count": len(positive),
        "profitable_pct": round(len(positive) / len(valid) * 100, 1),
        "avg_return_usd": round(float(np.mean(pnls)), 2),
        "median_return_usd": round(float(np.median(pnls)), 2),
        "best": max(valid, key=lambda r: r["total_return_usd"]),
        "worst": min(valid, key=lambda r: r["total_return_usd"]),
        "avg_trades": round(float(np.mean([r.get("num_trades") or 0 for r in valid])), 1),
        "avg_max_drawdown_pct": round(float(np.mean([r.get("max_drawdown_pct") or 0 for r in valid])), 2),
        "all_results_sorted": valid,
    }


def run_study() -> Dict:
    md = get_market_data()
    symbols = _all_symbols(md)
    strategy_list = list_strategies()
    strategy_names = [s["name"] for s in strategy_list if s.get("backtestable", True)]

    results: Dict = {
        "meta": {
            "starting_equity_usd": STARTING_EQUITY,
            "symbol_count": len(symbols),
            "symbols": symbols,
            "strategies_tested": strategy_names,
            "calibration": "spot 1x default; scalping=futures 3x preset; long_term_hold=hold preset",
            "note": (
                "Rolling-window stats from historical backtests. Past ≠ future. "
                "Scalping uses only ~17d of 5m data per symbol. funding_arb & market_making skipped."
            ),
        },
        "by_symbol": {},
        "summary": {},
    }

    total = len(symbols) * len(strategy_names)
    done = 0
    best_overall = None

    for symbol in symbols:
        sym_out: Dict = {"strategies": {}}
        for s in strategy_list:
            name = s["name"]
            if not s.get("backtestable", True):
                sym_out["strategies"][name] = {
                    "label": s.get("label", name),
                    "backtestable": False,
                    "note": s.get("backtest_note", "Not backtestable"),
                }
                continue
            row = run_one(md, symbol, name, s)
            done += 1
            if done % 10 == 0 or done == total:
                print(f"Progress: {done}/{total} ({symbol} / {name})", file=sys.stderr)
            if row:
                row["label"] = s.get("label", name)
                sym_out["strategies"][name] = row
                ret = (row.get("full_period") or {}).get("total_return_usd")
                if ret is not None and not row.get("error"):
                    cand = (ret, symbol, name)
                    if best_overall is None or cand[0] > best_overall[0]:
                        best_overall = cand
        results["by_symbol"][symbol] = sym_out

    tables = _build_strategy_tables(results["by_symbol"], symbols, strategy_names)

    profitable: List[Dict] = []
    for symbol in symbols:
        for name in strategy_names:
            row = results["by_symbol"].get(symbol, {}).get("strategies", {}).get(name, {})
            t = _row_tuple(symbol, name, row)
            if t and t[0] > 0:
                profitable.append({
                    "symbol": symbol,
                    "strategy": name,
                    "total_return_usd": round(t[0], 2),
                    "total_return_pct": t[3],
                    "num_trades": t[4],
                })
    profitable.sort(key=lambda x: x["total_return_usd"], reverse=True)

    summary: Dict = {
        "best_by_strategy": {},
        "best_overall": None,
        "profitable_combos_top30": profitable[:30],
        "profitable_combos_count": len(profitable),
        "total_combos_tested": len(symbols) * len(strategy_names),
        "strategy_tables": tables,
        "scalping": _scalping_summary(tables.get("scalping", [])),
        "long_term_hold": {
            "tested": len([r for r in tables.get("long_term_hold", []) if "total_return_usd" in r]),
            "profitable": [r for r in tables.get("long_term_hold", []) if r.get("total_return_usd", 0) > 0],
            "all_results_sorted": tables.get("long_term_hold", []),
        },
    }

    for name in strategy_names:
        rows = tables.get(name, [])
        valid = [r for r in rows if "total_return_usd" in r]
        if not valid:
            continue
        best = valid[0]
        pnls = [r["total_return_usd"] for r in valid]
        summary["best_by_strategy"][name] = {
            "symbol": best["symbol"],
            "total_return_usd": best["total_return_usd"],
            "total_return_pct": best.get("total_return_pct"),
            "aggregate": {
                "avg_return_usd": round(float(np.mean(pnls)), 2),
                "median_return_usd": round(float(np.median(pnls)), 2),
                "profitable_symbols": sum(1 for p in pnls if p > 0),
                "tested_symbols": len(valid),
            },
        }

    if best_overall:
        summary["best_overall"] = {
            "symbol": best_overall[1],
            "strategy": best_overall[2],
            "total_return_usd": best_overall[0],
        }

    results["summary"] = summary
    return results


def main() -> None:
    data = run_study()
    out_path = ROOT / "data_store" / "strategy_return_study.json"
    summary_path = ROOT / "data_store" / "strategy_return_summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2))
    summary_path.write_text(json.dumps(data["summary"], indent=2))
    print(json.dumps(data["summary"], indent=2))
    print(f"\nWrote {out_path}", file=sys.stderr)
    print(f"Wrote {summary_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
