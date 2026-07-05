"""REST + WebSocket routes."""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
from typing import List, Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, desc, func, select

from backend.api.schemas import (
    BacktestRequest,
    CredentialsSave,
    EngineControl,
    MetaTrainRequest,
    ModeUpdate,
    NcoCreate,
    NcoUpdate,
    PresetLoad,
    PresetSave,
    SettingsUpdate,
    TrendTrainRequest,
    DailyPickInvest,
    DailyPickSimulate,
    EvaluatorRunRequest,
    EvaluatorStartRequest,
    OpenAICredentialsSave,
    PsxLlmValidateRequest,
)
from backend.config import get_settings
from backend.data.kucoin_listings import fetch_upcoming_kucoin_listings
from backend.data.market_data import get_market_data
from backend.analytics import compute_analytics, compute_dashboard_pnl
from backend.credentials.kucoin import (
    clear_credentials,
    save_credentials,
    status_dict,
    test_connection,
)
from backend.storage.db import get_settings_profile, session_scope
from backend.storage.models import BalanceSnapshot, NcoListing, Position, Signal, Trade
from backend.trading.brokers import BrokerBase, make_broker, normalize_symbol
from backend.trading.nco import import_scan_results, normalize_nco_symbol
from backend.trading.calibration import (
    apply_live_calibration,
    apply_long_term_hold_calibration,
    apply_scalping_calibration,
)
from backend.trading.engine import get_engine
from backend.trading import presets as preset_mod
from backend.validation import validate_settings

router = APIRouter(prefix="/api")


# ---------------------------------------------------------------------------
# Snapshot helpers (shared by REST + WebSocket)
# ---------------------------------------------------------------------------
def _current_prices(extra_symbols: Optional[list] = None) -> dict:
    """Live prices for the configured universe plus any extra held symbols.

    Daily Pick / PSX picks are frequently outside ``TRADEBOT_SYMBOLS``, so open
    positions in those tickers need their price fetched explicitly or the
    dashboard shows no last price and a frozen (zero) unrealized P&L.
    """
    md = get_market_data()
    symbols = list(get_settings().symbols)
    for s in extra_symbols or []:
        if s and s not in symbols:
            symbols.append(s)
    return md.fetch_prices(symbols)


def _augment_prices(prices: Optional[dict], symbols: list) -> dict:
    """Return a copy of ``prices`` with a live price for every given symbol."""
    prices = dict(prices or {})
    missing = [s for s in symbols if s and s not in prices]
    if missing:
        try:
            prices.update(get_market_data().fetch_prices(missing))
        except Exception:  # noqa: BLE001
            pass
    return prices


def build_overview(prices: Optional[dict] = None) -> dict:
    engine = get_engine()
    with session_scope() as db:
        profile = get_settings_profile(db)
        broker = make_broker(profile.mode)

        # Show every open position for this mode regardless of market type, so
        # Daily Pick / PSX spot holds stay visible even when the engine's active
        # market is futures (and vice versa).
        active = BrokerBase.active_open_positions(db, profile.mode)
        held_symbols = [p.symbol for p in active]

        if prices is None:
            try:
                prices = _current_prices(held_symbols)
            except Exception:  # noqa: BLE001
                prices = {}
        else:
            prices = _augment_prices(prices, held_symbols)

        try:
            account = broker.get_account(db, prices)
            account_d = account.as_dict()
        except Exception as exc:  # noqa: BLE001
            account_d = {"mode": profile.mode, "cash": 0, "equity": 0, "positions_value": 0, "error": str(exc)}

        open_count = len({normalize_symbol(p.symbol) for p in active})
        open_positions = [
            p.as_dict(prices.get(p.symbol), equity=account.equity)
            for p in active
        ]
        total_unrealized = sum(p["unrealized_pnl"] for p in open_positions)
        total_invested = sum(p.get("capital_invested", 0) for p in open_positions)
        invested_pct = (total_invested / account.equity * 100.0) if account.equity > 0 else 0.0

        # Realized stats for current mode.
        closed = db.scalars(
            select(Position).where(Position.status == "closed", Position.mode == profile.mode)
        ).all()
        wins = [p for p in closed if p.realized_pnl > 0]
        total_realized = sum(p.realized_pnl for p in closed)
        win_rate = (len(wins) / len(closed) * 100.0) if closed else 0.0
        pnl_stats = compute_dashboard_pnl(
            db,
            profile.mode,
            account.equity,
            get_settings().paper_balance,
            len(closed),
        )

        return {
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
            "settings": profile.as_dict(),
            "status": engine.status(),
            "validation": validate_settings(profile).as_dict(),
            "account": account_d,
            "prices": prices,
            "open_positions": open_positions,
            "stats": {
                "closed_trades": len(closed),
                "win_rate": round(win_rate, 1),
                "total_realized_pnl": round(total_realized, 2),
                "total_unrealized_pnl": round(total_unrealized, 2),
                "open_count": open_count,
                "max_concurrent_positions": profile.max_concurrent_positions,
                "positions_available": max(
                    0, profile.max_concurrent_positions - open_count
                ),
                "capital_invested": round(total_invested, 2),
                "capital_invested_pct": round(invested_pct, 1),
                **pnl_stats,
            },
            "events": engine.recent_events(40),
            "credentials": status_dict(),
        }


