"""On-chain feature scaffold (Phase 5).

A place to plug in on-chain signals (exchange net-flows, whale transfers, active
addresses, stablecoin supply, DEX volume, gas). These typically need a paid data
provider (Glassnode, Nansen, Santiment, Dune) or a node, so this ships as a
structured stub that returns a neutral score and is safe to enable. Wire a real
provider into ``fetch_onchain_score`` and it will flow into the decision blend.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass
class OnchainResult:
    symbol: str
    score: float = 0.0          # -1..1 (bearish..bullish)
    available: bool = False
    signals: List[Dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "score": round(self.score, 4),
            "available": self.available,
            "signals": self.signals,
        }


def fetch_onchain_score(symbol: str) -> OnchainResult:
    """Return a neutral on-chain score until a provider is configured.

    To activate: fetch metrics (e.g. exchange net-flow, whale accumulation),
    normalize each into [-1, 1], average them, and set ``available=True``.
    """
    return OnchainResult(symbol=symbol, score=0.0, available=False, signals=[])
