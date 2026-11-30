import json
import time
from unittest.mock import MagicMock, patch

import pytest
import requests

from dto import AvitoConfig
from parser.cookies.external_api import ExternalApiCookiesProvider


def _config(**overrides):
    values = {
        "urls": ["https://www.avito.ru/test"],
        "cookies_api_key": "test-key",
        "proxy_string": "user:pass@host:1",
        "purchase_cooldown": 600,
    }
    values.update(overrides)
    return AvitoConfig(**values)


def _write_cache(path, **overrides):
    payload = {
        "id": "abc",
        "cookies": {"a": "b"},
        "user_agent": "UA",
        "fingerprint": {"impersonate": "chrome", "headers": {"user-agent": "UA"}},
        "mobile": True,
        "proxy": "user:pass@host:1",
        "saved_at": time.time(),
        "status_history": [200],
        "last_purchase_at": time.time() - 10,
    }
    payload.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_fresh_cookies_for_same_proxy_are_loaded(tmp_path):
    storage = tmp_path / "cookies.json"
    _write_cache(storage)

    provider = ExternalApiCookiesProvider(_config(), storage_path=storage)

    assert provider.last_cookies == {"a": "b"}
    assert provider.last_id == "abc"


def test_stale_cookies_are_discarded(tmp_path):
    storage = tmp_path / "cookies.json"
    _write_cache(storage, saved_at=time.time() - 13 * 60 * 60)

    provider = ExternalApiCookiesProvider(_config(), storage_path=storage)

    assert provider.last_cookies is None
    assert provider.last_id is None
    # Старый кэш не должен блокировать покупку через purchase_cooldown
    assert provider.last_purchase_at is None


def test_cookies_issued_for_other_proxy_are_discarded(tmp_path):
    storage = tmp_path / "cookies.json"
    _write_cache(storage, proxy="other:secret@host:2")

    provider = ExternalApiCookiesProvider(_config(), storage_path=storage)

    assert provider.last_cookies is None


def test_legacy_cache_without_metadata_is_discarded(tmp_path):
    storage = tmp_path / "cookies.json"
    payload = _write_cache(storage)
    data = json.loads(storage.read_text(encoding="utf-8"))
    data.pop("saved_at")
    data.pop("proxy")
    storage.write_text(json.dumps(data), encoding="utf-8")

    provider = ExternalApiCookiesProvider(_config(), storage_path=storage)

    assert provider.last_cookies is None


def test_purchase_cooldown_blocks_purchase_even_without_handle_block(tmp_path):
    storage = tmp_path / "cookies.json"
    _write_cache(storage)
    provider = ExternalApiCookiesProvider(_config(), storage_path=storage)

    with patch("parser.cookies.external_api.requests.post") as post:
        cookies = provider._get_new_cookies()

    post.assert_not_called()
    assert cookies == {"a": "b"}


def test_successful_response_clears_pending_unblock(tmp_path):
    provider = ExternalApiCookiesProvider(
        _config(), storage_path=tmp_path / "cookies.json"
    )
    provider.unblock_started_at = time.time()

    response = MagicMock(status_code=200)
    response.cookies = {}
    provider.update(response)

    assert provider.unblock_started_at is None


def test_purchase_500_logs_proxy_hint(tmp_path):
    provider = ExternalApiCookiesProvider(
        _config(), storage_path=tmp_path / "cookies.json"
    )
    response = MagicMock(status_code=500, ok=False, text="internal error")
    response.raise_for_status.side_effect = requests.HTTPError("500 Server Error")

    with patch(
        "parser.cookies.external_api.requests.post", return_value=response
    ), patch.object(provider, "_handle_purchase_failure") as handle, patch(
        "parser.cookies.external_api.logger.error"
    ) as log_error:
        with pytest.raises(requests.HTTPError):
            provider._get_new_cookies()

    handle.assert_called_once_with(provider.PAUSE_FOR_ERROR)
    messages = [
        str(call.args[0]).lower()
        for call in log_error.call_args_list
        if call.args
    ]
    assert any("проверьте прокси" in message for message in messages)
    assert any("смените гео/оборудование" in message for message in messages)