# ---------------------------------------------------------------------------
# Overview / status
# ---------------------------------------------------------------------------
@router.get("/overview")
def overview():
    return build_overview()


@router.get("/status")
def status():
    return get_engine().status()


# ---------------------------------------------------------------------------
# Settings (calibration)
# ---------------------------------------------------------------------------
@router.get("/settings")
def get_settings_route():
    with session_scope() as db:
        data = get_settings_profile(db).as_dict()
        data["available_symbols"] = get_settings().symbols
        return data


@router.put("/settings")
def update_settings(payload: SettingsUpdate):
    data = payload.model_dump(exclude_none=True)
    enabled = data.pop("enabled_symbols", None)
    with session_scope() as db:
        profile = get_settings_profile(db)
        if profile.mode == "live" and data.get("market_type") in ("futures", "spot"):
            apply_live_calibration(profile, market_type=data["market_type"])
        for key, value in data.items():
            setattr(profile, key, value)
        if enabled is not None:
            profile.set_enabled_symbols(enabled)
        db.flush()
        data = profile.as_dict()
        data["available_symbols"] = get_settings().symbols
        return data


@router.post("/settings/scalping-preset")
def apply_scalping_preset():
    """One-click scalping calibration (futures, 5m loop, tight ATR exits)."""
    with session_scope() as db:
        profile = get_settings_profile(db)
        apply_scalping_calibration(profile)
        db.flush()
        data = profile.as_dict()
        data["available_symbols"] = get_settings().symbols
        return data


@router.post("/settings/hold-preset")
def apply_hold_preset():
    """One-click long-term hold calibration (spot, daily research, minimal turnover)."""
    with session_scope() as db:
        profile = get_settings_profile(db)
        apply_long_term_hold_calibration(profile)
        db.flush()
        data = profile.as_dict()
        data["available_symbols"] = get_settings().symbols
        return data


@router.get("/research/rank")
def research_rank():
    """Rank all configured symbols by long-term research score."""
    from backend.analysis.coin_research import rank_coins
    from backend.data.market_data import get_market_data

    settings = get_settings()
    with session_scope() as db:
        profile = get_settings_profile(db)
        params = profile.as_dict()
    tf = params.get("hold_timeframe", "1d")
    symbols = list(settings.symbols)
    enabled = params.get("enabled_symbols") or []
    if params.get("symbols_filter_active") and enabled:
        symbols = [s for s in symbols if s in enabled]
    ranked = rank_coins(get_market_data(), symbols, timeframe=tf)
    return {
        "timeframe": tf,
        "symbols": [r.as_dict() for r in ranked],
        "top_pick": ranked[0].as_dict() if ranked else None,
    }


_daily_pick_cache: dict = {"at": 0.0, "key": "", "data": None}
_DAILY_PICK_TTL = 3600.0


@router.get("/research/daily-pick")
def research_daily_pick(limit: int = 120, refresh: bool = False):
    """Scan KuCoin USDT universe, rank for long-term hold, return probabilistic daily pick."""
    import time

    from backend.analysis.hold_outlook import build_daily_pick, scan_universe_symbols

    limit = max(20, min(int(limit), 120))
    with session_scope() as db:
        profile = get_settings_profile(db)
        params = profile.as_dict()
        broker = make_broker(profile.mode)
        try:
            prices = get_market_data().fetch_prices(get_settings().symbols)
            equity = broker.get_account(db, prices).equity
        except Exception:  # noqa: BLE001
            equity = float(get_settings().paper_balance)

    tf = params.get("hold_timeframe", "1d")
    max_pos = float(params.get("max_position_pct") or 85.0)
    cache_key = f"v3:{limit}:{tf}:{round(equity, 2)}:{max_pos}"
    now = time.time()
    if (
        not refresh
        and _daily_pick_cache.get("data")
        and _daily_pick_cache.get("key") == cache_key
        and now - float(_daily_pick_cache.get("at") or 0) < _DAILY_PICK_TTL
    ):
        return _daily_pick_cache["data"]

    market = get_market_data()
    symbols = scan_universe_symbols(market, limit=limit)
    result = build_daily_pick(
        market,
        symbols,
        equity=equity,
        timeframe=tf,
        max_position_pct=max_pos,
    )
    _daily_pick_cache.update({"at": now, "key": cache_key, "data": result})
    return result


@router.post("/research/daily-pick/simulate")
def research_daily_pick_simulate(payload: DailyPickSimulate):
    """Re-run probabilistic outlook for a custom horizon without rescanning the universe."""
    from backend.analysis.hold_outlook import simulate_horizon

    symbol = normalize_symbol(payload.symbol)
    market = get_market_data()
    try:
        df = market.fetch_ohlcv(symbol, "1d", limit=400)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rets = df["close"].pct_change().replace([float("inf"), float("-inf")], float("nan")).dropna().to_numpy()
    sim = simulate_horizon(
        rets,
        payload.investment_usd,
        payload.horizon_days,
        score=payload.score,
        leverage=payload.leverage,
    )
    return {"ok": True, "symbol": symbol, "simulation": sim}


