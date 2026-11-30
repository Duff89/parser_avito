"""
Проверка, что в config.toml нет непустых секретов.

Используется в CI перед сборкой релиза: config.toml попадает в exe и ZIP,
поэтому живые прокси/токены не должны утекать в публичный релиз.
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

# Ключи, значения которых являются секретами (доступ/деньги)
SECRET_KEYS = (
    "proxy_string",
    "proxy_change_url",
    "proxy_notifier",
    "cookies_api_key",
    "tg_token",
    "vk_token",
)


def find_filled_secrets(config_path: str | Path = "config.toml") -> list[str]:
    """Возвращает список секретных ключей секции [avito] с непустыми значениями."""
    data = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    section = data.get("avito", {})
    if not isinstance(section, dict):
        return []
    return [key for key in SECRET_KEYS if str(section.get(key) or "").strip()]


def _force_utf8_console() -> None:
    """
    На Windows-раннерах stdout по умолчанию в cp1252/cp866,
    и вывод русских сообщений падает с UnicodeEncodeError.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_console()

    args = argv if argv is not None else sys.argv[1:]
    path = args[0] if args else "config.toml"

    try:
        secrets = find_filled_secrets(path)
    except FileNotFoundError:
        print(f"::error::Не найден файл {path}")
        return 2
    except tomllib.TOMLDecodeError as err:
        print(f"::error::Не удалось разобрать {path}: {err}")
        return 2

    if secrets:
        print(
            "::error::В config.toml заполнены секреты: "
            + ", ".join(secrets)
            + ". Очистите их перед коммитом и релизом."
        )
        return 1

    print(f"{path}: непустых секретов нет")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
