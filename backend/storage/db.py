"""Database engine, session factory and initialization helpers."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Dict, Iterator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from backend.config import get_settings
from backend.storage.models import Base, SettingsProfile
from backend.trading.presets import seed_default_presets

_settings = get_settings()

engine = create_engine(
    _settings.database_url,
    # 30s busy timeout so concurrent writers wait instead of erroring.
    connect_args={"check_same_thread": False, "timeout": 30},
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_conn, _conn_record):
    """WAL mode lets reads run concurrently with a writer; busy_timeout makes
    writers wait for a lock rather than failing immediately."""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


# New columns added after the first release, keyed by table -> {column: DDL}.
# Applied to pre-existing SQLite databases via ALTER TABLE (additive only).
_MIGRATIONS: Dict[str, Dict[str, str]] = {
    "settings_profile": {
        "market_type": "VARCHAR(8) DEFAULT 'spot'",
        "leverage": "FLOAT DEFAULT 3.0",
        "strategy": "VARCHAR(24) DEFAULT 'blended'",
        "use_regime_filter": "BOOLEAN DEFAULT 1",
        "use_atr_exits": "BOOLEAN DEFAULT 1",
        "atr_stop_mult": "FLOAT DEFAULT 2.0",
        "atr_target_mult": "FLOAT DEFAULT 3.0",
        "use_trailing_stop": "BOOLEAN DEFAULT 1",
        "trailing_atr_mult": "FLOAT DEFAULT 2.5",
        "use_signal_reversal_exit": "BOOLEAN DEFAULT 1",
        "breakeven_at_r": "FLOAT DEFAULT 1.0",
        "use_partial_tp": "BOOLEAN DEFAULT 1",
        "partial_tp_pct": "FLOAT DEFAULT 50.0",
        "max_hold_hours": "FLOAT DEFAULT 0.0",
        "use_maker_orders": "BOOLEAN DEFAULT 0",
        "use_vol_target": "BOOLEAN DEFAULT 0",
        "vol_target_pct": "FLOAT DEFAULT 2.0",
        "use_kelly": "BOOLEAN DEFAULT 0",
        "kelly_fraction": "FLOAT DEFAULT 0.25",
        "use_correlation_cap": "BOOLEAN DEFAULT 1",
        "use_meta_filter": "BOOLEAN DEFAULT 0",
        "meta_threshold": "FLOAT DEFAULT 0.5",
        "use_mtf": "BOOLEAN DEFAULT 0",
        "higher_timeframe": "VARCHAR(8) DEFAULT '4h'",
        "use_funding_filter": "BOOLEAN DEFAULT 0",
        "max_consecutive_losses": "INTEGER DEFAULT 3",
        "loss_streak_cooldown_minutes": "INTEGER DEFAULT 120",
        "max_api_errors": "INTEGER DEFAULT 5",
        "api_error_cooldown_minutes": "INTEGER DEFAULT 15",
        "max_spread_bps": "FLOAT DEFAULT 20.0",
        "net_exposure_limit_pct": "FLOAT DEFAULT 80.0",
        "live_read_only": "BOOLEAN DEFAULT 0",
        "use_onchain": "BOOLEAN DEFAULT 0",
        "enabled_symbols_json": "TEXT DEFAULT ''",
        "nco_enabled": "BOOLEAN DEFAULT 1",
        "nco_allocation_pct": "FLOAT DEFAULT 5.0",
        "nco_peak_trail_pct": "FLOAT DEFAULT 8.0",
        "nco_stop_loss_pct": "FLOAT DEFAULT 12.0",
        "nco_entry_confidence": "FLOAT DEFAULT 55.0",
        "nco_watch_minutes": "INTEGER DEFAULT 30",
        "nco_max_hold_hours": "FLOAT DEFAULT 24.0",
        "use_exchange_stops": "BOOLEAN DEFAULT 1",
        "scalping_timeframe": "VARCHAR(8) DEFAULT '5m'",
        "scalping_loop_seconds": "INTEGER DEFAULT 15",
        "scalping_max_hold_minutes": "INTEGER DEFAULT 120",
        "hold_timeframe": "VARCHAR(8) DEFAULT '1d'",
        "hold_entry_score": "FLOAT DEFAULT 62.0",
        "hold_exit_score": "FLOAT DEFAULT 38.0",
        "hold_check_interval_seconds": "INTEGER DEFAULT 3600",
    },
    "positions": {
        "market_type": "VARCHAR(8) DEFAULT 'spot'",
        "leverage": "FLOAT DEFAULT 1.0",
        "margin": "FLOAT DEFAULT 0.0",
        "liquidation_price": "FLOAT DEFAULT 0.0",
        "strategy": "VARCHAR(24) DEFAULT 'blended'",
        "initial_stop": "FLOAT DEFAULT 0.0",
        "extreme_price": "FLOAT DEFAULT 0.0",
        "atr_at_entry": "FLOAT DEFAULT 0.0",
        "partial_done": "BOOLEAN DEFAULT 0",
        "exchange_stop_order_id": "VARCHAR(64) DEFAULT ''",
        "exchange_tp_order_id": "VARCHAR(64) DEFAULT ''",
        "funding_accrued": "FLOAT DEFAULT 0.0",
    },
    "trades": {
        "market_type": "VARCHAR(8) DEFAULT 'spot'",
    },
    "signals": {
        "features_json": "TEXT DEFAULT '{}'",
        "meta_prob": "FLOAT DEFAULT 0.0",
        "strategy": "VARCHAR(24) DEFAULT 'blended'",
        "regime": "VARCHAR(16) DEFAULT ''",
    },
}


def _run_migrations() -> None:
    """Additively add any missing columns to an existing database."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, columns in _MIGRATIONS.items():
            if table not in existing_tables:
                continue
            present = {c["name"] for c in inspector.get_columns(table)}
            for col, ddl in columns.items():
                if col not in present:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))


def init_db() -> None:
    """Create tables, migrate, and ensure the single settings row exists."""
    Base.metadata.create_all(engine)
    _run_migrations()
    with session_scope() as db:
        profile = db.get(SettingsProfile, 1)
        if profile is None:
            db.add(SettingsProfile(id=1))
        seed_default_presets(db)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional session context manager."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_settings_profile(db: Session) -> SettingsProfile:
    profile = db.get(SettingsProfile, 1)
    if profile is None:
        profile = SettingsProfile(id=1)
        db.add(profile)
        db.flush()
    return profile
