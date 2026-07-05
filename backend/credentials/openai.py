"""OpenAI API key storage and resolution (app store + .env fallback)."""
from __future__ import annotations

import base64
import json
import logging
import secrets
from pathlib import Path
from typing import Optional

from backend.config import DATA_DIR, get_settings

_log = logging.getLogger("tradebot.openai")

SERVICE = "KuCoinTradeBot"
ACCOUNT = "openai_api"
CRED_FILE = DATA_DIR / "openai_credentials.enc"
INSTALL_KEY_FILE = DATA_DIR / ".install_key"


def _fernet():
    from cryptography.fernet import Fernet

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if INSTALL_KEY_FILE.exists():
        raw = INSTALL_KEY_FILE.read_bytes()
    else:
        raw = secrets.token_bytes(32)
        INSTALL_KEY_FILE.write_bytes(raw)
    return Fernet(base64.urlsafe_b64encode(raw))


def _load_keyring() -> Optional[str]:
    try:
        import keyring
    except ImportError:
        return None
    try:
        raw = keyring.get_password(SERVICE, ACCOUNT)
        if raw:
            data = json.loads(raw)
            key = (data.get("api_key") or "").strip()
            return key or None
    except Exception as exc:  # noqa: BLE001
        _log.warning("OpenAI keyring read failed: %s", exc)
    return None


def _save_keyring(api_key: str) -> bool:
    try:
        import keyring
    except ImportError:
        return False
    try:
        keyring.set_password(SERVICE, ACCOUNT, json.dumps({"api_key": api_key.strip()}))
        return True
    except Exception as exc:  # noqa: BLE001
        _log.warning("OpenAI keyring write failed: %s", exc)
    return False


def _delete_keyring() -> None:
    try:
        import keyring
        keyring.delete_password(SERVICE, ACCOUNT)
    except Exception:  # noqa: BLE001
        pass


def _load_file() -> Optional[str]:
    if not CRED_FILE.exists():
        return None
    try:
        raw = _fernet().decrypt(CRED_FILE.read_bytes())
        data = json.loads(raw.decode())
        key = (data.get("api_key") or "").strip()
        return key or None
    except Exception as exc:  # noqa: BLE001
        _log.warning("OpenAI encrypted file read failed: %s", exc)
    return None


def _save_file(api_key: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CRED_FILE.write_bytes(_fernet().encrypt(json.dumps({"api_key": api_key.strip()}).encode()))


def _delete_file() -> None:
    try:
        CRED_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def load_stored_openai_key() -> Optional[str]:
    return _load_keyring() or _load_file()


def get_openai_api_key() -> str:
    stored = load_stored_openai_key()
    if stored:
        return stored
    return (get_settings().openai_api_key or "").strip()


def has_openai_credentials() -> bool:
    return bool(get_openai_api_key())


def credential_source() -> str:
    if load_stored_openai_key():
        return "app"
    if get_settings().openai_api_key:
        return "env"
    return "none"


def masked_key() -> str:
    key = get_openai_api_key()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••"
    return f"{key[:4]}…{key[-4:]}"


def save_openai_credentials(api_key: str) -> dict:
    key = api_key.strip()
    if not key:
        raise ValueError("API key is required")
    backend = "keyring" if _save_keyring(key) else "file"
    if backend == "file":
        _delete_keyring()
        _save_file(key)
    else:
        _delete_file()
    result = test_openai_connection(key)
    result["storage"] = backend
    result["masked_key"] = masked_key()
    result["source"] = "app"
    return result


def clear_openai_credentials() -> None:
    _delete_keyring()
    _delete_file()


def test_openai_connection(api_key: Optional[str] = None) -> dict:
    key = (api_key or get_openai_api_key()).strip()
    if not key:
        return {"ok": False, "error": "No OpenAI API key configured"}
    try:
        import requests

        res = requests.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=15,
        )
        if res.status_code == 401:
            return {"ok": False, "error": "Invalid API key (401)"}
        if res.status_code >= 400:
            return {"ok": False, "error": f"OpenAI API error {res.status_code}"}
        return {"ok": True, "message": "OpenAI API key is valid"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def status_dict() -> dict:
    return {
        "configured": has_openai_credentials(),
        "masked_key": masked_key(),
        "source": credential_source(),
        "model": get_settings().openai_model,
    }
