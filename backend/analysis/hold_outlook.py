"""Probabilistic long-term hold outlook and daily pick builder."""
from __future__ import annotations

import datetime as dt
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from backend.analysis.coin_research import (
    CoinResearchReport,
    analyze_coin,
    rank_coins,
)
from backend.trading.calibration import LONG_TERM_HOLD_PRESET

DEFAULT_SCAN_LIMIT = 120
DEFAULT_RUNNERS_UP = 8
SIMULATIONS = 600
MAX_RETURN_HISTORY = 365
HORIZONS = (
    ("6 months", 180),
    ("9 months", 270),
    ("12 months", 365),
)
PROJECTION_MODES = (
    ("spot", 1.0),
    ("leveraged_2x", 2.0),
    ("leveraged_3x", 3.0),
)
PSX_PROJECTION_MODES = (("spot", 1.0),)


def _confidence_label(score: float) -> str:
    if score >= 75:
        return "high"
    if score >= 62:
        return "moderate"
    return "low"


def _timeframe_from_report(report: CoinResearchReport, vol_pct: float) -> Dict:
    score = report.composite_score
    if score >= 72 and report.regime == "trend_up":
        label, lo, hi = "6–9 months", 6, 9
    elif score >= 62:
        label, lo, hi = "6–12 months", 6, 12
    elif vol_pct > 8:
        label, lo, hi = "9–18 months", 9, 18
    else:
        label, lo, hi = "12–18 months", 12, 18
    return {"label": label, "months_min": lo, "months_max": hi}


def suggested_allocation(
    equity: float,
    composite_score: float,
    *,
    max_position_pct: Optional[float] = None,
    currency: str = "USD",
) -> Dict:
    equity = max(0.0, float(equity))
    max_pct = float(max_position_pct or LONG_TERM_HOLD_PRESET["max_position_pct"])
    # Stronger research score -> larger suggested spot allocation (capped by hold preset).
    strength = max(0.35, min(1.0, composite_score / 100.0))
    alloc_pct = max_pct * strength
    amount = equity * alloc_pct / 100.0
    return {
        "equity": round(equity, 2),
        "currency": currency,
        "suggested_amount": round(amount, 2),
        "suggested_usd": round(amount, 2),
        "suggested_pct": round(alloc_pct, 1),
        "max_position_pct": max_pct,
    }


def _daily_returns(close: pd.Series) -> np.ndarray:
    ret = close.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    return ret.to_numpy(dtype=float)


def horizon_label(days: int) -> str:
    days = max(1, int(days))
    if days % 30 == 0 and days >= 30:
        months = days // 30
        return f"{months} month{'s' if months != 1 else ''}"
    return f"{days} days"


def simulate_horizon(
    daily_returns: np.ndarray,
    investment: float,
    horizon_days: int,
    *,
    score: float = 50.0,
    n_sims: int = SIMULATIONS,
    leverage: float = 1.0,
) -> Dict:
    """Bootstrap historical daily returns into probabilistic portfolio outcomes."""
    investment = max(0.0, float(investment))
    horizon_days = max(1, int(horizon_days))
    leverage = max(1.0, float(leverage))
    rets = daily_returns[np.isfinite(daily_returns)]
    if len(rets) < 40 or investment <= 0:
        return {
            "days": horizon_days,
            "label": horizon_label(horizon_days),
            "leverage": leverage,
            "prob_positive_pct": None,
            "prob_gain_20_pct": None,
            "prob_gain_50_pct": None,
            "prob_loss_20_pct": None,
            "portfolio_usd": {},
            "return_pct": {},
        }

    seed = int(score * 17 + horizon_days + leverage * 1000) % 2_147_483_647
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(rets), size=(n_sims, horizon_days))
    sampled = rets[idx]
    # Mild score tilt: higher research score nudges sampled returns upward (not a guarantee).
    tilt = (score - 50.0) / 5000.0
    sampled = sampled + tilt

    if leverage > 1.0:
        # Linear leverage on margin; wipe out if cumulative loss exceeds 100%.
        eff = sampled * leverage
        growth = np.ones(n_sims, dtype=float)
        for d in range(horizon_days):
            growth *= 1.0 + eff[:, d]
            growth = np.maximum(growth, 0.0)
    else:
        growth = np.prod(1.0 + sampled, axis=1)

    final = investment * growth
    ret_pct = (growth - 1.0) * 100.0

    pctiles = [10, 25, 50, 75, 90]
    port = {f"p{p}": round(float(np.percentile(final, p)), 2) for p in pctiles}
    rets_out = {f"p{p}": round(float(np.percentile(ret_pct, p)), 2) for p in pctiles}

    return {
        "days": horizon_days,
        "label": horizon_label(horizon_days),
        "leverage": leverage,
        "prob_positive_pct": round(float(np.mean(ret_pct > 0) * 100), 1),
        "prob_gain_20_pct": round(float(np.mean(ret_pct >= 20) * 100), 1),
        "prob_gain_50_pct": round(float(np.mean(ret_pct >= 50) * 100), 1),
        "prob_loss_20_pct": round(float(np.mean(ret_pct <= -20) * 100), 1),
        "portfolio_usd": port,
        "return_pct": rets_out,
    }


