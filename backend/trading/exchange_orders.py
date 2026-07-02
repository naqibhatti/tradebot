"""Exchange-native stop-loss / take-profit orders (KuCoin futures via ccxt).

Placed immediately after entry so protection survives a bot outage. Best-effort:
if the exchange rejects the order, the engine still manages soft stops in-loop.
"""
from __future__ import annotations

import logging
from typing import Optional, Tuple

from backend.data.market_data import MarketData

_log = logging.getLogger("tradebot.exchange_orders")


def _perp(market: MarketData, symbol: str) -> str:
    return MarketData.perp_symbol(symbol)


def place_futures_stop_loss(
    market: MarketData,
    *,
    symbol: str,
    side: str,
    qty: float,
    stop_price: float,
    leverage: float,
) -> Optional[str]:
    """Place a reduce-only stop-market order. Returns exchange order id or None."""
    if stop_price <= 0 or qty <= 0:
        return None
    close_side = "sell" if side == "long" else "buy"
    stop_dir = "down" if side == "long" else "up"
    ex = market.get_futures_exchange()
    perp = _perp(market, symbol)
    try:
        ex.load_markets()
        lev = int(max(1, min(125, leverage)))
        try:
            ex.set_leverage(lev, perp)
        except Exception:  # noqa: BLE001
            pass
        params = {
            "stop": stop_dir,
            "stopPrice": stop_price,
            "reduceOnly": True,
        }
        order = ex.create_order(perp, "market", close_side, qty, None, params)
        oid = str(order.get("id") or "")
        if oid:
            _log.info("Placed futures SL %s %s @ %.6f id=%s", symbol, side, stop_price, oid)
        return oid or None
    except Exception as exc:  # noqa: BLE001
        _log.warning("Futures stop-loss order failed for %s: %s", symbol, exc)
        return None


def place_futures_take_profit(
    market: MarketData,
    *,
    symbol: str,
    side: str,
    qty: float,
    tp_price: float,
    leverage: float,
) -> Optional[str]:
    """Place a reduce-only take-profit trigger. Returns exchange order id or None."""
    if tp_price <= 0 or qty <= 0:
        return None
    close_side = "sell" if side == "long" else "buy"
    stop_dir = "up" if side == "long" else "down"
    ex = market.get_futures_exchange()
    perp = _perp(market, symbol)
    try:
        ex.load_markets()
        lev = int(max(1, min(125, leverage)))
        try:
            ex.set_leverage(lev, perp)
        except Exception:  # noqa: BLE001
            pass
        params = {
            "stop": stop_dir,
            "stopPrice": tp_price,
            "reduceOnly": True,
        }
        order = ex.create_order(perp, "market", close_side, qty, None, params)
        oid = str(order.get("id") or "")
        if oid:
            _log.info("Placed futures TP %s %s @ %.6f id=%s", symbol, side, tp_price, oid)
        return oid or None
    except Exception as exc:  # noqa: BLE001
        _log.warning("Futures take-profit order failed for %s: %s", symbol, exc)
        return None


def cancel_exchange_order(market: MarketData, symbol: str, order_id: str, futures: bool = True) -> None:
    if not order_id:
        return
    try:
        if futures:
            ex = market.get_futures_exchange()
            perp = _perp(market, symbol)
            ex.cancel_order(order_id, perp)
        else:
            market.exchange.cancel_order(order_id, symbol)
    except Exception as exc:  # noqa: BLE001
        _log.debug("Cancel order %s failed (may already be filled): %s", order_id, exc)


def sync_bracket_orders(
    market: MarketData,
    *,
    symbol: str,
    side: str,
    qty: float,
    stop_loss: float,
    take_profit: float,
    leverage: float,
    old_stop_id: str = "",
    old_tp_id: str = "",
) -> Tuple[Optional[str], Optional[str]]:
    """Cancel old bracket orders and place updated stop + take-profit."""
    cancel_exchange_order(market, symbol, old_stop_id, futures=True)
    cancel_exchange_order(market, symbol, old_tp_id, futures=True)
    sl_id = place_futures_stop_loss(
        market, symbol=symbol, side=side, qty=qty, stop_price=stop_loss, leverage=leverage,
    )
    tp_id = place_futures_take_profit(
        market, symbol=symbol, side=side, qty=qty, tp_price=take_profit, leverage=leverage,
    )
    return sl_id, tp_id


def cancel_bracket_orders(market: MarketData, symbol: str, stop_id: str, tp_id: str) -> None:
    cancel_exchange_order(market, symbol, stop_id, futures=True)
    cancel_exchange_order(market, symbol, tp_id, futures=True)
