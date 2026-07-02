"""Tests for KuCoin credential resolution."""
from __future__ import annotations

from unittest.mock import patch

from backend.credentials.kucoin import credential_source, has_kucoin_credentials, masked_key


def test_has_credentials_from_env():
    with patch("backend.credentials.kucoin.load_stored", return_value=None):
        with patch("backend.credentials.kucoin.get_settings") as gs:
            gs.return_value.kucoin_api_key = "key"
            gs.return_value.kucoin_api_secret = "secret"
            gs.return_value.kucoin_api_passphrase = "pass"
            assert has_kucoin_credentials()
            assert credential_source() == "env"


def test_app_store_takes_priority():
    with patch(
        "backend.credentials.kucoin.load_stored",
        return_value={"api_key": "abcd1234xyz", "api_secret": "b", "api_passphrase": "c"},
    ):
        assert has_kucoin_credentials()
        assert credential_source() == "app"
        assert masked_key().startswith("abcd")


def test_no_credentials():
    with patch("backend.credentials.kucoin.load_stored", return_value=None):
        with patch("backend.credentials.kucoin.get_settings") as gs:
            gs.return_value.kucoin_api_key = ""
            gs.return_value.kucoin_api_secret = ""
            gs.return_value.kucoin_api_passphrase = ""
            assert not has_kucoin_credentials()
            assert credential_source() == "none"
