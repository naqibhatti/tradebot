"""Market benchmark for evaluator return comparisons."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

_log = logging.getLogger(__name__)

# User goal band for plain-language summaries (annualized).
TARGET_ANNUAL_LOW_PCT = 11.0
TARGET_ANNUAL_HIGH_PCT = 13.0

BENCHMARK_SYMBOL = "BTC/USDT"


def annualize_return(total_return_pct: float, months: int) -> float:
    """Convert a total return over ``months`` to an annualized percentage."""
    months = max(1, int(months))
    r = float(total_return_pct) / 100.0
    try:
        ann = ((1.0 + r) ** (12.0 / months) - 1.0) * 100.0
    except (OverflowError, ValueError):
        ann = total_return_pct * (12.0 / months)
    return round(ann, 2)


def _buy_hold_return_pct(closes) -> Optional[float]:
    if closes is None or len(closes) < 2:
        return None
    start = float(closes.iloc[0])
    end = float(closes.iloc[-1])
    if start <= 0:
        return None
    return round((end / start - 1.0) * 100.0, 2)


def compute_market_benchmark(months: int, *, symbols: Optional[List[str]] = None) -> Dict:
    """BTC buy-and-hold (+ optional equal-weight universe) over the test window."""
    months = max(1, int(months))
    bars = months * 30 + 20
    out: Dict = {
        "months": months,
        "btc_symbol": BENCHMARK_SYMBOL,
        "target_annual_low_pct": TARGET_ANNUAL_LOW_PCT,
        "target_annual_high_pct": TARGET_ANNUAL_HIGH_PCT,
    }
    try:
        from backend.config import get_settings
        from backend.data.market_data import get_market_data

        md = get_market_data()
        df = md.fetch_ohlcv_history(BENCHMARK_SYMBOL, "1d", bars=bars)
        btc_total = _buy_hold_return_pct(df["close"] if df is not None else None)
        if btc_total is not None:
            out["btc_total_return_pct"] = btc_total
            out["btc_annualized_pct"] = annualize_return(btc_total, months)
            out["label"] = f"{BENCHMARK_SYMBOL} buy & hold"
    except Exception as exc:  # noqa: BLE001
        _log.debug("Benchmark fetch failed: %s", exc)
        out["error"] = str(exc)

    uni_syms = symbols or []
    if uni_syms:
        rets = []
        try:
            from backend.data.market_data import get_market_data

            md = get_market_data()
            for sym in uni_syms[:12]:
                try:
                    df = md.fetch_ohlcv_history(sym, "1d", bars=bars)
                    r = _buy_hold_return_pct(df["close"] if df is not None else None)
                    if r is not None:
                        rets.append(r)
                except Exception:  # noqa: BLE001
                    continue
            if rets:
                avg = sum(rets) / len(rets)
                out["universe_avg_total_return_pct"] = round(avg, 2)
                out["universe_annualized_pct"] = annualize_return(avg, months)
                out["universe_symbols"] = len(rets)
        except Exception:  # noqa: BLE001
            pass

    return out


def benchmark_comparison(
    strategy_total_return_pct: float,
    months: int,
    benchmark: Dict,
) -> Dict:
    """Compare strategy return to BTC benchmark and 11–13% annual goal."""
    ann = annualize_return(strategy_total_return_pct, months)
    btc_ann = benchmark.get("btc_annualized_pct")
    btc_total = benchmark.get("btc_total_return_pct")
    uni_ann = benchmark.get("universe_annualized_pct")

    beats_btc = None
    if btc_ann is not None:
        beats_btc = ann > float(btc_ann)

    on_target = TARGET_ANNUAL_LOW_PCT <= ann <= TARGET_ANNUAL_HIGH_PCT
    above_target = ann >= TARGET_ANNUAL_HIGH_PCT
    below_target = ann < TARGET_ANNUAL_LOW_PCT

    if on_target:
        target_status = "on_target"
        target_label = f"On track ({TARGET_ANNUAL_LOW_PCT:.0f}–{TARGET_ANNUAL_HIGH_PCT:.0f}% goal)"
    elif above_target:
        target_status = "above_target"
        target_label = f"Above {TARGET_ANNUAL_HIGH_PCT:.0f}% goal"
    else:
        target_status = "below_target"
        target_label = f"Below {TARGET_ANNUAL_LOW_PCT:.0f}% goal"

    one_liner_parts = [f"Annualized strategy return ~{ann:.1f}%"]
    if btc_ann is not None:
        diff = ann - float(btc_ann)
        if diff > 0:
            one_liner_parts.append(f"beats BTC buy-hold ({btc_ann:.1f}% ann.) by {diff:.1f} pts")
        else:
            one_liner_parts.append(f"trails BTC buy-hold ({btc_ann:.1f}% ann.) by {abs(diff):.1f} pts")
    one_liner_parts.append(target_label)

    return {
        "annualized_pct": ann,
        "period_return_pct": round(float(strategy_total_return_pct), 2),
        "btc_annualized_pct": btc_ann,
        "btc_period_return_pct": btc_total,
        "universe_annualized_pct": uni_ann,
        "beats_btc": beats_btc,
        "target_status": target_status,
        "target_label": target_label,
        "one_liner": " — ".join(one_liner_parts) + ".",
    }
