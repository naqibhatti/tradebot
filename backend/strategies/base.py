"""Strategy interface + registry.

A ``Strategy`` produces a directional ``StrategySignal`` for the latest bar
(live trading) and a per-bar signal series (backtesting). Keeping both behind
one interface guarantees the backtester and the live engine agree.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd


@dataclass
class StrategyContext:
    """Everything a strategy needs to make a decision on one symbol."""

    symbol: str
    df: pd.DataFrame                       # primary-timeframe OHLCV
    higher_df: Optional[pd.DataFrame] = None   # higher-timeframe OHLCV (MTF filter)
    sentiment_score: float = 0.0           # -1..1
    funding_rate: float = 0.0              # perp funding (fraction per interval)
    allow_short: bool = False
    params: Dict = field(default_factory=dict)   # SettingsProfile.as_dict()


@dataclass
class StrategySignal:
    direction: str = "flat"    # "long" | "short" | "flat"
    strength: float = 0.0      # 0..1 conviction -> maps to confidence * 100
    reason: str = ""
    meta: Dict = field(default_factory=dict)

    @property
    def confidence(self) -> float:
        return max(0.0, min(100.0, self.strength * 100.0))


class Strategy:
    name: str = "base"
    label: str = "Base"
    description: str = ""
    good_regimes: tuple = ("trend_up", "trend_down", "range", "volatile")
    directional: bool = True
    backtestable: bool = True
    backtest_note: str = ""

    def generate(self, ctx: StrategyContext) -> StrategySignal:  # live latest bar
        raise NotImplementedError

    def signal_series(self, df: pd.DataFrame, allow_short: bool = True) -> pd.Series:
        """Per-bar signal in [-1, 1] for backtesting.

        Default implementation returns zeros; strategies that support
        backtesting override this with a vectorized computation.
        """
        return pd.Series(0.0, index=df.index)

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "good_regimes": list(self.good_regimes),
            "directional": self.directional,
            "backtestable": self.backtestable,
            "backtest_note": self.backtest_note,
        }


_REGISTRY: Dict[str, Strategy] = {}


def register(strategy: Strategy) -> Strategy:
    _REGISTRY[strategy.name] = strategy
    return strategy


def get_strategy(name: str) -> Strategy:
    return _REGISTRY.get(name) or _REGISTRY["blended"]


def list_strategies() -> List[dict]:
    return [s.as_dict() for s in _REGISTRY.values()]


def all_strategies(exclude: Optional[str] = None) -> List[Strategy]:
    """Return registered strategies, optionally omitting one (e.g. ``ensemble``)."""
    return [s for name, s in _REGISTRY.items() if name != exclude]