@router.get("/research/daily-pick/outlook")
def research_daily_pick_outlook(symbol: str):
    """Full probabilistic outlook for one symbol without rescanning the universe."""
    from backend.analysis.hold_outlook import build_symbol_pick_outlook

    symbol = normalize_symbol(symbol)
    with session_scope() as db:
        profile = get_settings_profile(db)
        params = profile.as_dict()
        broker = make_broker(profile.mode)
        try:
            prices = get_market_data().fetch_prices(get_settings().symbols)
            equity = broker.get_account(db, prices).equity
        except Exception:  # noqa: BLE001
            equity = float(get_settings().paper_balance)

    tf = params.get("hold_timeframe", "1d")
    max_pos = float(params.get("max_position_pct") or 85.0)
    result = build_symbol_pick_outlook(
        get_market_data(),
        symbol,
        equity=equity,
        timeframe=tf,
        max_position_pct=max_pos,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Outlook failed"))
    return result


@router.post("/research/daily-pick/invest")
def research_daily_pick_invest(payload: DailyPickInvest):
    """Open a long spot/futures position from the Daily Pick suggestion."""
    from backend.trading.calibration import LONG_TERM_HOLD_PRESET

    symbol = normalize_symbol(payload.symbol)
    market_type = payload.market_type or "spot"
    leverage = max(1.0, float(payload.leverage or 1.0))
    if market_type == "spot":
        leverage = 1.0

    with session_scope() as db:
        profile = get_settings_profile(db)
        params = profile.as_dict()
        mode = payload.mode or profile.mode

        if mode == "live" and not get_settings().has_live_credentials:
            raise HTTPException(status_code=400, detail="Live credentials required")
        if mode == "live" and params.get("live_read_only"):
            raise HTTPException(status_code=403, detail="Live read-only — entries blocked")

        broker = make_broker(mode)
        market = get_market_data()
        try:
            prices = market.fetch_prices(get_settings().symbols)
            price = prices.get(symbol) or market.fetch_ticker_price(symbol)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"Price unavailable: {exc}") from exc

        equity = broker.get_account(db, {symbol: price}).equity
        max_pos = float(params.get("max_position_pct") or LONG_TERM_HOLD_PRESET["max_position_pct"])
        from backend.analysis.hold_outlook import suggested_allocation

        score = float(payload.score) if payload.score is not None else 70.0
        if payload.score is None and _daily_pick_cache.get("data", {}).get("ok"):
            pick_sym = _daily_pick_cache["data"].get("pick", {}).get("symbol")
            if pick_sym and normalize_symbol(pick_sym) == symbol:
                score = float(_daily_pick_cache["data"]["pick"].get("composite_score") or score)
        amount = payload.amount_usd
        if amount is None:
            amount = suggested_allocation(equity, score, max_position_pct=max_pos)["suggested_usd"]
        amount = float(amount)
        if amount <= 0:
            raise HTTPException(status_code=400, detail="Investment amount must be positive")

        if market_type == "futures":
            margin = amount
            notional = margin * leverage
        else:
            margin = amount
            notional = amount

        qty = notional / price if price > 0 else 0.0
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Quantity too small")

        stop_pct = float(params.get("stop_loss_pct") or LONG_TERM_HOLD_PRESET["stop_loss_pct"])
        stop_loss = price * (1.0 - stop_pct / 100.0)
        take_profit = price * (1.0 + max(0.0, float(params.get("take_profit_pct") or 0.0)) / 100.0)

        max_concurrent = int(params.get("max_concurrent_positions") or 1)
        active = BrokerBase.active_open_positions(db, mode)
        existing = BrokerBase.find_open_position(db, mode, symbol, market_type)
        if existing:
            position = broker.add_to_position(
                db,
                existing,
                qty=qty,
                price=price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=score,
                signal_id=None,
                maker=bool(params.get("use_maker_orders")),
            )
            action = "added"
        elif len(active) >= max_concurrent:
            syms = ", ".join(p.symbol for p in active)
            raise HTTPException(
                status_code=409,
                detail=f"Max concurrent positions ({max_concurrent}) reached: {syms}. Close one first.",
            )
        else:
            position = broker.open_position(
                db,
                symbol=symbol,
                side="long",
                qty=qty,
                price=price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                confidence=score,
                signal_id=None,
                market_type=market_type,
                leverage=leverage,
                margin=margin,
                strategy="daily_pick",
                atr=0.0,
                maker=bool(params.get("use_maker_orders")),
            )
            action = "opened"

    get_engine().mark_capacity_freed()
    overview = build_overview({symbol: price})
    return {
        "ok": True,
        "action": action,
        "mode": mode,
        "symbol": symbol,
        "amount_usd": round(amount, 2),
        "market_type": market_type,
        "leverage": leverage,
        "position_id": position.id,
        "overview": overview,
    }


