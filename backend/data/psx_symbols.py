"""Pakistan Stock Exchange (PSX) symbol universe for research scans.

Symbols are KSE-100 / liquid PSX names fetched from the official data portal.
"""
from __future__ import annotations

from typing import List

# KSE-100 constituents and liquid large-caps (display tickers, no suffix).
PSX_UNIVERSE: List[str] = [
    "ABL", "ABOT", "AGP", "AHCL", "AICL", "AIRLINK", "AKBL", "APL", "ATRL", "BAFL",
    "BAHL", "BOP", "BWCL", "CHCC", "CNERGY", "COLG", "CPHL", "DCR", "DGKC", "EFERT",
    "ENGROH", "FABL", "FATIMA", "FCCL", "FFC", "FFL", "GAL", "GHGL", "GLAXO", "HALEON",
    "HBL", "HCAR", "HINOON", "HMB", "HUBC", "ILP", "INIL", "ISL", "JDWS", "JVDC",
    "KEL", "KOHC", "KTML", "LCI", "LOTCHEM", "LUCK", "MARI", "MCB", "MEBL", "MLCF",
    "MTL", "MUREB", "NATF", "NBP", "NESTLE", "NML", "NPL", "OGDC", "PAEL", "PAKT",
    "PIOC", "POL", "PPL", "PSO", "PSX", "PTC", "SAZEW", "SEARL", "SHFA", "SNGP",
    "SRVI", "SSGC", "SYS", "TGL", "TRG", "UBL", "UNITY", "WAVES", "WTL",
]

DEFAULT_PSX_SCAN_LIMIT = 80


def normalize_psx_symbol(symbol: str) -> str:
    """Return display symbol without exchange suffix."""
    s = symbol.upper().strip()
    for suffix in (".KA", ".KSE"):
        if s.endswith(suffix):
            return s[: -len(suffix)]
    return s


def to_yahoo_symbol(symbol: str) -> str:
    """Legacy helper — PSX data now uses the official portal, not Yahoo."""
    return normalize_psx_symbol(symbol)


def list_psx_symbols(*, limit: int = DEFAULT_PSX_SCAN_LIMIT) -> List[str]:
    return PSX_UNIVERSE[: max(1, min(int(limit), len(PSX_UNIVERSE)))]
