"""Portfolio-level position sizing overlays (Phase 2).

Layers stack on top of the base risk-per-trade size:
  0. Confidence       - scale by how far signal clears the threshold.
  1. Fractional Kelly - edge-aware ceiling from rolling win rate / payoff.
  2. Volatility target - scale inversely to recent realized volatility.
  3. Correlation + drawdown throttles - shrink when exposure or drawdown is high.

Each returns a multiplier applied to the base position size. All are defensive
and clamp to sane ranges so a bad estimate can't blow up sizing.
"""
from __future__ import annotations

from typing import List, Sequence

import numpy as np
import pandas as pd


def rolling_trade_stats(pnls: Sequence[float]) -> tuple[float, float]:
    """Return (win_rate 0..1, payoff_ratio avg_win/avg_loss) from recent P&Ls."""
    pnls = [float(p) for p in pnls]
    if not pnls:
        return 0.5, 1.0
    wins = [p for p in pnls if p > 0]
    losses = [-p for p in pnls if p < 0]
    win_rate = len(wins) / len(pnls)
    avg_win = (sum(wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(losses) / len(losses)) if losses else 0.0
    payoff = (avg_win / avg_loss) if avg_loss > 0 else (2.0 if avg_win > 0 else 1.0)
    return win_rate, payoff


def kelly_multiplier(win_rate: float, payoff: float, fraction: float = 0.25) -> float:
    """Fractional Kelly as a multiplier in [0, 1.5].

    Full Kelly f* = p - (1-p)/b. We take ``fraction`` of it (0.25-0.5 typical)
    and normalize so 'full confidence' maps near 1.0x base size.
    """
    if payoff <= 0:
        return 0.0
    kelly = win_rate - (1.0 - win_rate) / payoff
    kelly = max(0.0, kelly)
    # Scale: a healthy edge (kelly ~ 0.2-0.4) * fraction -> ~1x. Normalize by 0.25.
    mult = (kelly * fraction) / 0.0625
    return float(min(1.5, max(0.0, mult)))


def realized_daily_vol_pct(closes: Sequence[float], bars_per_day: float = 24.0) -> float:
    """Annualize-free realized daily volatility (%) from bar closes."""
    c = pd.Series([float(x) for x in closes]).dropna()
    if len(c) < 10:
        return 0.0
    rets = c.pct_change().dropna()
    if rets.empty:
        return 0.0
    bar_vol = float(rets.std())
    return bar_vol * np.sqrt(bars_per_day) * 100.0


def vol_target_multiplier(target_daily_vol_pct: float, realized_pct: float) -> float:
    """Scale inversely to realized volatility, clamped to [0.5, 1.5]."""
    if realized_pct <= 0 or target_daily_vol_pct <= 0:
        return 1.0
    return float(min(1.5, max(0.5, target_daily_vol_pct / realized_pct)))


def confidence_multiplier(confidence: float, threshold: float, min_frac: float = 0.35) -> float:
    """Scale position size by how far confidence clears the entry threshold.

    A signal that barely passes (confidence == threshold) risks ``min_frac`` of
    the base size; a max-conviction signal (100) uses the full base budget.
    """
    if threshold >= 100.0:
        return 1.0
    conf = max(threshold, min(100.0, float(confidence)))
    span = 100.0 - threshold
    if span <= 0:
        return 1.0
    t = (conf - threshold) / span
    return float(min(1.0, max(min_frac, min_frac + t * (1.0 - min_frac))))


def drawdown_multiplier(drawdown_pct: float) -> float:
    """Throttle size as drawdown deepens."""
    if drawdown_pct >= 15.0:
        return 0.5
    if drawdown_pct >= 10.0:
        return 0.75
    return 1.0


def correlation_multiplier(open_positions: int, cap: int = 3) -> float:
    """Reduce size as more (assumed-correlated) positions pile up.

    Crypto majors are highly correlated, so N concurrent longs is close to one
    big beta bet. Shrinks ~15% per already-open position.
    """
    if open_positions <= 0:
        return 1.0
    return float(max(0.4, 1.0 - 0.15 * min(open_positions, cap)))


def net_exposure_pct(
    positions: list,
    prices: dict,
    equity: float,
) -> float:
    """Signed net notional as % of equity (long positive, short negative)."""
    if equity <= 0:
        return 0.0
    net = 0.0
    for p in positions:
        price = prices.get(p.symbol, p.entry_price)
        sign = 1.0 if p.side == "long" else -1.0
        net += sign * float(p.qty) * float(price)
    return net / equity * 100.0


def net_exposure_allows(
    current_pct: float,
    direction: str,
    new_notional: float,
    equity: float,
    limit_pct: float,
) -> bool:
    """Block new trades that would push net exposure past ``limit_pct``."""
    if limit_pct <= 0 or equity <= 0:
        return True
    sign = 1.0 if direction == "long" else -1.0
    projected = current_pct + sign * (new_notional / equity * 100.0)
    return abs(projected) <= limit_pct


def correlation_from_returns(target: Sequence[float], others: List[Sequence[float]]) -> float:
    """Average absolute correlation of ``target`` returns vs each of ``others``."""
    try:
        t = pd.Series([float(x) for x in target]).pct_change().dropna()
        cors = []
        for o in others:
            s = pd.Series([float(x) for x in o]).pct_change().dropna()
            n = min(len(t), len(s))
            if n >= 20:
                cors.append(abs(float(np.corrcoef(t.iloc[-n:], s.iloc[-n:])[0, 1])))
        return sum(cors) / len(cors) if cors else 0.0
    except Exception:  # noqa: BLE001
        return 0.0