_psx_pick_cache: dict = {"at": 0.0, "key": "", "data": None}
_PSX_PICK_TTL = 3600.0


@router.get("/research/psx/daily-pick")
def research_psx_daily_pick(limit: int = 80, refresh: bool = False):
    """Scan PSX universe, rank for long-term hold, return probabilistic daily pick (PKR)."""
    import time

    from backend.analysis.hold_outlook import build_psx_daily_pick
    from backend.data.psx_market_data import get_psx_market_data

    limit = max(20, min(int(limit), 100))
    settings = get_settings()
    with session_scope() as db:
        profile = get_settings_profile(db)
        params = profile.as_dict()

    equity = float(settings.psx_paper_balance)
    max_pos = float(params.get("max_position_pct") or 85.0)
    cache_key = f"v3-fund:{limit}:{round(equity, 2)}:{max_pos}"
    now = time.time()
    if (
        not refresh
        and _psx_pick_cache.get("data")
        and _psx_pick_cache.get("key") == cache_key
        and now - float(_psx_pick_cache.get("at") or 0) < _PSX_PICK_TTL
    ):
        return _psx_pick_cache["data"]

    market = get_psx_market_data()
    result = build_psx_daily_pick(
        market,
        equity=equity,
        limit=limit,
        max_position_pct=max_pos,
    )
    _psx_pick_cache.update({"at": now, "key": cache_key, "data": result})
    return result


@router.post("/research/psx/daily-pick/simulate")
def research_psx_daily_pick_simulate(payload: DailyPickSimulate):
    """Custom PSX horizon simulation without rescanning the universe."""
    from backend.analysis.hold_outlook import simulate_horizon
    from backend.data.psx_market_data import get_psx_market_data
    from backend.data.psx_symbols import normalize_psx_symbol

    symbol = normalize_psx_symbol(payload.symbol)
    market = get_psx_market_data()
    try:
        df = market.fetch_ohlcv(symbol, "1d", limit=400)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rets = df["close"].pct_change().replace([float("inf"), float("-inf")], float("nan")).dropna().to_numpy()
    sim = simulate_horizon(
        rets,
        payload.investment_usd,
        payload.horizon_days,
        score=payload.score,
        leverage=1.0,
    )
    return {"ok": True, "symbol": symbol, "currency": "PKR", "simulation": sim}


@router.get("/research/psx/daily-pick/outlook")
def research_psx_daily_pick_outlook(symbol: str):
    """Full PSX probabilistic outlook for one ticker without rescanning the universe."""
    from backend.analysis.hold_outlook import PSX_PROJECTION_MODES, build_symbol_pick_outlook
    from backend.data.psx_fundamentals import get_psx_fundamentals
    from backend.data.psx_market_data import get_psx_market_data
    from backend.data.psx_symbols import normalize_psx_symbol

    symbol = normalize_psx_symbol(symbol)
    settings = get_settings()
    with session_scope() as db:
        profile = get_settings_profile(db)
        params = profile.as_dict()

    equity = float(settings.psx_paper_balance)
    max_pos = float(params.get("max_position_pct") or 85.0)
    result = build_symbol_pick_outlook(
        get_psx_market_data(),
        symbol,
        equity=equity,
        timeframe="1d",
        max_position_pct=max_pos,
        currency="PKR",
        projection_modes=PSX_PROJECTION_MODES,
        asset_class="equity",
        fundamentals_provider=get_psx_fundamentals().fetch,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Outlook failed"))
    return result


@router.post("/research/psx/daily-pick/llm-validate")
def research_psx_daily_pick_llm_validate(payload: PsxLlmValidateRequest):
    """Second opinion: validate the PSX pick against ChatGPT and return side-by-side comparison."""
    from backend.analysis.psx_llm_review import validate_psx_pick_with_chatgpt
    from backend.credentials.openai import has_openai_credentials

    if not has_openai_credentials():
        raise HTTPException(
            status_code=400,
            detail="OpenAI API key not configured. Add OPENAI_API_KEY to .env or save a key in PSX Pick → ChatGPT.",
        )

    pick = None
    runners_up: list = []
    if payload.symbol:
        outlook = research_psx_daily_pick_outlook(payload.symbol)
        pick = outlook.get("pick")
    else:
        cached = _psx_pick_cache.get("data") or {}
        if cached.get("ok") and cached.get("pick"):
            pick = cached["pick"]
            runners_up = cached.get("runners_up") or []
        else:
            scan = research_psx_daily_pick(limit=80, refresh=False)
            if not scan.get("ok"):
                raise HTTPException(status_code=400, detail=scan.get("error", "PSX scan failed"))
            pick = scan.get("pick")
            runners_up = scan.get("runners_up") or []

    if not pick:
        raise HTTPException(status_code=400, detail="No PSX pick available to validate")

    if payload.refresh:
        from backend.analysis import psx_llm_review
        psx_llm_review._CACHE.pop(f"psx_llm:{pick.get('symbol', '').upper()}", None)  # noqa: SLF001

    result = validate_psx_pick_with_chatgpt(pick, runners_up=runners_up, use_cache=not payload.refresh)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "ChatGPT validation failed"))
    return result


