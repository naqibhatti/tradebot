"""Pluggable trading strategies (Phase 4).

Each strategy turns market data into a directional signal. Strategies are
registered by name and selected via ``SettingsProfile.strategy``. The engine
and the backtester both consume the same ``Strategy`` interface, so anything
you can trade live you can also backtest.
"""
from backend.strategies.base import (  # noqa: F401
    Strategy,
    StrategyContext,
    StrategySignal,
    get_strategy,
    list_strategies,
    register,
)

# Importing the modules registers the strategies as a side effect.
from backend.strategies import (  # noqa: F401,E402
    blended,
    trend,
    mean_reversion,
    breakout,
    grid,
    dca,
    scalping,
    funding_arb,
    market_making,
    ensemble,
    long_term_hold,
)

__all__ = [
    "Strategy",
    "StrategyContext",
    "StrategySignal",
    "get_strategy",
    "list_strategies",
    "register",
]
