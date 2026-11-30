"""
Подбор профиля impersonate для curl_cffi по User-Agent.

Нужен, когда cookies получены от конкретного браузера (например, вставлены
через curl): TLS-отпечаток и заголовки должны принадлежать одному браузеру.
"""
from __future__ import annotations


def guess_impersonate(user_agent: str | None) -> str:
    """
    Возвращает имя профиля curl_cffi, ближайшего к браузеру из User-Agent.

    Заголовки (UA, sec-ch-ua, Accept-Language) не задаём вручную — их отдаёт
    сам curl_cffi для выбранного профиля, иначе получается смесь разных браузеров.
    """
    ua = (user_agent or "").strip().lower()
    if not ua:
        return "chrome"

    # Edge содержит и Chrome, и Safari — проверяем раньше
    if "edg/" in ua:
        return "edge"

    if "firefox/" in ua:
        return "firefox"

    if "android" in ua and "chrome/" in ua:
        return "chrome131_android"

    if "chrome/" in ua or "chromium/" in ua:
        return "chrome"

    if "safari/" in ua:
        return "safari"

    return "chrome"
