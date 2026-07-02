"""New Coin Offering (NCO) launch trading.

Schedules upcoming listings, watches for the pair to go live on KuCoin, evaluates
whether the opening momentum looks like a good entry, and exits on a peak trail /
stop / time limit.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select

from backend.data.market_data import MarketDataError
from backend.storage.models import NcoListing, Position
from backend.trading.brokers import BrokerBase, normalize_symbol


def normalize_nco_symbol(base_or_symbol: str, quote: str = "USDT") -> str:
    raw = base_or_symbol.strip().upper()
    if "/" in raw:
        return normalize_symbol(raw)
    return normalize_symbol(f"{raw}/{quote.upper()}")


def evaluate_launch_entry(df, *, launch_price: float = 0.0) -> Tuple[bool, float, str]:
    """Score a new listing for entry based on early 1m candles."""
    if df is None or len(df) < 2:
        return False, 0.0, "Not enough candles yet"

    close = df["close"].astype(float)
    vol = df["volume"].astype(float) if "volume" in df.columns else None
    price = float(close.iloc[-1])
    if price <= 0:
        return False, 0.0, "Invalid price"

    open_px = float(close.iloc[0]) if launch_price <= 0 else launch_price
    change_pct = ((price - open_px) / open_px * 100.0) if open_px > 0 else 0.0

    # Avoid chasing vertical blow-offs or immediate dumps.
    if change_pct > 35.0:
        return False, 25.0, f"Already up {change_pct:.0f}% from open — too extended"
    if change_pct < -8.0:
        return False, 20.0, f"Down {abs(change_pct):.0f}% from open — weak launch"

    score = 50.0
    reasons: List[str] = []

    if change_pct >= 2.0:
        score += min(20.0, change_pct * 2.0)
        reasons.append(f"+{change_pct:.1f}% from open")
    elif change_pct >= 0:
        score += 8.0
        reasons.append("holding above open")
    else:
        score -= 10.0
        reasons.append("below open")

    if len(close) >= 5:
        recent = close.tail(5)
        if float(recent.iloc[-1]) >= float(recent.iloc[0]):
            score += 10.0
            reasons.append("short-term momentum up")
        else:
            score -= 8.0
            reasons.append("recent pullback")

    if vol is not None and len(vol) >= 3:
        avg_vol = float(vol.tail(10).mean()) if len(vol) >= 10 else float(vol.mean())
        last_vol = float(vol.iloc[-1])
        if avg_vol > 0 and last_vol >= avg_vol * 0.8:
            score += 10.0
            reasons.append("volume active")
        else:
            score -= 5.0
            reasons.append("thin volume")

    score = max(0.0, min(100.0, score))
    reason = "; ".join(reasons) if reasons else "neutral launch"
    return score >= 55.0, score, reason


def _aware(dt_val: dt.datetime | None) -> dt.datetime | None:
    if dt_val is None:
        return None
    if dt_val.tzinfo is None:
        return dt_val.replace(tzinfo=dt.timezone.utc)
    return dt_val


class NcoRunner:
    """Processes scheduled NCO listings each engine cycle."""

    def __init__(self, engine) -> None:
        self.engine = engine

    def process(
        self,
        *,
        db,
        broker,
        market,
        prices: Dict[str, float],
        params: Dict[str, Any],
        mode: str,
        market_type: str,
        leverage: float,
    ) -> None:
        if not params.get("nco_enabled", True):
            return

        now = dt.datetime.now(dt.timezone.utc)
        listings = db.scalars(
            select(NcoListing).where(
                NcoListing.status.in_(("scheduled", "watching", "entered"))
            ).order_by(NcoListing.launch_at)
        ).all()

        for listing in listings:
            try:
                self._process_one(
                    db=db,
                    listing=listing,
                    broker=broker,
                    market=market,
                    prices=prices,
                    params=params,
                    mode=mode,
                    market_type=market_type,
                    leverage=leverage,
                    now=now,
                )
            except Exception as exc:  # noqa: BLE001
                listing.status = "failed"
                listing.exit_reason = str(exc)
                listing.updated_at = now
                self.engine._log("error", f"NCO {listing.symbol}: {exc}")

    def _process_one(
        self,
        *,
        db,
        listing: NcoListing,
        broker,
        market,
        prices: Dict[str, float],
        params: Dict[str, Any],
        mode: str,
        market_type: str,
        leverage: float,
        now: dt.datetime,
    ) -> None:
        symbol = normalize_nco_symbol(listing.symbol)
        listing.symbol = symbol
        launch_at = _aware(listing.launch_at)
        if launch_at is None:
            listing.status = "failed"
            listing.exit_reason = "Invalid launch time"
            return

        watch_min = int(params.get("nco_watch_minutes", 30) or 30)
        watch_end = launch_at + dt.timedelta(minutes=watch_min)

        if listing.status == "scheduled" and now >= launch_at - dt.timedelta(minutes=2):
            listing.status = "watching"
            listing.updated_at = now
            self.engine._log("info", f"NCO watching {symbol} — launch window open")

        if listing.status in ("scheduled", "watching"):
            if now > watch_end:
                listing.status = "skipped"
                listing.exit_reason = f"No entry within {watch_min}m launch window"
                listing.updated_at = now
                self.engine._log("info", f"NCO skipped {symbol} — window expired")
                return

            if not self._symbol_tradable(market, symbol):
                return

            price = prices.get(symbol)
            if price is None:
                try:
                    price = market.fetch_ticker_price(symbol, ttl=2.0)
                except MarketDataError:
                    return

            try:
                df = market.fetch_ohlcv(symbol, "1m", limit=30, ttl=5.0)
            except MarketDataError:
                return

            min_conf = float(params.get("nco_entry_confidence", 55.0))
            should_enter, confidence, reason = evaluate_launch_entry(df, launch_price=price)
            if not should_enter or confidence < min_conf:
                return

            if mode == "live" and params.get("live_read_only"):
                listing.exit_reason = "Live read-only — entry blocked"
                listing.updated_at = now
                return

            equity = broker.get_account(db, prices).equity
            alloc_pct = float(params.get("nco_allocation_pct", 5.0))
            notional = equity * (alloc_pct / 100.0)
            if market_type == "futures":
                notional *= max(1.0, leverage)
            qty = notional / price if price > 0 else 0.0
            if qty <= 0:
                return

            stop_pct = float(params.get("nco_stop_loss_pct", 12.0))
            stop_loss = price * (1.0 - stop_pct / 100.0)
            take_profit = price * (1.0 + stop_pct * 2.0 / 100.0)

            position = broker.open_position(
                db,
                symbol=symbol,
                side="long",
                qty=qty,
                price=price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=confidence,
                signal_id=None,
                market_type=market_type,
                leverage=leverage,
                margin=notional / max(1.0, leverage) if market_type == "futures" else notional,
                strategy="nco_launch",
                atr=0.0,
                maker=False,
            )
            listing.status = "entered"
            listing.mode = mode
            listing.position_id = position.id
            listing.entry_price = price
            listing.peak_price = price
            listing.entry_confidence = confidence
            listing.entry_reason = reason
            listing.updated_at = now
            self.engine._log(
                "trade",
                f"NCO OPEN long {symbol} qty={qty:.6f} @ {price:.6f} conf={confidence:.0f}% — {reason}",
            )
            return

        if listing.status == "entered" and listing.position_id:
            self._manage_exit(
                db=db,
                listing=listing,
                broker=broker,
                prices=prices,
                params=params,
                now=now,
            )

    def _symbol_tradable(self, market, symbol: str) -> bool:
        try:
            market._ensure_markets()
            return symbol in market.exchange.markets and bool(
                market.exchange.markets[symbol].get("active", True)
            )
        except Exception:  # noqa: BLE001
            try:
                market.fetch_ticker_price(symbol, ttl=1.0)
                return True
            except MarketDataError:
                return False

    def _manage_exit(
        self,
        *,
        db,
        listing: NcoListing,
        broker,
        prices: Dict[str, float],
        params: Dict[str, Any],
        now: dt.datetime,
    ) -> None:
        pos = db.get(Position, listing.position_id)
        if pos is None or pos.status != "open":
            if listing.status == "entered":
                listing.status = "exited"
                listing.updated_at = now
            return

        symbol = pos.symbol
        price = prices.get(symbol)
        if price is None:
            try:
                price = broker.market.fetch_ticker_price(symbol, ttl=2.0)
            except MarketDataError:
                return

        if price > listing.peak_price:
            listing.peak_price = price

        trail_pct = float(params.get("nco_peak_trail_pct", 8.0))
        stop_pct = float(params.get("nco_stop_loss_pct", 12.0))
        max_hold_h = float(params.get("nco_max_hold_hours", 24.0))

        peak = max(listing.peak_price, listing.entry_price, price)
        trail_stop = peak * (1.0 - trail_pct / 100.0)
        hard_stop = listing.entry_price * (1.0 - stop_pct / 100.0) if listing.entry_price > 0 else 0.0

        exit_reason: Optional[str] = None
        if price <= hard_stop:
            exit_reason = f"Stop loss hit ({stop_pct:.0f}%)"
        elif peak > listing.entry_price * 1.02 and price <= trail_stop:
            drop = (1.0 - price / peak) * 100.0 if peak > 0 else 0.0
            exit_reason = f"Peak trail — {drop:.1f}% off high"
        elif max_hold_h > 0 and pos.opened_at:
            opened_at = _aware(pos.opened_at) or now
            if (now - opened_at).total_seconds() >= max_hold_h * 3600.0:
                exit_reason = f"Max hold {max_hold_h:.0f}h reached"

        if not exit_reason:
            return

        broker.close_position(db, pos, price=price, reason=exit_reason)
        listing.status = "exited"
        listing.exit_price = price
        listing.exit_reason = exit_reason
        listing.updated_at = now
        self.engine._log("trade", f"NCO CLOSE {symbol} @ {price:.6f} — {exit_reason}")


def import_scan_results(db, items: List[Dict[str, Any]]) -> int:
    """Insert KuCoin scan results that are not already scheduled."""
    added = 0
    now = dt.datetime.now(dt.timezone.utc)
    existing = {
        normalize_nco_symbol(r.symbol)
        for r in db.scalars(select(NcoListing).where(NcoListing.status.in_((
            "scheduled", "watching", "entered",
        )))).all()
    }
    for item in items:
        symbol = normalize_nco_symbol(item.get("symbol") or item.get("base_currency", ""))
        if symbol in existing:
            continue
        launch_raw = item.get("launch_at")
        if not launch_raw:
            continue
        try:
            launch_at = dt.datetime.fromisoformat(str(launch_raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if launch_at.tzinfo is None:
            launch_at = launch_at.replace(tzinfo=dt.timezone.utc)
        if launch_at < now - dt.timedelta(hours=1):
            continue
        listing = NcoListing(
            symbol=symbol,
            base_currency=item.get("base_currency") or symbol.split("/")[0],
            launch_at=launch_at,
            status="scheduled",
            source=item.get("source") or "kucoin",
            notes=item.get("notes") or "",
        )
        db.add(listing)
        existing.add(symbol)
        added += 1
    return added
