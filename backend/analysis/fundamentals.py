"""Fundamental valuation scoring for equities (PSX).

Turns raw company fundamentals (P/E, EPS, dividend yield, market cap) into a
0-100 quality/valuation score with an interpretable verdict and factor
breakdown, then blends it with the technical composite so the final
recommendation reflects both price action *and* valuation — not statistics
alone. Everything degrades gracefully: missing metrics simply lower coverage,
and a total absence of data yields ``None`` (caller falls back to TA-only).
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

# Blend weight of fundamentals vs technicals in the final "overall" score.
FUNDAMENTAL_BLEND = 0.40

_FACTOR_WEIGHTS = {
    "valuation": 0.40,
    "profitability": 0.25,
    "dividend": 0.20,
    "size": 0.15,
}


def _clip(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(max(lo, min(hi, x)))


def _valuation_score(pe: Optional[float]) -> Optional[float]:
    """Reward reasonable earnings multiples; punish loss/expensive extremes."""
    if pe is None or pe <= 0:
        return None
    if pe < 5:
        return 62.0  # very cheap — could be a value trap
    if pe <= 10:
        return _clip(90.0 - (10.0 - pe) * 2.0)      # 80..90
    if pe <= 15:
        return _clip(88.0 - (pe - 10.0) * 3.0)      # 73..88
    if pe <= 25:
        return _clip(73.0 - (pe - 15.0) * 3.5)      # 38..73
    if pe <= 40:
        return _clip(38.0 - (pe - 25.0) * 1.5)      # 15.5..38
    return 12.0


def _profitability_score(eps: Optional[float], pe: Optional[float]) -> Optional[float]:
    if eps is not None:
        return 15.0 if eps <= 0 else 76.0
    if pe is not None:
        # A positive TTM P/E implies positive trailing earnings.
        return 72.0 if pe > 0 else 15.0
    return None


def _dividend_score(dy: Optional[float]) -> Optional[float]:
    if dy is None:
        return None
    if dy <= 0:
        return 45.0
    if dy < 6:
        return _clip(55.0 + dy * 5.0)               # 55..85
    if dy <= 10:
        return _clip(85.0 - (dy - 6.0) * 2.0)       # 77..85
    if dy <= 15:
        return _clip(77.0 - (dy - 10.0) * 4.0)      # 57..77 (sustainability risk)
    return 50.0


def _size_score(market_cap: Optional[float]) -> Optional[float]:
    if not market_cap or market_cap <= 0:
        return None
    # log10(1e9)=9 -> ~45 ; log10(1e12)=12 -> ~88
    return _clip(45.0 + (math.log10(market_cap) - 9.0) * (43.0 / 3.0), 20.0, 90.0)


def _verdict(pe: Optional[float], eps: Optional[float]) -> str:
    if (eps is not None and eps <= 0) or (eps is None and pe is not None and pe <= 0):
        return "loss_making"
    if pe is None:
        return "unrated"
    if pe < 9:
        return "undervalued"
    if pe <= 18:
        return "fairly_valued"
    if pe <= 30:
        return "richly_valued"
    return "expensive"


def score_fundamentals(
    raw: Optional[Dict],
    price: float,
    *,
    asset_class: str = "equity",
) -> Optional[Dict]:
    """Score raw company fundamentals into a 0-100 block, or ``None`` if N/A."""
    if asset_class != "equity" or not raw:
        return None

    pe = raw.get("pe_ttm")
    eps = raw.get("eps_ttm")
    if eps is None and pe and pe > 0 and price > 0:
        eps = round(price / pe, 4)  # derive trailing EPS from P/E when absent
    dividend_yield = raw.get("dividend_yield_pct")
    market_cap = raw.get("market_cap")
    earnings_yield = round(100.0 / pe, 2) if pe and pe > 0 else None
    book_value = raw.get("book_value")
    pb_ratio = round(price / book_value, 2) if book_value and book_value > 0 and price > 0 else None

    components = {
        "valuation": (
            _valuation_score(pe),
            (f"P/E {pe:.1f}" if pe else "P/E n/a")
            + (f" · E/P {earnings_yield:.1f}%" if earnings_yield is not None else ""),
        ),
        "profitability": (
            _profitability_score(eps, pe),
            ("loss-making" if (eps is not None and eps <= 0) else
             (f"EPS {eps:.2f}" if eps is not None else "earnings n/a")),
        ),
        "dividend": (
            _dividend_score(dividend_yield),
            f"yield {dividend_yield:.1f}%" if dividend_yield is not None else "no dividend data",
        ),
        "size": (
            _size_score(market_cap),
            f"mkt cap {market_cap/1e9:.1f}B" if market_cap else "size n/a",
        ),
    }

    factors: List[Dict] = []
    weighted, wsum = 0.0, 0.0
    for key, (score, detail) in components.items():
        if score is None:
            continue
        w = _FACTOR_WEIGHTS[key]
        weighted += score * w
        wsum += w
        factors.append({
            "name": key.replace("_", " ").title(),
            "score": round(score, 1),
            "detail": detail,
        })

    if wsum <= 0:
        return None

    fund_score = round(weighted / wsum, 1)
    coverage = round(wsum / sum(_FACTOR_WEIGHTS.values()), 2)
    verdict = _verdict(pe, eps)

    return {
        "score": fund_score,
        "verdict": verdict,
        "coverage": coverage,
        "factors": factors,
        "metrics": {
            "pe_ttm": pe,
            "eps_ttm": eps,
            "earnings_yield_pct": earnings_yield,
            "dividend_yield_pct": dividend_yield,
            "market_cap": market_cap,
            "pb_ratio": pb_ratio,
            "shares": raw.get("shares"),
            "book_value": raw.get("book_value"),
            "sector": raw.get("sector"),
            "company": raw.get("company"),
        },
    }


def _base_recommendation(score: float) -> str:
    if score >= 75:
        return "strong_accumulate"
    if score >= 62:
        return "accumulate"
    if score >= 38:
        return "hold"
    return "avoid"


def blend_overall(technical_score: float, fundamentals: Optional[Dict]) -> Dict:
    """Combine the technical composite with the fundamental score.

    Returns the overall 0-100 score, a recommendation that respects hard
    valuation rules (loss-making can't be a strong buy; very expensive is
    downgraded), and human-readable notes explaining any adjustment.
    """
    ta = float(technical_score)
    notes: List[str] = []

    if not fundamentals or fundamentals.get("score") is None:
        return {
            "overall_score": round(ta, 1),
            "recommendation": _base_recommendation(ta),
            "fundamentals_available": False,
            "notes": ["Fundamentals unavailable — recommendation is technical-only."],
        }

    fund = float(fundamentals["score"])
    verdict = fundamentals.get("verdict", "unrated")
    overall = (1.0 - FUNDAMENTAL_BLEND) * ta + FUNDAMENTAL_BLEND * fund

    if verdict == "loss_making":
        overall = min(overall, 52.0)
        notes.append("Loss-making (negative earnings) — upside capped.")
    elif verdict == "expensive":
        overall -= 6.0
        notes.append("Expensive valuation (high P/E) — score reduced.")
    elif verdict == "undervalued":
        notes.append("Attractive valuation (low P/E).")

    overall = _clip(overall)
    rec = _base_recommendation(overall)
    if verdict == "loss_making" and rec in ("strong_accumulate", "accumulate"):
        rec = "hold"
        notes.append("Recommendation held back to 'hold' due to negative earnings.")

    return {
        "overall_score": round(overall, 1),
        "recommendation": rec,
        "fundamentals_available": True,
        "notes": notes,
    }
