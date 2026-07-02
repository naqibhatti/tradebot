"""KuCoin credential resolution, connection test, and client cache invalidation."""
from __future__ import annotations

from typing import Optional, Tuple

import ccxt

from backend.config import get_settings
from backend.credentials.store import clear_stored, load_stored, save_stored


def get_kucoin_credentials() -> Tuple[str, str, str]:
    """App store first, then ``.env`` fallback."""
    stored = load_stored()
    if stored:
        return stored["api_key"], stored["api_secret"], stored["api_passphrase"]
    s = get_settings()
    return s.kucoin_api_key, s.kucoin_api_secret, s.kucoin_api_passphrase


def has_kucoin_credentials() -> bool:
    key, secret, passphrase = get_kucoin_credentials()
    return bool(key and secret and passphrase)


def credential_source() -> str:
    if load_stored():
        return "app"
    s = get_settings()
    if s.kucoin_api_key and s.kucoin_api_secret and s.kucoin_api_passphrase:
        return "env"
    return "none"


def masked_key() -> str:
    key, _, _ = get_kucoin_credentials()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••"
    return f"{key[:4]}…{key[-4:]}"


def save_credentials(api_key: str, api_secret: str, api_passphrase: str) -> dict:
    backend = save_stored(api_key, api_secret, api_passphrase)
    reset_private_clients()
    result = test_connection(api_key, api_secret, api_passphrase)
    result["storage"] = backend
    result["masked_key"] = masked_key()
    result["source"] = "app"
    return result


def clear_credentials() -> None:
    clear_stored()
    reset_private_clients()


def reset_private_clients() -> None:
    """Drop cached authenticated ccxt clients so new credentials take effect."""
    from backend.data.market_data import reset_private_market_data

    reset_private_market_data()
    try:
        from backend.config import invalidate_settings_cache

        invalidate_settings_cache()
    except Exception:  # noqa: BLE001
        pass


def _make_spot(key: str, secret: str, passphrase: str) -> ccxt.kucoin:
    return ccxt.kucoin(
        {
            "apiKey": key,
            "secret": secret,
            "password": passphrase,
            "enableRateLimit": True,
            "timeout": 20_000,
        }
    )


def test_connection(
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    api_passphrase: Optional[str] = None,
) -> dict:
    """Verify credentials against KuCoin spot (+ futures if possible)."""
    if api_key is None:
        api_key, api_secret, api_passphrase = get_kucoin_credentials()
    if not (api_key and api_secret and api_passphrase):
        return {"ok": False, "error": "API key, secret and passphrase are required."}

    out: dict = {"ok": False, "spot_usdt": None, "futures_usdt": None, "permissions": []}
    try:
        ex = _make_spot(api_key, api_secret, api_passphrase)
        bal = ex.fetch_balance()
        usdt = bal.get("USDT") or {}
        free = float(usdt.get("free") or 0)
        total = float(usdt.get("total") or free)
        out["spot_usdt"] = round(total, 2)
        out["permissions"].append("spot")
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
        return out

    try:
        fut = ccxt.kucoinfutures(
            {
                "apiKey": api_key,
                "secret": api_secret,
                "password": api_passphrase,
                "enableRateLimit": True,
                "timeout": 20_000,
            }
        )
        fbal = fut.fetch_balance()
        usdt = fbal.get("USDT") or {}
        total = float(usdt.get("total") or usdt.get("free") or 0)
        out["futures_usdt"] = round(total, 2)
        out["permissions"].append("futures")
    except Exception:  # noqa: BLE001
        pass

    return out


def status_dict() -> dict:
    return {
        "configured": has_kucoin_credentials(),
        "source": credential_source(),
        "masked_key": masked_key(),
        "in_app": load_stored() is not None,
    }
