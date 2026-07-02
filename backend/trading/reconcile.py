"""Reconcile local position state with the KuCoin exchange (live mode).

Runs at the start of each engine cycle when live credentials are available.
Closes DB positions that no longer exist on the exchange; logs orphans.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Dict, List, Set

from sqlalchemy.orm import Session

from backend.data.market_data import MarketData
from backend.storage.models import Position
from backend.trading.brokers import BrokerBase, normalize_symbol

_log = logging.getLogger("tradebot.reconcile")


def _fetch_futures_positions(market: MarketData) -> Dict[str, dict]:
    """Return {BASE/USDT: position_dict} for open futures contracts."""
    out: Dict[str, dict] = {}
    try:
        ex = market.get_futures_exchange()
        raw = ex.fetch_positions()
        for p in raw or []:
            contracts = float(p.get("contracts") or p.get("contractSize") or 0)
            if abs(contracts) < 1e-12:
                continue
            sym = p.get("symbol") or ""
            # ccxt kucoinfutures: "BTC/USDT:USDT" -> "BTC/USDT"
            base = sym.split(":")[0] if ":" in sym else sym
            base = normalize_symbol(base)
            out[base] = p
    except Exception as exc:  # noqa: BLE001
        _log.warning("fetch_positions failed: %s", exc)
    return out


def reconcile_live_positions(
    db: Session,
    broker,
    market: MarketData,
    mode: str,
    market_type: str,
    prices: Dict[str, float],
    log_fn=None,
) -> int:
    """Sync DB open positions with exchange. Returns count of positions closed in DB."""
    if mode != "live" or market_type != "futures":
        return 0
    if not hasattr(market, "get_futures_exchange"):
        return 0

    exchange_pos = _fetch_futures_positions(market)
    exchange_syms: Set[str] = set(exchange_pos.keys())
    db_open = BrokerBase.active_open_positions(db, mode, market_type=market_type)
    closed = 0

    for pos in db_open:
        if getattr(pos, "strategy", "") == "nco_launch":
            continue
        sym = normalize_symbol(pos.symbol)
        if sym in exchange_syms:
            continue
        # Position gone on exchange — mark closed in DB.
        price = prices.get(sym, pos.entry_price)
        pos.status = "closed"
        pos.closed_at = dt.datetime.now(dt.timezone.utc)
        pos.exit_price = price
        msg = f"Reconcile: {sym} closed on exchange — synced DB"
        _log.info(msg)
        if log_fn:
            log_fn("warn", msg)
        closed += 1

    db_syms = {normalize_symbol(p.symbol) for p in db_open}
    for sym in exchange_syms - db_syms:
        msg = f"Reconcile: exchange has open {sym} not tracked in DB — review manually"
        _log.warning(msg)
        if log_fn:
            log_fn("warn", msg)

    return closed
