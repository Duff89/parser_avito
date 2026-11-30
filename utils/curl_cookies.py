"""
Добавление своих cookies без Playwright: пользователь копирует запрос
из браузера (DevTools → Copy as cURL) и вставляет его в GUI.

Модуль только разбирает команду и сохраняет cookies в storage/own_cookies.json.
Значения cookies никогда не логируются.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from lang import (
    CURL_COOKIES_EMPTY,
    CURL_COOKIES_NO_AUTH,
    CURL_COOKIES_NOT_FOUND,
    CURL_COOKIES_PARSE_ERROR,
)

DEFAULT_STORAGE_PATH = "storage/own_cookies.json"

# Из curl сохраняем только «безопасные» заголовки браузера, чтобы клиент
# выглядел как браузер пользователя. Никакие Authorization/токены не пишем.
ALLOWED_HEADERS = (
    "user-agent",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "accept-language",
)

_COOKIE_ARG_RE = re.compile(
    r"(?:-b|--cookie)[\s=]+(['\"])(?P<value>.*?)\1", re.DOTALL | re.IGNORECASE
)
_COOKIE_HEADER_RE = re.compile(
    r"(?:-H|--header)[\s=]+(['\"])\s*cookie:\s*(?P<value>.*?)\1",
    re.DOTALL | re.IGNORECASE,
)
_USER_AGENT_RE = re.compile(
    r"(?:-A|--user-agent)[\s=]+(['\"])(?P<value>.*?)\1", re.DOTALL | re.IGNORECASE
)
_URL_RE = re.compile(r"https?://[^\s'\"]+")


class CurlCookiesError(ValueError):
    """Команду curl не удалось разобрать."""


class CurlAuthError(CurlCookiesError):
    """В cookies нет auth=1 — пользователь не авторизован."""


@dataclass
class ParsedCurl:
    # repr=False: cookies и заголовки не должны случайно попасть в логи
    cookies: dict[str, str] = field(default_factory=dict, repr=False)
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def user_agent(self) -> str | None:
        return self.headers.get("user-agent")


def _normalize(text: str) -> str:
    """Убирает переносы строк с обратным слешем / каретом и лишние переводы строк."""
    text = text.strip()
    if not text:
        return ""

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # bash: "\\\n", Windows cmd: "^\n"
    text = re.sub(r"\\\n[ \t]*", " ", text)
    text = re.sub(r"\^\n[ \t]*", " ", text)
    # остальные переносы считаем разделителями аргументов
    text = re.sub(r"\n[ \t]*", " ", text)
    # cmd-экранирование кавычек
    text = text.replace('^"', '"').replace("^'", "'")
    return text.strip()


def parse_cookie_string(value: str) -> dict[str, str]:
    """Разбирает строку вида 'a=1; b=2' в словарь."""
    cookies: dict[str, str] = {}
    for part in value.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, raw_value = part.split("=", 1)
        name = name.strip()
        if not name:
            continue
        raw_value = raw_value.strip()
        if (
            len(raw_value) >= 2
            and raw_value[0] == raw_value[-1]
            and raw_value[0] in "\"'"
        ):
            raw_value = raw_value[1:-1]
        cookies[name] = raw_value
    return cookies


def _apply_header(
    header: str,
    cookies: dict[str, str],
    headers: dict[str, str],
) -> None:
    if ":" not in header:
        return
    name, value = header.split(":", 1)
    name = name.strip().lower()
    value = value.strip()
    if name == "cookie":
        cookies.update(parse_cookie_string(value))
    elif name in ALLOWED_HEADERS:
        headers[name] = value


def _parse_args(args: list[str]) -> tuple[dict[str, str], dict[str, str], str | None]:
    cookies: dict[str, str] = {}
    headers: dict[str, str] = {}
    url: str | None = None

    index = 0
    while index < len(args):
        arg = args[index]
        lower = arg.lower()

        if lower == "curl":
            index += 1
            continue

        if lower in ("-b", "--cookie") and index + 1 < len(args):
            cookies.update(parse_cookie_string(args[index + 1]))
            index += 2
            continue
        if lower.startswith("--cookie="):
            cookies.update(parse_cookie_string(arg.split("=", 1)[1]))
            index += 1
            continue

        if lower in ("-h", "--header") and index + 1 < len(args):
            _apply_header(args[index + 1], cookies, headers)
            index += 2
            continue
        if lower.startswith("--header="):
            _apply_header(arg.split("=", 1)[1], cookies, headers)
            index += 1
            continue

        if lower in ("-a", "--user-agent") and index + 1 < len(args):
            headers["user-agent"] = args[index + 1]
            index += 2
            continue
        if lower.startswith("--user-agent="):
            headers["user-agent"] = arg.split("=", 1)[1]
            index += 1
            continue

        if lower == "--url" and index + 1 < len(args):
            url = args[index + 1]
            index += 2
            continue
        if lower.startswith("--url="):
            url = arg.split("=", 1)[1]
            index += 1
            continue

        if not arg.startswith("-") and url is None and "://" in arg:
            url = arg

        index += 1

    return cookies, headers, url


def _regex_cookies(text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for pattern in (_COOKIE_ARG_RE, _COOKIE_HEADER_RE):
        match = pattern.search(text)
        if match:
            cookies.update(parse_cookie_string(match.group("value")))

    if not cookies:
        # Последний шанс при битых кавычках: всё после -b/--cookie до следующей опции
        match = re.search(
            r"(?:^|\s)(?:-b|--cookie)[\s=]+(?P<value>.+)$",
            text,
            re.DOTALL | re.IGNORECASE,
        )
        if match:
            value = match.group("value").strip().strip("'\"")
            value = re.split(r"\s+-{1,2}[A-Za-z]", value)[0]
            cookies.update(parse_cookie_string(value))

    return cookies


def _regex_user_agent(text: str) -> str | None:
    match = _USER_AGENT_RE.search(text)
    return match.group("value").strip() if match else None


def _regex_url(text: str) -> str | None:
    match = _URL_RE.search(text)
    return match.group(0) if match else None


def _filter_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        name: value
        for name, value in headers.items()
        if name.lower() in ALLOWED_HEADERS and value
    }


def parse_curl_command(text: str) -> ParsedCurl:
    """
    Разбирает curl-команду и возвращает cookies/заголовки без проверки авторизации.
    Бросает CurlCookiesError, если cookies не найдены.
    """
    normalized = _normalize(text or "")
    if not normalized:
        raise CurlCookiesError(CURL_COOKIES_EMPTY)

    args = None
    tokenize_error: ValueError | None = None
    try:
        args = shlex.split(normalized, posix=True)
    except ValueError as err:
        # Например, незакрытая кавычка. Ниже попробуем вытащить cookies регулярками.
        tokenize_error = err

    cookies: dict[str, str] = {}
    headers: dict[str, str] = {}
    url: str | None = None
    if args is not None:
        cookies, headers, url = _parse_args(args)

    if not cookies:
        # shlex мог не справиться с cmd-экранированием — пробуем регулярки
        cookies = _regex_cookies(normalized)
    if not cookies:
        if tokenize_error is not None:
            raise CurlCookiesError(
                CURL_COOKIES_PARSE_ERROR.format(err=tokenize_error)
            ) from tokenize_error
        raise CurlCookiesError(CURL_COOKIES_NOT_FOUND)

    if not url:
        url = _regex_url(normalized)

    if not headers.get("user-agent"):
        user_agent = _regex_user_agent(normalized)
        if user_agent:
            headers["user-agent"] = user_agent

    return ParsedCurl(cookies=cookies, url=url, headers=_filter_headers(headers))


def is_authorized(cookies: dict[str, str]) -> bool:
    """Avito ставит auth=1 в cookies только для авторизованной сессии."""
    return cookies.get("auth") == "1"


def parse_curl_cookies(text: str) -> ParsedCurl:
    """
    Разбирает curl и проверяет, что сессия авторизована (auth=1).
    Бросает CurlAuthError, если auth нет или он не равен 1.
    """
    parsed = parse_curl_command(text)
    if not is_authorized(parsed.cookies):
        raise CurlAuthError(CURL_COOKIES_NO_AUTH)
    return parsed


def save_own_cookies(
    parsed: ParsedCurl,
    storage_path: str | Path = DEFAULT_STORAGE_PATH,
) -> Path:
    """Атомарно сохраняет cookies в формате OwnCookiesProvider."""
    storage = Path(storage_path)
    storage.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "cookies": parsed.cookies,
        "user_agent": parsed.user_agent,
        "headers": _filter_headers(parsed.headers),
        "saved_at": time.time(),
        "cookie_count": len(parsed.cookies),
        "source": "curl",
    }

    tmp_path = storage.with_name(f".{storage.name}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, storage)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    # best-effort: файл с cookies не должен быть доступен всем пользователям
    try:
        os.chmod(storage, 0o600)
    except OSError:
        pass

    logger.info(f"Cookies из curl сохранены: {len(parsed.cookies)} шт. в {storage}")
    return storage
