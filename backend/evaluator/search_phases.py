"""Progressive search expansion — wider timeframes and history slices over time."""
from __future__ import annotations

import itertools
import random
from typing import Dict, List, Optional, Tuple

# Each phase widens the grid. Phase advances every PHASE_CYCLES completed cycles.
PHASE_CYCLES = 25

PHASES: Tuple[Dict, ...] = (
    {
        "id": 0,
        "name": "core",
        "label": "Core (4h–1d, 3–6mo) — 1h excluded",
        "strategies": ("blended", "mean_reversion", "breakout"),
        "timeframes": ("4h", "1d"),
        "months_options": (3, 6),
        "statistical_mode": False,
    },
    {
        "id": 1,
        "name": "medium",
        "label": "Medium (15m–4h, 6–12mo)",
        "strategies": ("blended", "mean_reversion", "breakout", "trend"),
        "timeframes": ("15m", "30m", "4h"),
        "months_options": (6, 9, 12),
        "statistical_mode": False,
    },
    {
        "id": 2,
        "name": "wide",
        "label": "Wide (15m–1d, up to 24mo)",
        "strategies": ("blended", "mean_reversion", "breakout", "trend"),
        "timeframes": ("15m", "30m", "4h", "1d"),
        "months_options": (6, 12, 18, 24),
        "statistical_mode": False,
    },
    {
        "id": 3,
        "name": "statistical",
        "label": "Statistical inference (1h exhausted)",
        "strategies": ("blended", "mean_reversion", "breakout", "trend"),
        "timeframes": ("15m", "30m", "4h", "1d"),
        "months_options": (6, 12, 24),
        "statistical_mode": True,
    },
)

THRESHOLDS = (55.0, 60.0, 65.0, 70.0)
ATR_STOPS = (2.0, 2.5)
ATR_TARGETS = (3.0, 4.0)
META_OPTIONS = (False, True)


def phase_for_cycle(cycle_num: int) -> Dict:
    """Map completed cycle count to the active search phase."""
    idx = min(len(PHASES) - 1, max(0, (max(1, cycle_num) - 1) // PHASE_CYCLES))
    return dict(PHASES[idx])


def months_for_cycle(cycle_num: int, phase: Dict, default: int) -> int:
    """Rotate history window within the phase."""
    opts = phase.get("months_options") or (default,)
    return opts[(max(1, cycle_num) - 1) % len(opts)]


def _candidate_key(c: Dict) -> tuple:
    return (
        c.get("strategy"),
        c.get("timeframe"),
        c.get("signal_threshold"),
        c.get("use_meta_filter"),
        c.get("atr_stop_mult"),
        c.get("atr_target_mult"),
    )


def grid_for_phase(phase: Dict, *, include_meta: bool = True) -> List[Dict]:
    meta_opts = META_OPTIONS if include_meta else (False,)
    out: List[Dict] = []
    for strat, tf, thr, astop, atgt, meta in itertools.product(
        phase["strategies"],
        phase["timeframes"],
        THRESHOLDS,
        ATR_STOPS,
        ATR_TARGETS,
        meta_opts,
    ):
        out.append({
            "strategy": strat,
            "timeframe": tf,
            "signal_threshold": thr,
            "use_meta_filter": meta,
            "meta_threshold": 0.55,
            "atr_stop_mult": astop,
            "atr_target_mult": atgt,
            "use_regime_filter": True,
            "use_mtf": False,
            "risk_per_trade_pct": 2.0,
            "max_position_pct": 25.0,
            "label": f"{strat}/{tf}/thr{thr:.0f}",
        })
    return out


def sample_candidates_for_phase(
    budget: int,
    phase: Dict,
    *,
    seed: Optional[int] = None,
    include_baseline: Optional[Dict] = None,
    include_meta: bool = True,
) -> List[Dict]:
    """Sample candidates from the phase-specific grid."""
    rng = random.Random(seed)
    pool = grid_for_phase(phase, include_meta=include_meta)
    seeds: List[Dict] = [{
        "strategy": "mean_reversion",
        "timeframe": "4h",
        "signal_threshold": 55.0,
        "use_meta_filter": True,
        "meta_threshold": 0.55,
        "atr_stop_mult": 2.5,
        "atr_target_mult": 3.0,
        "use_regime_filter": True,
        "use_mtf": False,
        "risk_per_trade_pct": 2.0,
        "max_position_pct": 25.0,
        "label": "seed_mean_reversion_4h_55",
    }]
    if include_baseline:
        seeds.insert(0, dict(include_baseline))

    seen = {_candidate_key(c) for c in seeds}
    picked = list(seeds)
    rng.shuffle(pool)
    for c in pool:
        if len(picked) >= budget:
            break
        key = _candidate_key(c)
        if key in seen:
            continue
        seen.add(key)
        picked.append(c)
    return picked[:budget]
