import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest
from curl_cffi import requests

from parser.http.client import (
    HttpClient,
    HttpRequestCancelled,
    HttpStatusError,
    _normalize_ca_path,
    get_ca_bundle,
)
from parser.proxies.proxy import NoProxy


# --- CA bundle / curl (77) ---


def test_get_ca_bundle_from_env(monkeypatch):
    with tempfile.NamedTemporaryFile(suffix=".pem", delete=False) as f:
        fake_cert = f.name
    try:
        monkeypatch.setenv("CURL_CA_BUNDLE", fake_cert)
        assert get_ca_bundle() == fake_cert
    finally:
        if os.path.exists(fake_cert):
            os.remove(fake_cert)


def test_get_ca_bundle_from_certifi(monkeypatch):
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    with tempfile.NamedTemporaryFile(suffix=".pem", delete=False) as f:
        fake_cert = f.name
    try:
        with patch("certifi.where", return_value=fake_cert):
            bundle = get_ca_bundle()
            assert bundle == fake_cert
    finally:
        if os.path.exists(fake_cert):
            os.remove(fake_cert)


def test_get_ca_bundle_from_meipass(monkeypatch):
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    with tempfile.TemporaryDirectory() as tmp_dir:
        cert_dir = Path(tmp_dir) / "certifi"
        cert_dir.mkdir(parents=True, exist_ok=True)
        cert_file = cert_dir / "cacert.pem"
        cert_file.write_text("dummy-cert-data", encoding="utf-8")

        monkeypatch.setattr(sys, "_MEIPASS", tmp_dir, raising=False)
        with patch("certifi.where", return_value=str(Path(tmp_dir) / "nonexistent" / "cacert.pem")):
            bundle = get_ca_bundle()
            assert bundle == str(cert_file)


def test_get_ca_bundle_missing_returns_false(monkeypatch):
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    if hasattr(sys, "_MEIPASS"):
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    with patch("certifi.where", return_value=r"C:\nonexistent\cacert.pem"):
        bundle = get_ca_bundle()
        assert bundle is False


def test_normalize_ca_path_ascii():
    ascii_path = r"C:\Users\test\cacert.pem"
    assert _normalize_ca_path(ascii_path) == ascii_path


def test_http_client_init_with_custom_verify():
    proxy = NoProxy()
    client = HttpClient(proxy=proxy, verify=False)
    assert client.verify is False