@router.get("/validate")
def validate_route():
    with session_scope() as db:
        profile = get_settings_profile(db)
        return validate_settings(profile).as_dict()


# ---------------------------------------------------------------------------
# KuCoin API credentials (in-app; .env still supported as fallback)
# ---------------------------------------------------------------------------
@router.get("/credentials")
def credentials_status():
    return status_dict()


@router.post("/credentials")
def credentials_save(payload: CredentialsSave):
    result = save_credentials(payload.api_key, payload.api_secret, payload.api_passphrase)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Connection test failed"))
    return result


@router.post("/credentials/test")
def credentials_test(payload: CredentialsSave):
    result = test_connection(payload.api_key, payload.api_secret, payload.api_passphrase)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Connection test failed"))
    return result


@router.post("/credentials/retest")
def credentials_retest():
    if not status_dict().get("configured"):
        raise HTTPException(status_code=400, detail="No credentials configured")
    result = test_connection()
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Connection test failed"))
    return result


@router.delete("/credentials")
def credentials_clear():
    clear_credentials()
    return {"ok": True, **status_dict()}


# ---------------------------------------------------------------------------
# OpenAI API key (ChatGPT PSX validation)
# ---------------------------------------------------------------------------
@router.get("/openai/credentials")
def openai_credentials_status():
    from backend.credentials.openai import status_dict as openai_status

    return openai_status()


@router.post("/openai/credentials")
def openai_credentials_save(payload: OpenAICredentialsSave):
    from backend.credentials.openai import save_openai_credentials

    try:
        result = save_openai_credentials(payload.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "OpenAI connection test failed"))
    return result


@router.post("/openai/credentials/test")
def openai_credentials_test(payload: OpenAICredentialsSave):
    from backend.credentials.openai import test_openai_connection

    result = test_openai_connection(payload.api_key)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Connection test failed"))
    return result


@router.delete("/openai/credentials")
def openai_credentials_clear():
    from backend.credentials.openai import clear_openai_credentials, status_dict as openai_status

    clear_openai_credentials()
    return {"ok": True, **openai_status()}


@router.put("/mode")
def set_mode(payload: ModeUpdate):
    if payload.mode == "live" and not get_settings().has_live_credentials:
        raise HTTPException(
            status_code=400,
            detail="Live mode requires KuCoin API credentials. Add them in Calibration → KuCoin Connection.",
        )
    with session_scope() as db:
        profile = get_settings_profile(db)
        if payload.mode == "live":
            apply_live_calibration(profile)
        profile.mode = payload.mode
        db.flush()
        return profile.as_dict()


@router.post("/reset")
def reset_demo():
    """Wipe all demo-mode trades, positions and balance history, restoring the
    starting paper balance. Live-mode data is never touched.

    The engine is stopped first so a cycle can't re-open positions mid-wipe.
    Demo cash is derived from recorded demo trades, so deleting them alone
    restores the configured starting balance.
    """
    engine = get_engine()
    engine.stop()
    with session_scope() as db:
        profile = get_settings_profile(db)
        profile.engine_running = False
        db.execute(delete(Trade).where(Trade.mode == "demo"))
        db.execute(delete(Position).where(Position.mode == "demo"))
        db.execute(delete(BalanceSnapshot).where(BalanceSnapshot.mode == "demo"))
        db.flush()
    engine._log("info", "Demo account reset to starting balance")
    return build_overview()


@router.post("/engine")
def control_engine(payload: EngineControl):
    engine = get_engine()
    with session_scope() as db:
        profile = get_settings_profile(db)
        if payload.action == "start":
            if profile.mode == "live" and not get_settings().has_live_credentials:
                raise HTTPException(status_code=400, detail="Cannot start live mode without credentials.")
            v = validate_settings(profile)
            if not v.ok:
                raise HTTPException(
                    status_code=400,
                    detail="; ".join(i.message for i in v.issues if i.level == "error"),
                )
            profile.engine_running = True
        else:
            profile.engine_running = False
        db.flush()
        result = profile.as_dict()
    if payload.action == "start":
        engine.start()
    return {"ok": True, "settings": result}


# ---------------------------------------------------------------------------
# Trades / signals / positions / equity
# ---------------------------------------------------------------------------
@router.get("/trades/export")
def export_trades(mode: Optional[str] = None):
    with session_scope() as db:
        if mode is None:
            mode = get_settings_profile(db).mode
        trades = db.scalars(
            select(Trade).where(Trade.mode == mode).order_by(Trade.created_at.asc())
        ).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "created_at", "symbol", "side", "kind", "reason", "qty", "price",
        "fee", "realized_pnl", "confidence", "market_type", "position_id",
    ])
    for t in trades:
        writer.writerow([
            t.id, t.created_at.isoformat() if t.created_at else "",
            t.symbol, t.side, t.kind, t.reason, t.qty, t.price, t.fee,
            t.realized_pnl, t.confidence, t.market_type, t.position_id,
        ])
    buf.seek(0)
    filename = f"trades_{mode}_{dt.date.today().isoformat()}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/analytics")
