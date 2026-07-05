"""Run portfolio-level backtests for evaluator candidates."""
from __future__ import annotations

from typing import Dict, List, Optional

from backend.backtest.engine import Backtester, walk_forward
from backend.config import get_settings
from backend.data.market_data import get_market_data
from backend.strategies import get_strategy

MONTHS_DEFAULT = 6


def _bars_for_months(tf: str, months: int) -> int:
    hours = months * 30 * 24
    per_bar = {"15m": 15 / 60, "30m": 0.5, "1h": 1, "4h": 4, "1d": 24}.get(tf, 1)
    return int(hours / per_bar) + 50


def _aggregate_symbol_metrics(rows: List[Dict]) -> Dict:
    if not rows:
        return {}
    trades = sum(int(r.get("num_trades") or 0) for r in rows)
    wins = sum(int((r.get("num_trades") or 0) * (r.get("win_rate_pct") or 0) / 100.0) for r in rows)
    rets = [float(r.get("total_return_pct") or 0) for r in rows]
    sharpes = [float(r.get("sharpe") or 0) for r in rows]
    mdds = [float(r.get("max_drawdown_pct") or 0) for r in rows]
    pnls = [float(r.get("net_pnl") or 0) for r in rows]
    n = len(rows)
    return {
        "symbols_tested": n,
        "total_trades": trades,
        "hit_rate_pct": round(wins / trades * 100.0, 1) if trades else 0.0,
        "mean_return_pct": round(sum(rets) / n, 2),
        "median_return_pct": round(sorted(rets)[n // 2], 2),
        "total_net_pnl_usd": round(sum(pnls), 2),
        "profitable_symbols": sum(1 for r in rets if r > 0),
        "sharpe": round(sum(sharpes) / n, 2),
        "max_drawdown_pct": round(max(mdds) if mdds else 0.0, 2),
        "avg_trades_per_symbol": round(trades / n, 1) if n else 0.0,
    }


class EvaluatorBacktestRunner:
    """Evaluate one candidate config across a symbol universe."""

    def __init__(
        self,
        *,
        symbols: Optional[List[str]] = None,
        months: int = MONTHS_DEFAULT,
        starting_equity: Optional[float] = None,
        walk_forward_folds: int = 4,
    ) -> None:
        settings = get_settings()
        self.symbols = symbols or list(settings.symbols)
        self.months = months
        self.starting_equity = float(starting_equity or settings.paper_balance)
        self.walk_forward_folds = walk_forward_folds
        self._md = get_market_data()
        self._cache: Dict[str, object] = {}

    def _load_df(self, symbol: str, tf: str):
        key = f"{symbol}:{tf}"
        if key not in self._cache:
            bars = _bars_for_months(tf, self.months)
            self._cache[key] = self._md.fetch_ohlcv_history(symbol, tf, bars=bars)
        return self._cache[key]

    def evaluate_candidate(
        self,
        candidate: Dict,
        base_params: Dict,
    ) -> Dict:
        """Backtest candidate across symbols; return aggregate + per-symbol + walk-forward."""
        tf = candidate["timeframe"]
        strategy_name = candidate["strategy"]
        params = dict(base_params)
        params["market_type"] = params.get("market_type", "futures")
        params["allow_short"] = params.get("market_type") == "futures"
        params["starting_equity"] = self.starting_equity
        for key in (
            "signal_threshold", "use_meta_filter", "meta_threshold",
            "atr_stop_mult", "atr_target_mult", "use_regime_filter", "use_mtf",
            "risk_per_trade_pct", "max_position_pct",
        ):
            if key in candidate:
                params[key] = candidate[key]

        strategy = get_strategy(strategy_name)
        bt = Backtester(params, timeframe=tf)
        sym_metrics: List[Dict] = []
        wf_results: List[Dict] = []

        for sym in self.symbols:
            try:
                df = self._load_df(sym, tf)
            except Exception as exc:  # noqa: BLE001
                sym_metrics.append({"symbol": sym, "error": str(exc)})
                continue
            if len(df) < 200:
                sym_metrics.append({"symbol": sym, "error": f"insufficient bars ({len(df)})"})
                continue
            res = bt.run(df, strategy, sym, curve_max_points=0)
            m = dict(res.metrics)
            m["symbol"] = sym
            sym_metrics.append(m)
            wf = walk_forward(df, strategy_name, params, timeframe=tf, folds=self.walk_forward_folds)
            wf_results.append(wf)

        aggregate = _aggregate_symbol_metrics(sym_metrics)
        wf_agg = {
            "avg_sharpe": round(sum(w.get("avg_sharpe", 0) for w in wf_results) / max(1, len(wf_results)), 2),
            "avg_return_pct": round(sum(w.get("avg_return_pct", 0) for w in wf_results) / max(1, len(wf_results)), 2),
            "positive_folds": sum(int(w.get("positive_folds") or 0) for w in wf_results),
            "total_folds": sum(int(w.get("total_folds") or 0) for w in wf_results),
        }
        return {
            "candidate": candidate,
            "aggregate": aggregate,
            "walk_forward": wf_agg,
            "symbols": sym_metrics,
            "error": None if aggregate else "no_symbol_results",
        }