def test_http_client_recovers_from_curl_77():
    proxy = NoProxy()
    client = HttpClient(proxy=proxy, verify=r"C:\fake\broken\cacert.pem")
    assert client.verify == r"C:\fake\broken\cacert.pem"

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.raise_for_status = MagicMock()

    calls = 0

    mock_session = MagicMock()

    def mock_request(method, url, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise requests.RequestsError(
                "Failed to perform, curl: (77) error setting certificate verify locations: "
                r"CAfile: C:\fake\broken\cacert.pem CApath: none."
            )
        return fake_response

    mock_session.request = mock_request
    mock_session.close = MagicMock()

    with patch.object(client, "_build_client", return_value=mock_session):
        client._client = mock_session
        response = client.request("GET", "https://m.avito.ru/api/1/card/items/123")
        assert response == fake_response
        assert client.verify is False
        assert calls == 2


def test_http_client_fetch_item_data():
    proxy = NoProxy()
    client = HttpClient(proxy=proxy, verify=False)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": 12345, "title": "Test Item"}

    with patch.object(client, "request", return_value=mock_resp) as mock_req:
        data = client.fetch_item_data(12345)
        assert data == {"id": 12345, "title": "Test Item"}
        mock_req.assert_called_once()
        assert "12345" in mock_req.call_args[0][1]


# --- Ретраи, блокировки, 4xx и stop_event ---


def test_block_changes_proxy_before_refreshing_spfa_cookies():
    client = HttpClient.__new__(HttpClient)
    client.timeout = 20
    client.max_retries = 2
    client.retry_delay = 0
    client.block_threshold = 1
    client._block_attempts = 0

    events = MagicMock()
    client.proxy = MagicMock()
    client.cookies = MagicMock()
    events.attach_mock(client.proxy, "proxy")
    events.attach_mock(client.cookies, "cookies")

    blocked = MagicMock(status_code=429)
    successful = MagicMock(status_code=200)
    client._client = MagicMock()
    client._client.request.side_effect = [blocked, successful]
    client._reset_client = MagicMock()

    with patch("parser.http.client.time.sleep"):
        assert client.request("GET", "https://m.avito.ru/api/1/card/items/1") is successful

    assert events.method_calls[:4] == [
        call.cookies.update(blocked),
        call.proxy.handle_block(),
        call.cookies.handle_block(),
        call.cookies.update(successful),
    ]
    client._reset_client.assert_called_once_with()


def test_repeated_network_errors_recover_proxy_and_cookies():
    client = HttpClient.__new__(HttpClient)
    client.timeout = 20
    client.max_retries = 2
    client.retry_delay = 0
    client.block_threshold = 2
    client._block_attempts = 0
    client.proxy = MagicMock()
    client.cookies = MagicMock()
    client._client = MagicMock()
    client._client.request.side_effect = requests.RequestsError("timeout")
    client._recover_session = MagicMock()

    with patch("parser.http.client.time.sleep"):
        try:
            client.request("GET", "https://m.avito.ru/api/1/card/items/1")
        except RuntimeError:
            pass

    assert client._client.request.call_count == 2
    client._recover_session.assert_called_once_with()


def _client_with_responses(*responses):
    client = HttpClient.__new__(HttpClient)
    client.timeout = 20
    client.max_retries = len(responses)
    client.retry_delay = 0
    client.block_threshold = 3
    client._block_attempts = 0
    client.proxy = MagicMock()
    client.cookies = MagicMock()
    client._client = MagicMock()
    client._client.request.side_effect = list(responses)
    client._recover_session = MagicMock()
    return client


def test_404_is_not_retried_and_does_not_change_proxy():
    client = _client_with_responses(MagicMock(status_code=404))

    with patch("parser.http.client.time.sleep"):
        with pytest.raises(HttpStatusError) as exc_info:
            client.request("GET", "https://m.avito.ru/api/1/card/items/1")

    assert exc_info.value.status_code == 404
    assert client._client.request.call_count == 1
    client._recover_session.assert_not_called()


def test_500_is_retried_and_recovers_after_threshold():
    client = _client_with_responses(
        MagicMock(status_code=500),
        MagicMock(status_code=500),
        MagicMock(status_code=200),
    )
    client.block_threshold = 2

    with patch("parser.http.client.time.sleep"):
        response = client.request("GET", "https://m.avito.ru/api/1/card/items/1")

    assert response.status_code == 200
    assert client._client.request.call_count == 3
    client._recover_session.assert_called_once_with()


def test_stop_event_cancels_request_between_retries():
    client = _client_with_responses(requests.RequestsError("timeout"))
    client.max_retries = 3
    client.block_threshold = 99
    client.stop_event = threading.Event()
    client.stop_event.set()

    with patch("parser.http.client.time.sleep"):
        with pytest.raises(HttpRequestCancelled):
            client.request("GET", "https://m.avito.ru/api/1/card/items/1")

    assert client._client.request.call_count == 0


def test_card_404_returns_none_instead_of_raising():
    client = _client_with_responses(MagicMock(status_code=404))

    with patch("parser.http.client.time.sleep"):
        assert client.fetch_item_data(123) is None


# --- Заголовки карточки ---


class _Headers:
    def __init__(self, values):
        self._values = values

    def get(self, key):
        return self._values.get(key)


def _client_with_headers(values):
    client = HttpClient.__new__(HttpClient)
    client._client = type("Session", (), {"headers": _Headers(values)})()
    return client


def test_card_headers_use_mobile_fingerprint():
    client = _client_with_headers(
        {
            "user-agent": "Mozilla/5.0 (Linux; Android 15; Pixel 8 Pro) Mobile Safari/537.36",
            "sec-ch-ua": '"Not=A?Brand";v="99", "Google Chrome";v="131"',
            "sec-ch-ua-mobile": "?1",
            "sec-ch-ua-platform": '"Android"',
        }
    )

    headers = client._card_headers()

    assert "Pixel 8 Pro" in headers["user-agent"]
    assert headers["sec-ch-ua-mobile"] == "?1"


def test_card_headers_keep_mobile_defaults_for_desktop_session():
    client = _client_with_headers(
        {
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/150.0.0.0 Safari/537.36",
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        }
    )

    headers = client._card_headers()

    assert headers["user-agent"] == HttpClient.ITEM_API_HEADERS["user-agent"]
    assert headers["sec-ch-ua-mobile"] == "?1"


def test_build_client_does_not_override_browser_headers():
    """UA/sec-ch/Accept-Language должен отдавать curl_cffi по impersonate."""
    client = HttpClient(proxy=NoProxy(), verify=False)
    headers = client._client.headers

    assert headers.get("user-agent") is None
    assert headers.get("accept-language") is None
    assert headers.get("sec-ch-ua") is None
    assert headers.get("accept") is None
    assert headers.get("referer") == "https://www.avito.ru/"


def test_build_client_uses_fingerprint_impersonate_and_headers():
    cookies = MagicMock()
    cookies.get_fingerprint.return_value = {
        "impersonate": "safari",
        "headers": {
            "user-agent": "SafariUserAgent",
            "accept-language": "ru-RU,ru;q=0.9",
        },
    }
    cookies.get.return_value = {}

    client = HttpClient(proxy=NoProxy(), cookies=cookies, verify=False)

    assert client._client.impersonate == "safari"
    assert client._client.headers.get("user-agent") == "SafariUserAgent"
    assert client._client.headers.get("accept-language") == "ru-RU,ru;q=0.9"


def test_build_client_guesses_impersonate_from_cookie_user_agent():
    cookies = MagicMock()
    cookies.get_fingerprint.return_value = None
    cookies.get_user_agent.return_value = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Safari/605.1.15"
    )
    cookies.get.return_value = {}

    client = HttpClient(proxy=NoProxy(), cookies=cookies, verify=False)

    assert client._client.impersonate == "safari"
