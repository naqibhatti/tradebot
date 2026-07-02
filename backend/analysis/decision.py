"""Decision engine: blend technical + sentiment analysis into a confidence score.

Output
------
Decision(direction, confidence 0-100, ta_score, sentiment_score, breakdown)

The breakdown is a structured dict (persisted on the Signal row) that the
dashboard renders to explain *why* a trade was taken: the per-indicator TA
contributions and the per-source sentiment contributions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from backend.analysis.sentiment import SentimentResult, analyze_symbol
from backend.analysis.technical import TechnicalAnalysis, analyze as analyze_technical


@dataclass
class Decision:
    symbol: str
    price: float
    direction: str          # "long" | "short" | "flat"
    confidence: float       # 0-100
    ta_score: float         # -1..1
    sentiment_score: float  # -1..1
    technical: TechnicalAnalysis
    sentiment: SentimentResult
    breakdown: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "price": self.price,
            "direction": self.direction,
            "confidence": round(self.confidence, 2),
            "ta_score": round(self.ta_score, 4),
            "sentiment_score": round(self.sentiment_score, 4),
            "breakdown": self.breakdown,
        }


def evaluate(
    df: pd.DataFrame,
    symbol: str,
    ta_weight: float = 0.7,
    sentiment_weight: float = 0.3,
    use_sentiment: bool = True,
    allow_short: bool = False,
) -> Decision:
    technical = analyze_technical(df, symbol)

    if use_sentiment:
        sentiment = analyze_symbol(symbol)
    else:
        sentiment = SentimentResult(symbol=symbol, score=0.0, sources=[])

    # Normalize blend weights.
    total_w = (ta_weight + sentiment_weight) or 1.0
    tw = ta_weight / total_w
    sw = sentiment_weight / total_w

    blended = technical.score * tw + sentiment.score * sw  # -1..1

    # Direction: long or flat for spot; long/short/flat when shorting is allowed
    # (futures).
    if blended > 0:
        direction = "long"
    elif blended < 0:
        direction = "short" if allow_short else "flat"
    else:
        direction = "flat"

    # Confidence: magnitude of conviction mapped to 0-100.
    confidence = abs(blended) * 100.0
    confidence = max(0.0, min(100.0, confidence))

    breakdown = {
        "weights": {"ta": round(tw, 3), "sentiment": round(sw, 3)},
        "blended_score": round(blended, 4),
        "technical": technical.as_dict(),
        "sentiment": sentiment.as_dict(),
    }

    return Decision(
        symbol=symbol,
        price=technical.price,
        direction=direction,
        confidence=confidence,
        ta_score=technical.score,
        sentiment_score=sentiment.score,
        technical=technical,
        sentiment=sentiment,
        breakdown=breakdown,
    )
