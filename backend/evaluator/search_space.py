"""Search space for the evaluator agent."""
from __future__ import annotations

import itertools
import random
from typing import Dict, Iterator, List, Optional

# Strategies that backtest reliably and aren't chronic losers in our sweeps.
STRATEGIES = ("blended", "mean_reversion", "breakout")
TIMEFRAMES = ("4h", "1d", "15m", "30m")
THRESHOLDS = (55.0, 60.0, 65.0, 70.0)
ATR_STOPS = (2.0, 2.5)
ATR_TARGETS = (3.0, 4.0)
META_OPTIONS = (False, True)

TUNABLE_PROFILE_KEYS = frozenset({
    "strategy",
    "signal_threshold",
    "use_meta_filter",
    "meta_threshold",
    "atr_stop_mult",
    "atr_target_mult",
    "use_regime_filter",
    "use_mtf",
    "risk_per_trade_pct",
    "max_position_pct",
})


def candidate_from_profile(profile: dict, *, timeframe: str) -> Dict:
    """Baseline candidate from the live profile."""
    return {
        "strategy": profile.get("strategy", "blended"),
        "timeframe": timeframe,
        "signal_threshold": float(profile.get("signal_threshold", 60.0)),
        "use_meta_filter": bool(profile.get("use_meta_filter", False)),
        "meta_threshold": float(profile.get("meta_threshold", 0.55)),
        "atr_stop_mult": float(profile.get("atr_stop_mult", 2.0)),
        "atr_target_mult": float(profile.get("atr_target_mult", 3.0)),
        "use_regime_filter": bool(profile.get("use_regime_filter", True)),
        "use_mtf": bool(profile.get("use_mtf", False)),
        "risk_per_trade_pct": float(profile.get("risk_per_trade_pct", 2.0)),
        "max_position_pct": float(profile.get("max_position_pct", 25.0)),
        "label": "current_profile",
    }


def _candidate_key(c: Dict) -> tuple:
    return (
        c.get("strategy"),
        c.get("timeframe"),
        c.get("signal_threshold"),
        c.get("use_meta_filter"),
        c.get("atr_stop_mult"),
        c.get("atr_target_mult"),
    )


def grid_candidates(*, include_meta: bool = False) -> List[Dict]:
    """Full grid (large). Prefer ``sample_candidates`` for routine runs."""
    meta_opts = META_OPTIONS if include_meta else (False,)
    out: List[Dict] = []
    for strat, tf, thr, astop, atgt, meta in itertools.product(
        STRATEGIES, TIMEFRAMES, THRESHOLDS, ATR_STOPS, ATR_TARGETS, meta_opts,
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


def sample_candidates(
    budget: int,
    *,
    seed: Optional[int] = None,
    include_baseline: Optional[Dict] = None,
    include_meta: bool = True,
) -> List[Dict]:
    """Random sample from the search space with dedup + known-good seeds."""
    rng = random.Random(seed)
    pool = grid_candidates(include_meta=include_meta)
    # Known winner from recent sweeps — always try.
    seeds = [{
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


def candidate_to_profile_patch(candidate: Dict) -> Dict:
    """Profile fields safe to apply (excludes timeframe — env-level)."""
    patch = {}
    for key in TUNABLE_PROFILE_KEYS:
        if key in candidate:
            patch[key] = candidate[key]
    return patch