def analytics(mode: Optional[str] = None):
    with session_scope() as db:
        if mode is None:
            mode = get_settings_profile(db).mode
        return compute_analytics(db, mode)


@router.get("/presets")
def list_presets_route():
    with session_scope() as db:
        return preset_mod.list_presets(db)


@router.post("/presets")
def save_preset_route(payload: PresetSave):
    with session_scope() as db:
        profile = get_settings_profile(db)
        return preset_mod.save_preset(db, payload.name, profile)


@router.post("/presets/load")
def load_preset_route(payload: PresetLoad):
    with session_scope() as db:
        profile = get_settings_profile(db)
        try:
            return preset_mod.load_preset(db, payload.name, profile)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Preset '{payload.name}' not found")


@router.delete("/presets/{name}")
def delete_preset_route(name: str):
    with session_scope() as db:
        if not preset_mod.delete_preset(db, name):
            raise HTTPException(status_code=404, detail="Preset not found")
        return {"ok": True}


@router.get("/trades")
def list_trades(limit: int = 100, mode: Optional[str] = None):
    with session_scope() as db:
        stmt = select(Trade).order_by(desc(Trade.created_at)).limit(limit)
        if mode:
            stmt = select(Trade).where(Trade.mode == mode).order_by(desc(Trade.created_at)).limit(limit)
        return [t.as_dict() for t in db.scalars(stmt).all()]


@router.get("/positions")
def list_positions(status: Optional[str] = None, mode: Optional[str] = None, limit: int = 100):
    with session_scope() as db:
        stmt = select(Position).order_by(desc(Position.opened_at)).limit(limit)
        conds = []
        if status:
            conds.append(Position.status == status)
        if mode:
            conds.append(Position.mode == mode)
        if conds:
            stmt = select(Position).where(*conds).order_by(desc(Position.opened_at)).limit(limit)
        rows = list(db.scalars(stmt).all())
        # Price the configured universe plus every symbol we actually hold so
        # off-universe Daily Pick / PSX holds show a live last price + P&L.
        try:
            prices = _current_prices([p.symbol for p in rows if p.status == "open"])
        except Exception:  # noqa: BLE001
            prices = {}
        broker = make_broker(mode or get_settings_profile(db).mode)
        try:
            equity = broker.get_account(db, prices).equity
        except Exception:  # noqa: BLE001
            equity = None
        return [p.as_dict(prices.get(p.symbol), equity=equity) for p in rows]


@router.get("/signals")
def list_signals(limit: int = 50, symbol: Optional[str] = None):
    with session_scope() as db:
        stmt = select(Signal).order_by(desc(Signal.created_at)).limit(limit)
        if symbol:
            stmt = select(Signal).where(Signal.symbol == symbol).order_by(desc(Signal.created_at)).limit(limit)
        return [s.as_dict() for s in db.scalars(stmt).all()]


@router.get("/signals/{signal_id}")
def get_signal(signal_id: int):
    with session_scope() as db:
        s = db.get(Signal, signal_id)
        if not s:
            raise HTTPException(status_code=404, detail="Signal not found")
        return s.as_dict()


@router.get("/equity")
def equity_curve(limit: int = 500, mode: Optional[str] = None):
    with session_scope() as db:
        if mode is None:
            mode = get_settings_profile(db).mode
        rows = db.scalars(
            select(BalanceSnapshot)
            .where(BalanceSnapshot.mode == mode)
            .order_by(desc(BalanceSnapshot.created_at))
            .limit(limit)
        ).all()
        return [r.as_dict() for r in reversed(rows)]


@router.post("/positions/{position_id}/close")
def close_position_route(position_id: int):
    prices = {}
    try:
        prices = _current_prices()
    except Exception:  # noqa: BLE001
        pass
    with session_scope() as db:
        pos = db.get(Position, position_id)
        if not pos or pos.status != "open":
            raise HTTPException(status_code=404, detail="Open position not found")
        broker = make_broker(pos.mode)
        price = prices.get(pos.symbol)
        if price is None:
            price = get_market_data().fetch_ticker_price(pos.symbol)
        broker.close_position(db, pos, price, "manual")
        pnl = pos.realized_pnl
        symbol = pos.symbol
    get_engine().note_external_close(symbol, pnl)
    get_engine().mark_capacity_freed()
    return build_overview(prices if prices else None)


# ---------------------------------------------------------------------------
# Strategies / backtesting / ML (Phases 0, 3, 4)
# ---------------------------------------------------------------------------
@router.get("/strategies")
def list_strategies_route():
    from backend.strategies import list_strategies
    return list_strategies()


@router.get("/meta/status")
def meta_status(symbol: Optional[str] = None):
    from backend.ml.meta_model import load_meta_model
    sym = symbol.upper() if symbol else None
    m = load_meta_model(sym)
    return {"trained": m.is_trained, "info": m.info, "symbol": sym}


