import json

import pytest

from parser.cookies.own_cookies import OwnCookiesProvider
from utils.curl_cookies import (
    CurlAuthError,
    CurlCookiesError,
    is_authorized,
    parse_curl_command,
    parse_curl_cookies,
    parse_cookie_string,
    save_own_cookies,
)

# Пример реальной команды «Copy as cURL (bash)» из Chrome
CURL_BASH = r"""curl --url 'https://www.avito.ru/web/1/profiles/list?limit=3&withEntities=true' \
  -H 'accept: application/json, text/plain, */*' \
  -H 'cache-control: no-cache, no-store, max-age=0' \
  -b 'srv_id=R1d7kd16K8-eTOJH.S-vwkL0ZwYKvA7Ugb4aQrArtW68h0ikqd06CW_3JXQ8r4CnaMUwp9ZQg; u=37csaofb.1diol36; _ym_uid=1762160537666833986; adrcid=AFBkLCFkjnW8IpFy1EoPOdw; cookie_consent_shown=1; sessid=eyJhbGciOiJIUzUxMiJ9.eyJleHAiOjE3OTYwNTM5NDN9.ZbAMzStCtCW5dhi6; auth=1; rt=6eedf7702b081b526b0899867032330e; cfidsw-avito=/q0lSpR+OGJrByccZ6j6uo2/wsJIGrX6TuL1bUHLwdtaXspZA0cir6eGM5aYxrEQ6dALLl7syTC==; v=1795967522' \
  -H 'pragma: no-cache' \
  -H 'priority: u=1, i' \
  -H 'sec-ch-ua: "Chromium";v="158", "Not.A/Brand";v="24", "Google Chrome";v="158"' \
  -H 'sec-ch-ua-mobile: ?0' \
  -H 'sec-ch-ua-platform: "Windows"' \
  -H 'user-agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36'
"""


def test_parse_bash_curl_with_cookie_option():
    parsed = parse_curl_cookies(CURL_BASH)

    assert parsed.cookies["auth"] == "1"
    assert parsed.cookies["srv_id"].startswith("R1d7kd16K8")
    # значение с '=' внутри не должно обрезаться
    assert parsed.cookies["cfidsw-avito"].endswith("==")
    assert parsed.cookies["v"] == "1795967522"
    assert parsed.url == "https://www.avito.ru/web/1/profiles/list?limit=3&withEntities=true"
    assert "Chrome/158" in parsed.user_agent
    assert parsed.headers["sec-ch-ua-mobile"] == "?0"
    # «лишние» заголовки не сохраняем
    assert "accept" not in parsed.headers
    assert "priority" not in parsed.headers


def test_parse_cookie_header_variant():
    text = (
        "curl 'https://www.avito.ru/' "
        "-H 'cookie: a=1; auth=1; b=2' "
        "-H 'user-agent: TestUA'"
    )
    parsed = parse_curl_cookies(text)

    assert parsed.cookies == {"a": "1", "auth": "1", "b": "2"}
    assert parsed.user_agent == "TestUA"


def test_parse_cookie_long_option():
    text = "curl --url https://www.avito.ru/ --cookie 'sessid=x; auth=1'"
    parsed = parse_curl_cookies(text)

    assert parsed.cookies["sessid"] == "x"
    assert parsed.url == "https://www.avito.ru/"


def test_parse_windows_cmd_style():
    text = (
        "curl ^\"https://www.avito.ru/^\" ^\n"
        "  -H ^\"cookie: auth=1; sessid=abc^\" ^\n"
        "  -H ^\"user-agent: CmdUA^\""
    )
    parsed = parse_curl_cookies(text)

    assert parsed.cookies["auth"] == "1"
    assert parsed.cookies["sessid"] == "abc"
    assert parsed.user_agent == "CmdUA"


def test_cookie_string_keeps_equals_in_value():
    cookies = parse_cookie_string("a=1; token=abc==; empty=; flag")
    assert cookies == {"a": "1", "token": "abc==", "empty": ""}


def test_missing_auth_is_rejected():
    text = "curl 'https://www.avito.ru/' -b 'sessid=x; u=1'"
    with pytest.raises(CurlAuthError):
        parse_curl_cookies(text)


def test_auth_not_equal_one_is_rejected():
    text = "curl 'https://www.avito.ru/' -b 'sessid=x; auth=0'"
    with pytest.raises(CurlAuthError):
        parse_curl_cookies(text)


def test_no_cookies_is_rejected():
    text = "curl 'https://www.avito.ru/profile' -H 'accept: */*'"
    with pytest.raises(CurlCookiesError):
        parse_curl_cookies(text)


def test_empty_input_is_rejected():
    for value in ("", "   ", "\n\n"):
        with pytest.raises(CurlCookiesError):
            parse_curl_cookies(value)


def test_broken_quotes_do_not_crash_parser():
    # Незакрытая кавычка: shlex падает, должен сработать запасной разбор
    text = "curl 'https://www.avito.ru/' -b 'auth=1; sessid=abc"
    parsed = parse_curl_command(text)
    assert parsed.cookies.get("auth") == "1"


def test_is_authorized():
    assert is_authorized({"auth": "1"}) is True
    assert is_authorized({"auth": "0"}) is False
    assert is_authorized({}) is False


def test_repr_does_not_leak_cookie_values():
    parsed = parse_curl_cookies(CURL_BASH)
    assert "R1d7kd16K8" not in repr(parsed)
    assert "sessid" not in repr(parsed)


def test_save_own_cookies_roundtrip(tmp_path):
    parsed = parse_curl_cookies(CURL_BASH)
    storage = tmp_path / "own_cookies.json"

    path = save_own_cookies(parsed, storage_path=storage)

    assert path == storage
    data = json.loads(storage.read_text(encoding="utf-8"))
    assert data["source"] == "curl"
    assert data["cookie_count"] == len(parsed.cookies)
    assert data["cookies"]["auth"] == "1"
    assert data["user_agent"] == parsed.user_agent
    assert data["headers"]["sec-ch-ua-platform"] == '"Windows"'
    assert not (tmp_path / ".own_cookies.json.tmp").exists()

    provider = OwnCookiesProvider(storage_path=storage, save_on_exit=False)
    assert provider.get()["auth"] == "1"
    assert provider.get_user_agent() == parsed.user_agent
    fingerprint = provider.get_fingerprint()
    assert fingerprint["headers"]["user-agent"] == parsed.user_agent
    assert "accept" not in fingerprint["headers"]
    # В CURL_BASH браузер Chrome — профиль TLS должен быть chrome
    assert fingerprint["impersonate"] == "chrome"


def test_own_cookies_fingerprint_selects_safari_for_safari_ua(tmp_path):
    storage = tmp_path / "safari_cookies.json"
    storage.write_text(
        json.dumps(
            {
                "cookies": {"auth": "1", "sessid": "x"},
                "user_agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                    "Version/17.0 Safari/605.1.15"
                ),
            }
        ),
        encoding="utf-8",
    )

    provider = OwnCookiesProvider(storage_path=storage, save_on_exit=False)
    fingerprint = provider.get_fingerprint()

    assert fingerprint["impersonate"] == "safari"
    assert "Safari" in fingerprint["headers"]["user-agent"]