def simulate_curve(
    daily_returns: np.ndarray,
    investment: float,
    *,
    score: float = 50.0,
    min_days: int = 30,
    max_days: int = 730,
    step_days: int = 30,
    leverage: float = 1.0,
) -> List[Dict]:
    """Median portfolio path across a range of hold horizons (for interactive charts)."""
    points: List[Dict] = []
    lo = max(30, int(min_days))
    hi = max(lo, int(max_days))
    step = max(7, int(step_days))
    for days in range(lo, hi + 1, step):
        sim = simulate_horizon(
            daily_returns, investment, days, score=score, leverage=leverage, n_sims=300,
        )
        points.append({
            "days": days,
            "label": sim["label"],
            "median_usd": sim["portfolio_usd"].get("p50"),
            "median_return_pct": sim["return_pct"].get("p50"),
            "prob_positive_pct": sim["prob_positive_pct"],
        })
    return points


def build_pick_outlook(
    df: pd.DataFrame,
    report: CoinResearchReport,
    equity: float,
    *,
    max_position_pct: Optional[float] = None,
    currency: str = "USD",
    projection_modes=PROJECTION_MODES,
    asset_class: str = "crypto",
) -> Dict:
    rets = _daily_returns(df["close"])
    ann = 252 if asset_class == "equity" else 365
    vol_pct = float(np.std(rets[-90:]) * np.sqrt(ann) * 100) if len(rets) >= 90 else 0.0
    alloc = suggested_allocation(
        equity, report.composite_score, max_position_pct=max_position_pct, currency=currency,
    )
    inv = alloc["suggested_amount"]

    horizons = []
    for label, days in HORIZONS:
        sim = simulate_horizon(rets, inv, days, score=report.composite_score, leverage=1.0)
        horizons.append({"label": label, **sim})

    projections: Dict[str, List[Dict]] = {}
    for mode_key, lev in projection_modes:
        mode_horizons = []
        for label, days in HORIZONS:
            sim = simulate_horizon(rets, inv, days, score=report.composite_score, leverage=lev)
            mode_horizons.append({"label": label, **sim})
        projections[mode_key] = mode_horizons

    hist = [round(float(x), 6) for x in rets[-MAX_RETURN_HISTORY:]]

    return {
        **report.as_dict(),
        "currency": currency,
        "asset_class": asset_class,
        "confidence": _confidence_label(report.composite_score),
        "volatility_pct": round(vol_pct, 1),
        "allocation": alloc,
        "timeframe": _timeframe_from_report(report, vol_pct),
        "horizons": horizons,
        "projections": projections,
        "daily_returns": hist,
        "simulation": {
            "score": round(float(report.composite_score), 2),
            "return_samples": len(hist),
        },
    }


def scan_universe_symbols(market_data, *, limit: int = DEFAULT_SCAN_LIMIT) -> List[str]:
    """Merge configured symbols with top KuCoin USDT pairs by volume."""
    from backend.config import get_settings

    configured = list(get_settings().symbols)
    try:
        top = market_data.list_top_usdt_symbols(limit=limit)
    except Exception:  # noqa: BLE001
        top = configured
    merged: List[str] = []
    seen = set()
    for sym in top + configured:
        s = sym.upper()
        if s in seen:
            continue
        seen.add(s)
        merged.append(s)
    return merged[: max(limit, len(configured))]