@router.get("/meta/periods")
def meta_periods():
    from backend.ml.meta_model import HISTORY_PERIODS
    return [
        {"id": key, "label": meta["label"], "days": meta["days"]}
        for key, meta in HISTORY_PERIODS.items()
    ]


@router.get("/meta/models")
def meta_models():
    from backend.ml.meta_model import list_meta_models
    return list_meta_models()


@router.post("/backtest")
def run_backtest(payload: BacktestRequest):
    from backend.backtest.engine import Backtester, walk_forward
    from backend.strategies import get_strategy

    with session_scope() as db:
        params = get_settings_profile(db).as_dict()
    settings = get_settings()
    timeframe = payload.timeframe or settings.timeframe
    strategy_name = payload.strategy or params.get("strategy", "blended")
    symbol = payload.symbol.upper()
    params = dict(params)
    params["starting_equity"] = settings.paper_balance
    params["allow_short"] = params.get("market_type") == "futures"

    md = get_market_data()
    try:
        df = md.fetch_ohlcv(symbol, timeframe, limit=payload.limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Could not fetch data for {symbol}: {exc}")
    if len(df) < 100:
        raise HTTPException(status_code=400, detail="Not enough historical data for a backtest.")

    strategy = get_strategy(strategy_name)
    if not strategy.backtestable:
        raise HTTPException(
            status_code=400,
            detail=strategy.backtest_note or f"Strategy '{strategy_name}' is not backtestable.",
        )
    result = Backtester(params, timeframe).run(df, strategy, symbol)
    out = result.as_dict()
    if payload.walk_forward:
        out["walk_forward"] = walk_forward(df, strategy_name, params, timeframe, folds=4)
    return out


@router.post("/meta/train")
def train_meta(payload: MetaTrainRequest):
    from backend.ml.meta_model import train_meta_model

    with session_scope() as db:
        params = get_settings_profile(db).as_dict()
    settings = get_settings()
    timeframe = payload.timeframe or settings.timeframe
    strategy_name = payload.strategy or params.get("strategy", "blended")

    symbol = payload.symbol.upper() if payload.symbol else None
    if symbol and not payload.all_symbols:
        train_symbols = [symbol]
        save_symbol = symbol
        period = payload.period or "90d"
    else:
        train_symbols = list(settings.symbols)
        save_symbol = None
        period = payload.period

    result = train_meta_model(
        get_market_data(), train_symbols, strategy_name, params,
        timeframe=timeframe,
        limit=payload.limit,
        period=period,
        save_symbol=save_symbol,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "Training failed"))
    return result


@router.get("/trend/status")
def trend_status(
    symbol: str = "BTC/USDT",
    timeframe: str = "1m",
    days: int = 1095,
):
    from backend.ml.trend_predictor import model_status

    days = max(30, min(int(days), 1095))
    return model_status(symbol=symbol.upper(), timeframe=timeframe, days=days)


@router.get("/trend/models")
def trend_models():
    from backend.ml.trend_predictor import list_trained_models

    return {"models": list_trained_models()}


@router.get("/trend/forecast")
def trend_forecast(
    symbol: str = "BTC/USDT",
    timeframe: str = "1m",
    days: int = 1095,
    limit: int = 480,
):
    from backend.ml.trend_predictor import predict_timeline

    limit = max(60, min(int(limit), 1200))
    days = max(30, min(int(days), 1095))
    return predict_timeline(
        get_market_data(),
        symbol=symbol.upper(),
        timeframe=timeframe,
        days=days,
        limit=limit,
    )


@router.post("/trend/train")
def trend_train(payload: TrendTrainRequest):
    from backend.ml.trend_predictor import start_train_async

    result = start_train_async(
        get_market_data(),
        symbol=payload.symbol.upper(),
        timeframe=payload.timeframe,
        days=payload.days,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("error", "Training busy"))
    return result


@router.post("/analyze/{symbol:path}")
def analyze_now(symbol: str):
    """On-demand analysis for a symbol (does not place a trade)."""
    from backend.analysis.decision import evaluate

    symbol = symbol.upper()
    md = get_market_data()
    with session_scope() as db:
        profile = get_settings_profile(db)
        df = md.fetch_ohlcv(symbol, get_settings().timeframe, limit=300)
        decision = evaluate(
            df, symbol, ta_weight=profile.ta_weight, sentiment_weight=profile.sentiment_weight
        )
        return decision.as_dict()


# ---------------------------------------------------------------------------
# New coin offerings (NCO)
# ---------------------------------------------------------------------------
@router.get("/nco")
def list_nco():
    with session_scope() as db:
        rows = db.scalars(select(NcoListing).order_by(desc(NcoListing.launch_at)).limit(100)).all()
        return [r.as_dict() for r in rows]


@router.get("/nco/scan")
def scan_nco():
    return {"items": fetch_upcoming_kucoin_listings()}


@router.post("/nco/scan/import")
def import_nco_scan():
    items = fetch_upcoming_kucoin_listings()
    with session_scope() as db:
        added = import_scan_results(db, items)
        return {"imported": added, "items": items}


