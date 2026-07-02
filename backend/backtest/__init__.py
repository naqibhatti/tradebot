"""Backtesting & performance-metrics package (Phase 0).

Provides:
  * ``metrics`` - risk-adjusted performance metrics (Sharpe, Sortino, Calmar,
    max drawdown, profit factor, expectancy, R-multiples, ...).
  * ``engine`` - an event-driven backtest simulator that replays historical
    OHLCV through a strategy using the *same* fee + slippage model as the live
    paper broker, plus walk-forward validation.
"""
from backend.backtest.metrics import compute_metrics  # noqa: F401
from backend.backtest.engine import Backtester, BacktestResult, walk_forward  # noqa: F401

__all__ = ["compute_metrics", "Backtester", "BacktestResult", "walk_forward"]