def build_symbol_pick_outlook(
    market_data,
    symbol: str,
    *,
    equity: float,
    timeframe: str = "1d",
    max_position_pct: Optional[float] = None,
    bar_limit: int = 400,
    currency: str = "USD",
    projection_modes=PROJECTION_MODES,
    asset_class: str = "crypto",
) -> Dict:
    """Full probabilistic outlook for one symbol (runners-up drill-down)."""
    try:
        df = market_data.fetch_ohlcv(symbol, timeframe, limit=bar_limit)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    if len(df) < 210:
        return {
            "ok": False,
            "error": f"{symbol}: need ~210 daily bars for outlook, got {len(df)}",
        }
    report = analyze_coin(df, symbol, asset_class=asset_class)
    pick = build_pick_outlook(
        df,
        report,
        equity,
        max_position_pct=max_position_pct,
        currency=currency,
        projection_modes=projection_modes,
        asset_class=asset_class,
    )
    return {"ok": True, "symbol": symbol, "currency": currency, "pick": pick}


def build_daily_pick(
    market_data,
    symbols: Sequence[str],
    *,
    equity: float,
    timeframe: str = "1d",
    max_position_pct: Optional[float] = None,
    bar_limit: int = 400,
    runners_up: int = DEFAULT_RUNNERS_UP,
    universe_key: str = "kucoin_top_usdt_plus_configured",
    currency: str = "USD",
    projection_modes=PROJECTION_MODES,
    asset_class: str = "crypto",
) -> Dict:
    ranked = rank_coins(
        market_data, symbols, timeframe=timeframe, limit_bars=bar_limit, asset_class=asset_class,
    )
    if not ranked:
        return {
            "ok": False,
            "error": "No symbols could be scored (need ~210 daily bars each)",
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }

    top = ranked[0]
    try:
        df = market_data.fetch_ohlcv(top.symbol, timeframe, limit=bar_limit)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "generated_at": dt.datetime.now(dt.timezone.utc).isoformat()}

    pick = build_pick_outlook(
        df, top, equity, max_position_pct=max_position_pct,
        currency=currency, projection_modes=projection_modes, asset_class=asset_class,
    )
    runners = []
    for r in ranked[1 : 1 + runners_up]:
        item = r.as_dict()
        item["confidence"] = _confidence_label(r.composite_score)
        alloc = suggested_allocation(
            equity, r.composite_score, max_position_pct=max_position_pct, currency=currency,
        )
        item["suggested_amount"] = alloc["suggested_amount"]
        item["suggested_usd"] = alloc["suggested_amount"]
        item["suggested_pct"] = alloc["suggested_pct"]
        runners.append(item)

    return {
        "ok": True,
        "market": "crypto" if asset_class == "crypto" else "psx",
        "currency": currency,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "timeframe": timeframe,
        "scan": {
            "symbols_requested": len(symbols),
            "symbols_scored": len(ranked),
            "universe": universe_key,
        },
        "equity": round(float(equity), 2),
        "pick": pick,
        "runners_up": runners,
        "disclaimer": (
            "Probabilistic research outlook only — not financial advice. "
            "Projections bootstrap historical daily returns with a mild score tilt; "
            "future results can differ materially."
        ),
    }


def scan_psx_universe(market_data, *, limit: int = DEFAULT_SCAN_LIMIT) -> List[str]:
    """Return PSX tickers for research scan."""
    if hasattr(market_data, "list_psx_symbols"):
        return market_data.list_psx_symbols(limit=limit)
    from backend.data.psx_symbols import list_psx_symbols

    return list_psx_symbols(limit=limit)


def build_psx_daily_pick(
    market_data,
    *,
    equity: float,
    limit: int = DEFAULT_SCAN_LIMIT,
    max_position_pct: Optional[float] = None,
    bar_limit: int = 400,
    runners_up: int = DEFAULT_RUNNERS_UP,
) -> Dict:
    """Daily long-term hold pick for Pakistan Stock Exchange equities."""
    symbols = scan_psx_universe(market_data, limit=limit)
    if hasattr(market_data, "prefetch_ohlcv"):
        market_data.prefetch_ohlcv(symbols, limit=bar_limit)
    return build_daily_pick(
        market_data,
        symbols,
        equity=equity,
        timeframe="1d",
        max_position_pct=max_position_pct,
        bar_limit=bar_limit,
        runners_up=runners_up,
        universe_key="psx_kse_universe",
        currency="PKR",
        projection_modes=PSX_PROJECTION_MODES,
        asset_class="equity",
    )
