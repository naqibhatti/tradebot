"""Secure local storage for KuCoin API credentials.

Primary: OS keychain via ``keyring`` (Windows Credential Manager on Windows).
Fallback: Fernet-encrypted file under ``data_store/`` using a per-install random key.
"""
from __future__ import annotations

import base64
import json
import logging
import secrets
from pathlib import Path
from typing import Optional

from backend.config import DATA_DIR

_log = logging.getLogger("tradebot.credentials")

SERVICE = "KuCoinTradeBot"
ACCOUNT = "kucoin_api"
CRED_FILE = DATA_DIR / "kucoin_credentials.enc"
INSTALL_KEY_FILE = DATA_DIR / ".install_key"


def _fernet():
    from cryptography.fernet import Fernet

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if INSTALL_KEY_FILE.exists():
        raw = INSTALL_KEY_FILE.read_bytes()
    else:
        raw = secrets.token_bytes(32)
        INSTALL_KEY_FILE.write_bytes(raw)
    key = base64.urlsafe_b64encode(raw)
    return Fernet(key)


def _load_keyring() -> Optional[dict]:
    try:
        import keyring
    except ImportError:
        return None
    try:
        raw = keyring.get_password(SERVICE, ACCOUNT)
        if not raw:
            return None
        data = json.loads(raw)
        if data.get("api_key") and data.get("api_secret") and data.get("api_passphrase"):
            return data
    except Exception as exc:  # noqa: BLE001
        _log.warning("Keyring read failed: %s", exc)
    return None


def _save_keyring(data: dict) -> bool:
    try:
        import keyring
    except ImportError:
        return False
    try:
        keyring.set_password(SERVICE, ACCOUNT, json.dumps(data))
        return True
    except Exception as exc:  # noqa: BLE001
        _log.warning("Keyring write failed: %s", exc)
        return False


def _delete_keyring() -> None:
    try:
        import keyring
        keyring.delete_password(SERVICE, ACCOUNT)
    except Exception:  # noqa: BLE001
        pass


def _load_file() -> Optional[dict]:
    if not CRED_FILE.exists():
        return None
    try:
        token = CRED_FILE.read_bytes()
        raw = _fernet().decrypt(token)
        data = json.loads(raw.decode())
        if data.get("api_key") and data.get("api_secret") and data.get("api_passphrase"):
            return data
    except Exception as exc:  # noqa: BLE001
        _log.warning("Encrypted credential file read failed: %s", exc)
    return None


def _save_file(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    token = _fernet().encrypt(json.dumps(data).encode())
    CRED_FILE.write_bytes(token)


def _delete_file() -> None:
    try:
        CRED_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def load_stored() -> Optional[dict]:
    """Load credentials saved in the app (not .env)."""
    return _load_keyring() or _load_file()


def save_stored(api_key: str, api_secret: str, api_passphrase: str) -> str:
    """Persist credentials; returns storage backend used ('keyring' or 'file')."""
    data = {
        "api_key": api_key.strip(),
        "api_secret": api_secret.strip(),
        "api_passphrase": api_passphrase.strip(),
    }
    if _save_keyring(data):
        _delete_file()
        return "keyring"
    _save_file(data)
    return "file"


def clear_stored() -> None:
    _delete_keyring()
    _delete_file()
