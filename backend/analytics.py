"""Performance analytics from closed positions and trades."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.storage.models import BalanceSnapshot, Position, Trade


def _r_multiple(pos: Position) -> float:
    risk = abs(pos.entry_price - pos.initial_stop) * pos.qty if pos.initial_stop else 0.0
    if risk <= 0:
        return 0.0
    return pos.realized_pnl / risk


def _utc_today_start() -> dt.datetime:
    now = dt.datetime.now(dt.timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _pnl_pct(delta: float, base: float) -> float:
    return (delta / base * 100.0) if base > 0 else 0.0


def _day_start_equity(db: Session, mode: str, current_equity: float) -> float:
    start = _utc_today_start()
    row = db.scalars(
        select(BalanceSnapshot)
        .where(BalanceSnapshot.mode == mode, BalanceSnapshot.created_at >= start)
        .order_by(BalanceSnapshot.created_at.asc())
        .limit(1)
    ).first()
    if row:
        return row.equity
    row = db.scalars(
        select(BalanceSnapshot)
        .where(BalanceSnapshot.mode == mode, BalanceSnapshot.created_at < start)
        .order_by(BalanceSnapshot.created_at.desc())
        .limit(1)
    ).first()
    return row.equity if row else current_equity


def _baseline_equity(db: Session, mode: str, current_equity: float, paper_balance: float) -> float:
    if mode == "demo":
        return paper_balance
    row = db.scalars(
        select(BalanceSnapshot)
        .where(BalanceSnapshot.mode == mode)
        .order_by(BalanceSnapshot.created_at.asc())
        .limit(1)
    ).first()
    return row.equity if row else current_equity


def compute_dashboard_pnl(
    db: Session,
    mode: str,
    current_equity: float,
    paper_balance: float,
    closed_count: int,
) -> dict:
    """Daily / cumulative P&L for the main dashboard (equity-based %)."""
    start = _utc_today_start()
    closed_today = list(
        db.scalars(
            select(Position).where(
                Position.status == "closed",
                Position.mode == mode,
                Position.closed_at >= start,
            )
        ).all()
    )

    day_start = _day_start_equity(db, mode, current_equity)
    baseline = _baseline_equity(db, mode, current_equity, paper_balance)

    daily_pnl = current_equity - day_start
    cumulative_pnl = current_equity - baseline

    return {
        "daily_pnl": round(daily_pnl, 2),
        "daily_pnl_pct": round(_pnl_pct(daily_pnl, day_start), 2),
        "daily_closed_count": len(closed_today),
        "daily_realized_pnl": round(sum(p.realized_pnl for p in closed_today), 2),
        "cumulative_pnl": round(cumulative_pnl, 2),
        "cumulative_pnl_pct": round(_pnl_pct(cumulative_pnl, baseline), 2),
        "cumulative_closed_count": closed_count,
        "day_start_equity": round(day_start, 2),
        "baseline_equity": round(baseline, 2),
    }


def compute_analytics(db: Session, mode: str) -> dict:
    """Aggregate closed-trade stats for the dashboard."""
    closed = list(
        db.scalars(
            select(Position).where(Position.status == "closed", Position.mode == mode)
            .order_by(Position.closed_at.asc())
        ).all()
    )
    if not closed:
        return {
            "mode": mode,
            "closed_trades": 0,
            "win_rate_pct": 0.0,
            "total_pnl": 0.0,
            "avg_r": 0.0,
            "profit_factor": 0.0,
            "fee_drag": 0.0,
            "by_strategy": [],
            "by_regime": [],
            "rolling_win_rate": [],
        }

    wins = [p for p in closed if p.realized_pnl > 0]
    losses = [p for p in closed if p.realized_pnl < 0]
    gross_win = sum(p.realized_pnl for p in wins)
    gross_loss = abs(sum(p.realized_pnl for p in losses))
    total_pnl = sum(p.realized_pnl for p in closed)
    rs = [_r_multiple(p) for p in closed if p.initial_stop]

    exit_trades = list(
        db.scalars(select(Trade).where(Trade.mode == mode, Trade.kind == "exit")).all()
    )
    total_fees = sum(t.fee for t in exit_trades)
    gross_abs = sum(abs(p.realized_pnl) for p in closed) or 1.0

    by_strat: Dict[str, List[float]] = defaultdict(list)
    for p in closed:
        by_strat[p.strategy or "unknown"].append(p.realized_pnl)

    strat_rows = []
    for name, pnls in sorted(by_strat.items()):
        w = len([x for x in pnls if x > 0])
        strat_rows.append({
            "strategy": name,
            "trades": len(pnls),
            "win_rate_pct": round(w / len(pnls) * 100, 1) if pnls else 0,
            "pnl": round(sum(pnls), 2),
        })

    # Rolling 10-trade win rate
    rolling = []
    for i in range(9, len(closed)):
        window = closed[i - 9 : i + 1]
        wr = len([p for p in window if p.realized_pnl > 0]) / 10 * 100
        ts = window[-1].closed_at.isoformat() if window[-1].closed_at else ""
        rolling.append({"at": ts, "win_rate_pct": round(wr, 1)})

    return {
        "mode": mode,
        "closed_trades": len(closed),
        "win_rate_pct": round(len(wins) / len(closed) * 100, 1),
        "total_pnl": round(total_pnl, 2),
        "avg_r": round(sum(rs) / len(rs), 2) if rs else 0.0,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else 0.0,
        "fee_drag": round(total_fees / gross_abs * 100, 2),
        "by_strategy": strat_rows,
        "rolling_win_rate": rolling[-30:],
    }
