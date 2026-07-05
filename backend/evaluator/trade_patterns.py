"""Infer patterns from live trade / position / signal data."""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.storage.models import Position, Signal


def _band(confidence: Optional[float]) -> str:
    if confidence is None:
        return "unknown"
    c = float(confidence)
    if c < 40:
        return "low (<40)"
    if c < 55:
        return "mid (40–55)"
    if c < 70:
        return "high (55–70)"
    return "very_high (70+)"


def _bucket(rows: List[Position], key_fn) -> List[Dict]:
    groups: Dict[str, List[float]] = defaultdict(list)
    for p in rows:
        groups[key_fn(p)].append(float(p.realized_pnl or 0))
    out = []
    for name, pnls in sorted(groups.items(), key=lambda x: sum(x[1]), reverse=True):
        wins = len([x for x in pnls if x > 0])
        out.append({
            "bucket": name,
            "trades": len(pnls),
            "win_rate_pct": round(wins / len(pnls) * 100, 1) if pnls else 0,
            "total_pnl": round(sum(pnls), 2),
            "avg_pnl": round(sum(pnls) / len(pnls), 2) if pnls else 0,
        })
    return out


def analyze_trade_patterns(db: Session, *, mode: str = "demo") -> Dict:
    """Mine closed positions (+ linked signals) for actionable patterns."""
    closed = list(
        db.scalars(
            select(Position)
            .where(Position.status == "closed", Position.mode == mode)
            .order_by(Position.closed_at.asc())
        ).all()
    )
    if not closed:
        return {
            "mode": mode,
            "closed_trades": 0,
            "available": False,
            "summary": "No closed trades yet — patterns will appear after the engine runs.",
            "by_strategy": [],
            "by_symbol": [],
            "by_confidence_band": [],
            "by_side": [],
            "by_hour_utc": [],
            "insights": [],
        }

    signal_map: Dict[int, Signal] = {}
    sig_ids = [p.signal_id for p in closed if p.signal_id]
    if sig_ids:
        for sig in db.scalars(select(Signal).where(Signal.id.in_(sig_ids))).all():
            signal_map[sig.id] = sig

    def hour_bucket(p: Position) -> str:
        if not p.opened_at:
            return "unknown"
        return f"{p.opened_at.hour:02d}:00 UTC"

    def conf_band(p: Position) -> str:
        conf = p.confidence
        if p.signal_id and p.signal_id in signal_map:
            conf = signal_map[p.signal_id].confidence
        return _band(conf)

    by_strategy = _bucket(closed, lambda p: p.strategy or "unknown")
    by_symbol = _bucket(closed, lambda p: p.symbol)
    by_conf = _bucket(closed, conf_band)
    by_side = _bucket(closed, lambda p: p.side or "long")
    by_hour = _bucket(closed, hour_bucket)

    total_pnl = sum(p.realized_pnl for p in closed)
    wins = len([p for p in closed if p.realized_pnl > 0])
    insights: List[str] = []

    if by_strategy:
        best_s = max(by_strategy, key=lambda r: r["total_pnl"])
        worst_s = min(by_strategy, key=lambda r: r["total_pnl"])
        if best_s["total_pnl"] > 0:
            insights.append(
                f"Best live strategy: {best_s['bucket']} ({best_s['total_pnl']:+.0f} USD, "
                f"{best_s['win_rate_pct']}% win rate over {best_s['trades']} trades)."
            )
        if worst_s["total_pnl"] < 0:
            insights.append(
                f"Weakest live strategy: {worst_s['bucket']} ({worst_s['total_pnl']:+.0f} USD)."
            )

    if by_conf:
        best_c = max(by_conf, key=lambda r: r["avg_pnl"])
        worst_c = min(by_conf, key=lambda r: r["avg_pnl"])
        if best_c["trades"] >= 3 and worst_c["trades"] >= 3:
            insights.append(
                f"Confidence band {best_c['bucket']} averages {best_c['avg_pnl']:+.2f} USD/trade; "
                f"{worst_c['bucket']} averages {worst_c['avg_pnl']:+.2f}."
            )

    if by_symbol:
        top_sym = sorted(by_symbol, key=lambda r: r["total_pnl"], reverse=True)[:3]
        sym_txt = ", ".join(f"{r['bucket']} ({r['total_pnl']:+.0f})" for r in top_sym if r["trades"] >= 2)
        if sym_txt:
            insights.append(f"Top symbols by realized PnL: {sym_txt}.")

    return {
        "mode": mode,
        "closed_trades": len(closed),
        "available": True,
        "win_rate_pct": round(wins / len(closed) * 100, 1),
        "total_pnl": round(total_pnl, 2),
        "summary": (
            f"{len(closed)} closed trades · {wins / len(closed) * 100:.1f}% win rate · "
            f"{total_pnl:+.2f} USD total."
        ),
        "by_strategy": by_strategy[:8],
        "by_symbol": by_symbol[:10],
        "by_confidence_band": by_conf,
        "by_side": by_side,
        "by_hour_utc": sorted(by_hour, key=lambda r: r["bucket"]),
        "insights": insights,
    }
