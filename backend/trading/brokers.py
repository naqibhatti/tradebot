"""Broker abstraction: paper (demo) and live KuCoin execution.

Both brokers share the same interface so the engine code is identical
regardless of mode. They are responsible for executing an order and writing the
resulting ``Trade`` / ``Position`` rows.

PaperBroker
-----------
Demo mode. Cash is derived deterministically from recorded demo trades
(starting virtual balance +/- fills), so it survives restarts with no extra
state. Fills use the live KuCoin price plus a configurable slippage + fee model,
which means demo trades are simulated on *real, real-time* market prices.

LiveKuCoinBroker
----------------
Places real market orders via ccxt. Requires API credentials and is opt-in.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import MAKER_FEE, TAKER_FEE, get_settings
from backend.data.market_data import MarketData, get_market_data, get_private_market_data
from backend.storage.models import Position, Trade

PAPER_SLIPPAGE = 0.0005  # 0.05% adverse slippage applied to paper fills
MIN_POSITION_QTY = 1e-8    # treat smaller remainders as flat (partial-exit dust)


def normalize_symbol(symbol: str) -> str:
    return symbol.strip().upper()


@dataclass
class Account:
    mode: str
    cash: float
    equity: float
    positions_value: float

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "cash": round(self.cash, 2),
            "equity": round(self.equity, 2),
            "positions_value": round(self.positions_value, 2),
        }


def _liquidation_price(side: str, entry: float, leverage: float) -> float:
    """Approximate isolated-margin liquidation price (ignores maintenance margin)."""
    if leverage <= 1.0:
        return 0.0
    if side == "long":
        return entry * (1 - 1.0 / leverage)
    return entry * (1 + 1.0 / leverage)


class BrokerBase:
    mode = "base"

    def __init__(self, market: MarketData) -> None:
        self.market = market

    def get_account(self, db: Session, prices: Dict[str, float]) -> Account:
        raise NotImplementedError

    def open_position(
        self,
        db: Session,
        *,
        symbol: str,
        side: str,
        qty: float,
        price: float,
        stop_loss: float,
        take_profit: float,
        confidence: float,
        signal_id: Optional[int],
        market_type: str = "spot",
        leverage: float = 1.0,
        margin: float = 0.0,
        strategy: str = "blended",
        atr: float = 0.0,
        maker: bool = False,
        use_exchange_stops: bool = False,
    ) -> Position:
        raise NotImplementedError

    def close_position(
        self, db: Session, position: Position, price: float, reason: str, maker: bool = False
    ) -> Trade:
        raise NotImplementedError

    def close_partial(
        self, db: Session, position: Position, price: float, qty: float, reason: str,
        maker: bool = False,
    ) -> Trade:
        """Close part of a position, leaving the remainder open. Default: no-op
        fallback to a full close if qty >= position qty."""
        raise NotImplementedError

    # -- shared helpers ---------------------------------------------------
    @staticmethod
    def open_positions(
        db: Session, mode: str, market_type: str | None = None
    ) -> List[Position]:
        conds = [Position.status == "open", Position.mode == mode]
        if market_type:
            conds.append(Position.market_type == market_type)
        return list(db.scalars(select(Position).where(*conds)).all())

    @staticmethod
    def active_open_positions(
        db: Session, mode: str, market_type: str | None = None
    ) -> List[Position]:
        """Open positions with meaningful size; auto-closes dust remainders."""
        positions = BrokerBase.open_positions(db, mode, market_type=market_type)
        active: List[Position] = []
        now = dt.datetime.now(dt.timezone.utc)
        for p in positions:
            if p.qty <= MIN_POSITION_QTY:
                p.status = "closed"
                p.closed_at = now
                if not p.exit_price:
                    p.exit_price = p.entry_price
            else:
                active.append(p)
        return active

    @staticmethod
    def find_open_position(
        db: Session, mode: str, symbol: str, market_type: str
    ) -> Position | None:
        sym = normalize_symbol(symbol)
        for p in BrokerBase.active_open_positions(db, mode, market_type=market_type):
            if normalize_symbol(p.symbol) == sym:
                return p
        return None

    @staticmethod
    def has_open_position(db: Session, mode: str, symbol: str, market_type: str) -> bool:
        return BrokerBase.find_open_position(db, mode, symbol, market_type) is not None

    def add_to_position(
        self,
        db: Session,
        position: Position,
        *,
        qty: float,
        price: float,
        stop_loss: float,
        take_profit: float,
        confidence: float,
        signal_id: Optional[int],
        maker: bool = False,
        atr: float = 0.0,
    ) -> Position:
        raise NotImplementedError


class PaperBroker(BrokerBase):
    mode = "demo"

    def __init__(self, market: Optional[MarketData] = None) -> None:
        super().__init__(market or get_market_data())
        self.starting_balance = get_settings().paper_balance

    def _cash(self, db: Session) -> float:
        """Derive free virtual cash from recorded demo activity.

        Spot legs move cash directly via buy/sell trades (fees included), which
        also handles partial exits naturally. Futures use position-level net
        realized P&L (which already nets entry + exit fees per closed leg,
        including partials); open positions hold their margin aside plus the
        entry fee reserved on the still-open quantity.
        """
        cash = self.starting_balance

        # Spot trades: classic buy/sell cash flow (partial exits handled here).
        spot_trades = db.scalars(
            select(Trade).where(Trade.mode == "demo", Trade.market_type == "spot")
        ).all()
        for t in spot_trades:
            if t.side == "buy":
                cash -= t.qty * t.price + t.fee
            else:
                cash += t.qty * t.price - t.fee

        # Futures: net realized P&L accumulates all closed legs (incl. partials).
        fut_positions = db.scalars(
            select(Position).where(Position.mode == "demo", Position.market_type == "futures")
        ).all()
        for pos in fut_positions:
            cash += pos.realized_pnl  # net of fees for every closed leg
            if pos.status == "open":
                cash -= pos.margin  # collateral locked on remaining qty
                cash -= pos.entry_price * pos.qty * TAKER_FEE  # entry fee on open qty
        return cash

    def get_account(self, db: Session, prices: Dict[str, float]) -> Account:
        cash = self._cash(db)
        positions_value = 0.0
        for pos in self.open_positions(db, self.mode):
            last = prices.get(pos.symbol, pos.entry_price)
            if pos.market_type == "futures":
                sign = 1.0 if pos.side == "long" else -1.0
                unrealized = sign * (last - pos.entry_price) * pos.qty
                positions_value += pos.margin + unrealized
            else:
                positions_value += pos.qty * last
        return Account(self.mode, cash, cash + positions_value, positions_value)

    def open_position(
        self,
        db: Session,
        *,
        symbol: str,
        side: str,
        qty: float,
        price: float,
        stop_loss: float,
        take_profit: float,
        confidence: float,
        signal_id: Optional[int],
        market_type: str = "spot",
        leverage: float = 1.0,
        margin: float = 0.0,
        strategy: str = "blended",
        atr: float = 0.0,
        maker: bool = False,
        use_exchange_stops: bool = False,
    ) -> Position:
        fee_rate = MAKER_FEE if maker else TAKER_FEE
        slip = 0.0 if maker else PAPER_SLIPPAGE
        # Adverse slippage: longs fill a touch higher, shorts a touch lower.
        if side == "long":
            fill_price = price * (1 + slip)
            entry_trade_side = "buy"
        else:
            fill_price = price * (1 - slip)
            entry_trade_side = "sell"

        notional = fill_price * qty
        fee = notional * fee_rate

        if market_type == "futures":
            lev = max(1.0, leverage)
            pos_margin = margin if margin > 0 else notional / lev
            liq = _liquidation_price(side, fill_price, lev)
        else:
            lev = 1.0
            pos_margin = 0.0
            liq = 0.0

        position = Position(
            symbol=symbol,
            side=side,
            qty=qty,
            entry_price=fill_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            status="open",
            confidence=confidence,
            mode=self.mode,
            market_type=market_type,
            leverage=lev,
            margin=pos_margin,
            liquidation_price=liq,
            strategy=strategy,
            initial_stop=stop_loss,
            extreme_price=fill_price,
            atr_at_entry=atr,
            partial_done=False,
            signal_id=signal_id,
        )
        db.add(position)
        db.flush()

        db.add(
            Trade(
                symbol=symbol,
                side=entry_trade_side,
                qty=qty,
                price=fill_price,
                fee=fee,
                mode=self.mode,
                market_type=market_type,
                kind="entry",
                reason="signal",
                confidence=confidence,
                position_id=position.id,
            )
        )
        return position

    def add_to_position(
        self,
        db: Session,
        position: Position,
        *,
        qty: float,
        price: float,
        stop_loss: float,
        take_profit: float,
        confidence: float,
        signal_id: Optional[int],
        maker: bool = False,
        atr: float = 0.0,
    ) -> Position:
        fee_rate = MAKER_FEE if maker else TAKER_FEE
        slip = 0.0 if maker else PAPER_SLIPPAGE
        if position.side == "long":
            fill_price = price * (1 + slip)
            entry_trade_side = "buy"
        else:
            fill_price = price * (1 - slip)
            entry_trade_side = "sell"

        fee = fill_price * qty * fee_rate
        old_qty = position.qty
        new_qty = old_qty + qty
        position.entry_price = (position.entry_price * old_qty + fill_price * qty) / new_qty
        position.qty = new_qty
        position.stop_loss = stop_loss
        position.take_profit = take_profit
        position.confidence = max(position.confidence, confidence)
        if atr:
            position.atr_at_entry = atr
        if position.market_type == "futures" and position.leverage:
            position.margin += (fill_price * qty) / position.leverage
            position.liquidation_price = _liquidation_price(
                position.side, position.entry_price, position.leverage
            )
        if position.side == "long":
            position.extreme_price = max(position.extreme_price or fill_price, fill_price)
        else:
            position.extreme_price = min(position.extreme_price or fill_price, fill_price)
        if signal_id:
            position.signal_id = signal_id

        db.add(
            Trade(
                symbol=position.symbol,
                side=entry_trade_side,
                qty=qty,
                price=fill_price,
                fee=fee,
                mode=self.mode,
                market_type=position.market_type,
                kind="entry",
                reason="add",
                confidence=confidence,
                position_id=position.id,
            )
        )
        return position

    def _exit_fill(self, position: Position, price: float, maker: bool) -> tuple[float, str]:
        slip = 0.0 if maker else PAPER_SLIPPAGE
        if position.side == "long":
            return price * (1 - slip), "sell"
        return price * (1 + slip), "buy"

    def close_position(
        self, db: Session, position: Position, price: float, reason: str, maker: bool = False
    ) -> Trade:
        fee_rate = MAKER_FEE if maker else TAKER_FEE
        fill_price, exit_trade_side = self._exit_fill(position, price, maker)

        sign = 1.0 if position.side == "long" else -1.0
        exit_fee = fill_price * position.qty * fee_rate
        gross = sign * (fill_price - position.entry_price) * position.qty

        if position.market_type == "futures":
            entry_fee = position.entry_price * position.qty * TAKER_FEE
            realized = gross - exit_fee - entry_fee
        else:
            realized = gross - exit_fee

        funding = float(getattr(position, "funding_accrued", 0.0) or 0.0)
        if funding:
            realized -= funding

        position.status = "closed"
        position.closed_at = dt.datetime.now(dt.timezone.utc)
        position.exit_price = fill_price
        position.realized_pnl += realized

        trade = Trade(
            symbol=position.symbol,
            side=exit_trade_side,
            qty=position.qty,
            price=fill_price,
            fee=exit_fee,
            mode=self.mode,
            market_type=position.market_type,
            kind="exit",
            reason=reason,
            realized_pnl=realized,
            confidence=position.confidence,
            position_id=position.id,
        )
        db.add(trade)
        return trade

    def close_partial(
        self, db: Session, position: Position, price: float, qty: float, reason: str,
        maker: bool = False,
    ) -> Trade:
        # Guard: if closing (almost) everything, do a full close instead.
        if qty >= position.qty * 0.999:
            return self.close_position(db, position, price, reason, maker=maker)

        fee_rate = MAKER_FEE if maker else TAKER_FEE
        fill_price, exit_trade_side = self._exit_fill(position, price, maker)
        sign = 1.0 if position.side == "long" else -1.0
        exit_fee = fill_price * qty * fee_rate
        gross = sign * (fill_price - position.entry_price) * qty
        if position.market_type == "futures":
            entry_fee = position.entry_price * qty * TAKER_FEE
            realized = gross - exit_fee - entry_fee
        else:
            realized = gross - exit_fee

        # Reduce the open position; keep it open with the remaining qty.
        position.qty -= qty
        position.realized_pnl += realized
        position.partial_done = True
        if position.market_type == "futures" and position.leverage:
            position.margin = (position.entry_price * position.qty) / position.leverage

        trade = Trade(
            symbol=position.symbol,
            side=exit_trade_side,
            qty=qty,
            price=fill_price,
            fee=exit_fee,
            mode=self.mode,
            market_type=position.market_type,
            kind="exit",
            reason=reason,
            realized_pnl=realized,
            confidence=position.confidence,
            position_id=position.id,
        )
        db.add(trade)
        return trade


class LiveKuCoinBroker(BrokerBase):
    mode = "live"

    def __init__(self, market: Optional[MarketData] = None) -> None:
        super().__init__(market or get_private_market_data())

    def _futures_cash(self) -> float:
        try:
            fb = self.market.get_futures_exchange().fetch_balance()
            free = fb.get("free", {}).get("USDT")
            if free is not None:
                return float(free)
            return float(fb.get("USDT", {}).get("free", 0) or 0)
        except Exception:  # noqa: BLE001
            return 0.0

    def get_account(self, db: Session, prices: Dict[str, float]) -> Account:
        open_pos = self.open_positions(db, self.mode)
        fut_pos = [p for p in open_pos if p.market_type == "futures"]
        spot_pos = [p for p in open_pos if p.market_type == "spot"]

        cash = 0.0
        bal = self.market.fetch_balance() or {}
        try:
            spot_cash = float(bal.get("free", {}).get("USDT", 0.0) or 0.0)
        except Exception:  # noqa: BLE001
            spot_cash = 0.0

        if fut_pos:
            cash = self._futures_cash() or spot_cash
        else:
            cash = spot_cash

        positions_value = 0.0
        for pos in open_pos:
            last = prices.get(pos.symbol, pos.entry_price)
            if pos.market_type == "futures":
                sign = 1.0 if pos.side == "long" else -1.0
                unrealized = sign * (last - pos.entry_price) * pos.qty
                positions_value += pos.margin + unrealized
            else:
                positions_value += pos.qty * last
        return Account(self.mode, cash, cash + positions_value, positions_value)

    def _place_spot_order(
        self, symbol: str, side: str, qty: float, price: float, maker: bool
    ) -> dict:
        order = None
        if maker and side == "buy":
            try:
                order = self.market.exchange.create_order(
                    symbol, "limit", side, qty, price, {"postOnly": True}
                )
            except Exception:  # noqa: BLE001
                order = None
        if order is None:
            if side == "buy":
                order = self.market.exchange.create_market_buy_order(symbol, qty)
            else:
                order = self.market.exchange.create_market_sell_order(symbol, qty)
        return order

    def _place_futures_order(
        self, symbol: str, side: str, qty: float, leverage: float, reduce_only: bool = False
    ) -> dict:
        ex = self.market.get_futures_exchange()
        perp = MarketData.perp_symbol(symbol)
        ex.load_markets()
        lev = int(max(1, min(125, leverage)))
        try:
            ex.set_leverage(lev, perp)
        except Exception:  # noqa: BLE001
            pass
        params = {"reduceOnly": True} if reduce_only else {}
        return ex.create_order(perp, "market", side, qty, None, params)

    def open_position(
        self,
        db: Session,
        *,
        symbol: str,
        side: str,
        qty: float,
        price: float,
        stop_loss: float,
        take_profit: float,
        confidence: float,
        signal_id: Optional[int],
        market_type: str = "spot",
        leverage: float = 1.0,
        margin: float = 0.0,
        strategy: str = "blended",
        atr: float = 0.0,
        maker: bool = False,
        use_exchange_stops: bool = False,
    ) -> Position:
        if market_type == "futures":
            order_side = "buy" if side == "long" else "sell"
            order = self._place_futures_order(symbol, order_side, qty, leverage, reduce_only=False)
            fill_price = float(order.get("average") or order.get("price") or price)
            filled = float(order.get("filled") or qty)
            fee = self._extract_fee(order, fill_price, filled)
            lev = max(1.0, leverage)
            notional = fill_price * filled
            pos_margin = margin if margin > 0 else notional / lev
            liq = _liquidation_price(side, fill_price, lev)
            entry_trade_side = order_side
        else:
            if side != "long":
                raise NotImplementedError("Live spot supports long-only entries.")
            order = self._place_spot_order(symbol, "buy", qty, price, maker)
            fill_price = float(order.get("average") or order.get("price") or price)
            filled = float(order.get("filled") or qty)
            fee = self._extract_fee(order, fill_price, filled)
            lev = 1.0
            pos_margin = 0.0
            liq = 0.0
            entry_trade_side = "buy"

        position = Position(
            symbol=symbol,
            side=side,
            qty=filled,
            entry_price=fill_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            status="open",
            confidence=confidence,
            mode=self.mode,
            market_type=market_type,
            leverage=lev,
            margin=pos_margin,
            liquidation_price=liq,
            strategy=strategy,
            initial_stop=stop_loss,
            extreme_price=fill_price,
            atr_at_entry=atr,
            signal_id=signal_id,
        )
        db.add(position)
        db.flush()
        db.add(
            Trade(
                symbol=symbol,
                side=entry_trade_side,
                qty=filled,
                price=fill_price,
                fee=fee,
                mode=self.mode,
                market_type=market_type,
                kind="entry",
                reason="signal",
                confidence=confidence,
                position_id=position.id,
            )
        )
        if (
            use_exchange_stops
            and market_type == "futures"
            and stop_loss > 0
        ):
            from backend.trading.exchange_orders import sync_bracket_orders
            sl_id, tp_id = sync_bracket_orders(
                self.market,
                symbol=symbol,
                side=side,
                qty=filled,
                stop_loss=stop_loss,
                take_profit=take_profit,
                leverage=lev,
            )
            position.exchange_stop_order_id = sl_id or ""
            position.exchange_tp_order_id = tp_id or ""
        return position

    def add_to_position(
        self,
        db: Session,
        position: Position,
        *,
        qty: float,
        price: float,
        stop_loss: float,
        take_profit: float,
        confidence: float,
        signal_id: Optional[int],
        maker: bool = False,
        atr: float = 0.0,
    ) -> Position:
        if position.market_type == "futures":
            order_side = "buy" if position.side == "long" else "sell"
            order = self._place_futures_order(
                position.symbol, order_side, qty, position.leverage, reduce_only=False
            )
            fill_price = float(order.get("average") or order.get("price") or price)
            filled = float(order.get("filled") or qty)
            fee = self._extract_fee(order, fill_price, filled)
            entry_trade_side = order_side
        else:
            order = self._place_spot_order(position.symbol, "buy", qty, price, maker)
            fill_price = float(order.get("average") or order.get("price") or price)
            filled = float(order.get("filled") or qty)
            fee = self._extract_fee(order, fill_price, filled)
            entry_trade_side = "buy"

        old_qty = position.qty
        new_qty = old_qty + filled
        position.entry_price = (position.entry_price * old_qty + fill_price * filled) / new_qty
        position.qty = new_qty
        position.stop_loss = stop_loss
        position.take_profit = take_profit
        position.confidence = max(position.confidence, confidence)
        if atr:
            position.atr_at_entry = atr
        if position.market_type == "futures" and position.leverage:
            position.margin += (fill_price * filled) / position.leverage
            position.liquidation_price = _liquidation_price(
                position.side, position.entry_price, position.leverage
            )
        if position.side == "long":
            position.extreme_price = max(position.extreme_price or fill_price, fill_price)
        else:
            position.extreme_price = min(position.extreme_price or fill_price, fill_price)
        if signal_id:
            position.signal_id = signal_id

        db.add(
            Trade(
                symbol=position.symbol,
                side=entry_trade_side,
                qty=filled,
                price=fill_price,
                fee=fee,
                mode=self.mode,
                market_type=position.market_type,
                kind="entry",
                reason="add",
                confidence=confidence,
                position_id=position.id,
            )
        )
        return position

    def close_position(
        self, db: Session, position: Position, price: float, reason: str, maker: bool = False
    ) -> Trade:
        if position.market_type == "futures" and (
            position.exchange_stop_order_id or position.exchange_tp_order_id
        ):
            from backend.trading.exchange_orders import cancel_bracket_orders
            cancel_bracket_orders(
                self.market,
                position.symbol,
                position.exchange_stop_order_id or "",
                position.exchange_tp_order_id or "",
            )
            position.exchange_stop_order_id = ""
            position.exchange_tp_order_id = ""

        if position.market_type == "futures":
            close_side = "sell" if position.side == "long" else "buy"
            order = self._place_futures_order(
                position.symbol, close_side, position.qty, position.leverage, reduce_only=True
            )
            fill_price = float(order.get("average") or order.get("price") or price)
            fee = self._extract_fee(order, fill_price, position.qty)
            sign = 1.0 if position.side == "long" else -1.0
            gross = sign * (fill_price - position.entry_price) * position.qty
            entry_fee = position.entry_price * position.qty * TAKER_FEE
            realized = gross - fee - entry_fee
            exit_trade_side = close_side
        else:
            order = self._place_spot_order(position.symbol, "sell", position.qty, price, maker)
            fill_price = float(order.get("average") or order.get("price") or price)
            fee = self._extract_fee(order, fill_price, position.qty)
            realized = (fill_price - position.entry_price) * position.qty - fee
            exit_trade_side = "sell"

        funding = float(getattr(position, "funding_accrued", 0.0) or 0.0)
        if funding:
            realized -= funding

        position.status = "closed"
        position.closed_at = dt.datetime.now(dt.timezone.utc)
        position.exit_price = fill_price
        position.realized_pnl += realized

        trade = Trade(
            symbol=position.symbol,
            side=exit_trade_side,
            qty=position.qty,
            price=fill_price,
            fee=fee,
            mode=self.mode,
            market_type=position.market_type,
            kind="exit",
            reason=reason,
            realized_pnl=realized,
            confidence=position.confidence,
            position_id=position.id,
        )
        db.add(trade)
        return trade

    def close_partial(
        self, db: Session, position: Position, price: float, qty: float, reason: str,
        maker: bool = False,
    ) -> Trade:
        if qty >= position.qty * 0.999:
            return self.close_position(db, position, price, reason, maker=maker)

        if position.market_type == "futures":
            close_side = "sell" if position.side == "long" else "buy"
            order = self._place_futures_order(
                position.symbol, close_side, qty, position.leverage, reduce_only=True
            )
            fill_price = float(order.get("average") or order.get("price") or price)
            fee = self._extract_fee(order, fill_price, qty)
            sign = 1.0 if position.side == "long" else -1.0
            gross = sign * (fill_price - position.entry_price) * qty
            entry_fee = position.entry_price * qty * TAKER_FEE
            realized = gross - fee - entry_fee
            exit_trade_side = close_side
        else:
            order = self._place_spot_order(position.symbol, "sell", qty, price, maker)
            fill_price = float(order.get("average") or order.get("price") or price)
            fee = self._extract_fee(order, fill_price, qty)
            realized = (fill_price - position.entry_price) * qty - fee
            exit_trade_side = "sell"

        position.qty -= qty
        position.realized_pnl += realized
        position.partial_done = True
        if position.market_type == "futures" and position.leverage:
            position.margin = (position.entry_price * position.qty) / position.leverage

        trade = Trade(
            symbol=position.symbol,
            side=exit_trade_side,
            qty=qty,
            price=fill_price,
            fee=fee,
            mode=self.mode,
            market_type=position.market_type,
            kind="exit",
            reason=reason,
            realized_pnl=realized,
            confidence=position.confidence,
            position_id=position.id,
        )
        db.add(trade)
        return trade

    @staticmethod
    def _extract_fee(order: dict, price: float, qty: float) -> float:
        try:
            fee = order.get("fee") or {}
            if fee and fee.get("cost") is not None:
                return float(fee["cost"])
        except Exception:  # noqa: BLE001
            pass
        return price * qty * TAKER_FEE


def make_broker(mode: str) -> BrokerBase:
    if mode == "live":
        return LiveKuCoinBroker()
    return PaperBroker()
