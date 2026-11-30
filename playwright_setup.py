import asyncio
import os
import subprocess
import sys

from loguru import logger


def get_browsers_dir() -> str:
    """
    Возвращает каталог, в котором Playwright хранит браузеры для текущей ОС.
    """
    custom_dir = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom_dir:
        return custom_dir

    if sys.platform == "win32":
        # В Windows Playwright использует %LOCALAPPDATA%, а не жёстко ~/AppData/Local
        base = os.environ.get("LOCALAPPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Local"
        )
        return os.path.join(base, "ms-playwright")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Caches", "ms-playwright")
    return os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")


def _playwright_cli_prefix() -> list[str]:
    """
    Команда запуска CLI Playwright.

    В PyInstaller-сборке sys.executable — это сам AvitoParser.exe, поэтому
    `[sys.executable, "-m", "playwright", ...]` перезапускает парсер в новом окне.
    В frozen-режиме используем встроенный Node.js-драйвер Playwright.
    """
    if getattr(sys, "frozen", False):
        from playwright._impl._driver import compute_driver_executable

        driver = compute_driver_executable()
        return list(driver) if isinstance(driver, (tuple, list)) else [driver]

    return [sys.executable, "-m", "playwright"]


def _run_playwright(
    args: list[str],
    *,
    check: bool = False,
    timeout: int = 120,
) -> subprocess.CompletedProcess:
    cmd = [*_playwright_cli_prefix(), *args]
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "check": check,
        "timeout": timeout,
    }
    if getattr(sys, "frozen", False):
        from playwright._impl._driver import get_driver_env

        kwargs["env"] = get_driver_env()
        if sys.platform == "win32":
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if no_window:
                kwargs["creationflags"] = no_window
    return subprocess.run(cmd, **kwargs)


def _expected_browser_locations(browser: str) -> list[str]:
    """
    Спрашиваем у Playwright, куда он установит браузер нужной ревизии.

    `playwright install --dry-run` ничего не скачивает и не использует sync API,
    поэтому проверку безопасно вызывать изнутри запущенного asyncio-цикла
    (в отличие от `sync_playwright()`, который в этом случае падает).
    В frozen-режиме dry-run идёт через Node-драйвер, а не через exe.
    """
    result = _run_playwright(["install", "--dry-run", browser])

    locations: list[str] = []
    matches_browser = False
    for line in (result.stdout or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("browser:"):
            name = stripped[len("browser:"):].strip().split(" ", 1)[0]
            matches_browser = name == browser
        elif matches_browser and stripped.startswith("Install location:"):
            location = stripped.split(":", 1)[1].strip()
            if location:
                locations.append(location)
            matches_browser = False
    return locations


def _is_installed(location: str) -> bool:
    marker = os.path.join(location, "INSTALLATION_COMPLETE")
    return os.path.exists(marker) or os.path.isdir(location)


def _browser_installed(browser: str) -> bool:
    """
    Проверяет, установлен ли браузер именно той ревизии,
    которую ожидает текущая версия Playwright.
    """
    try:
        locations = _expected_browser_locations(browser)
    except Exception as err:
        logger.debug(f"Не удалось проверить наличие браузера {browser}: {err}")
        return False

    if not locations:
        return False
    return all(_is_installed(location) for location in locations)


def ensure_playwright_installed(browser: str = "chromium") -> None:
    """
    Проверяет наличие браузеров Playwright нужной ревизии и
    переопределяет путь для exe-сборки. Устанавливает их при необходимости.
    """
    try:
        # Для exe-сборки под Windows путь нужно задать явно.
        # Пользовательский PLAYWRIGHT_BROWSERS_PATH сохраняется.
        if sys.platform == "win32":
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = get_browsers_dir()

        if _browser_installed(browser):
            logger.debug("Playwright уже установлен, хорошо")
            return

        logger.info(f"Playwright не найден. Устанавливаю {browser}...")
        _run_playwright(["install", browser], check=True, timeout=3600)
        logger.info(f"Playwright браузер {browser} успешно установлен.")

    except Exception as e:
        logger.warning(f"Ошибка при установке\\проверке Playwright: {e}")


async def ensure_playwright_installed_async(browser: str = "chromium") -> None:
    """
    То же, что `ensure_playwright_installed`, но не блокирует event loop:
    проверка и установка выполняются в отдельном потоке.
    """
    await asyncio.to_thread(ensure_playwright_installed, browser)