@router.post("/nco")
def create_nco(payload: NcoCreate):
    symbol = normalize_nco_symbol(payload.symbol)
    try:
        launch_at = dt.datetime.fromisoformat(payload.launch_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(400, "Invalid launch_at — use ISO-8601 datetime") from exc
    if launch_at.tzinfo is None:
        launch_at = launch_at.replace(tzinfo=dt.timezone.utc)
    with session_scope() as db:
        dup = db.scalars(
            select(NcoListing).where(
                NcoListing.symbol == symbol,
                NcoListing.status.in_(("scheduled", "watching", "entered")),
            )
        ).first()
        if dup:
            raise HTTPException(409, f"{symbol} is already on the NCO schedule")
        row = NcoListing(
            symbol=symbol,
            base_currency=symbol.split("/")[0],
            launch_at=launch_at,
            status="scheduled",
            source="manual",
            notes=payload.notes or "",
        )
        db.add(row)
        db.flush()
        return row.as_dict()


@router.put("/nco/{listing_id}")
def update_nco(listing_id: int, payload: NcoUpdate):
    with session_scope() as db:
        row = db.get(NcoListing, listing_id)
        if not row:
            raise HTTPException(404, "Listing not found")
        if payload.launch_at is not None:
            try:
                launch_at = dt.datetime.fromisoformat(payload.launch_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(400, "Invalid launch_at") from exc
            if launch_at.tzinfo is None:
                launch_at = launch_at.replace(tzinfo=dt.timezone.utc)
            row.launch_at = launch_at
        if payload.notes is not None:
            row.notes = payload.notes
        if payload.status is not None:
            if row.status not in ("scheduled", "watching"):
                raise HTTPException(400, "Only scheduled listings can be cancelled")
            row.status = payload.status
        row.updated_at = dt.datetime.now(dt.timezone.utc)
        db.flush()
        return row.as_dict()


@router.delete("/nco/{listing_id}")
def delete_nco(listing_id: int):
    with session_scope() as db:
        row = db.get(NcoListing, listing_id)
        if not row:
            raise HTTPException(404, "Listing not found")
        if row.status == "entered":
            raise HTTPException(400, "Cannot delete while position is open")
        db.delete(row)
        return {"ok": True}


# ---------------------------------------------------------------------------
# Evaluator agent (autonomous profitability tuning)
# ---------------------------------------------------------------------------
@router.post("/evaluator/run")
def evaluator_run(payload: EvaluatorRunRequest):
    """One-shot search: backtest configs, score profitability, optionally apply best to demo profile."""
    from backend.evaluator.agent import EvaluatorAgent

    return EvaluatorAgent(
        budget=payload.budget,
        months=payload.months,
        apply_changes=payload.apply,
        train_meta=payload.train_meta,
    ).run()


@router.post("/evaluator/start")
def evaluator_start(payload: EvaluatorStartRequest):
    """Start continuous evaluator loop (daemon thread)."""
    from backend.evaluator.service import get_evaluator_service

    svc = get_evaluator_service()
    svc.start(
        budget=payload.budget,
        months=payload.months,
        auto_apply=payload.auto_apply,
        train_meta=payload.train_meta,
        pause_seconds=payload.pause_seconds,
    )
    return svc.status()


@router.post("/evaluator/stop")
def evaluator_stop():
    """Stop the continuous evaluator loop."""
    from backend.evaluator.service import get_evaluator_service

    svc = get_evaluator_service()
    svc.stop()
    return svc.status()


@router.get("/evaluator/status")
def evaluator_status():
    """Evaluator thread state, stats, and recent log lines."""
    from backend.evaluator.service import get_evaluator_service

    return get_evaluator_service().status()


@router.get("/evaluator/experiments")
def evaluator_experiments(limit: int = 20):
    from backend.evaluator.experiments import list_experiments

    return {"experiments": list_experiments(limit=max(1, min(limit, 100)))}


@router.get("/evaluator/experiments/{run_id}")
def evaluator_experiment_detail(run_id: str):
    from backend.evaluator.experiments import get_experiment

    exp = get_experiment(run_id)
    if not exp:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return exp


@router.get("/evaluator/patterns")
def evaluator_trade_patterns():
    """Live trade pattern analysis from closed positions."""
    from backend.evaluator.trade_patterns import analyze_trade_patterns
    from backend.storage.db import get_settings_profile, session_scope

    with session_scope() as db:
        profile = get_settings_profile(db)
        return analyze_trade_patterns(db, mode=profile.mode)


@router.get("/evaluator/latest")
def evaluator_latest():
    from backend.evaluator.experiments import latest_experiment

    exp = latest_experiment()
    if not exp:
        raise HTTPException(status_code=404, detail="No evaluator runs yet")
    return exp


# ---------------------------------------------------------------------------
# WebSocket: pushes the overview snapshot periodically
# ---------------------------------------------------------------------------
@router.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            try:
                overview_data = await asyncio.to_thread(build_overview)
                await websocket.send_json(overview_data)
            except Exception as exc:  # noqa: BLE001
                await websocket.send_json({"error": str(exc)})
            await asyncio.sleep(3)
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001
        return
