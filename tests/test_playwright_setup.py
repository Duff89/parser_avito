import asyncio
import subprocess
import sys
from unittest.mock import MagicMock, patch

import playwright_setup
from playwright_setup import (
    _browser_installed,
    _expected_browser_locations,
    ensure_playwright_installed,
    ensure_playwright_installed_async,
    get_browsers_dir,
)


DRY_RUN_OUTPUT = """browser: chromium version 136.0.7103.25
  Install location:    /opt/ms-playwright/chromium-1169
  Download url:        https://example.test/chromium.zip

browser: ffmpeg
  Install location:    /opt/ms-playwright/ffmpeg-1011
  Download url:        https://example.test/ffmpeg.zip

browser: chromium-headless-shell version 136.0.7103.25
  Install location:    /opt/ms-playwright/chromium_headless_shell-1169
  Download url:        https://example.test/shell.zip
"""


def _completed(stdout=DRY_RUN_OUTPUT, returncode=0):
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=""
    )


def test_get_browsers_dir_custom_env(monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "custom/browser/path")
    assert get_browsers_dir() == "custom/browser/path"


def test_get_browsers_dir_default(monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    path = get_browsers_dir()
    assert "ms-playwright" in path


def test_expected_locations_takes_only_requested_browser():
    with patch("playwright_setup.subprocess.run", return_value=_completed()):
        locations = _expected_browser_locations("chromium")

    assert locations == ["/opt/ms-playwright/chromium-1169"]


def test_browser_installed_checks_revision_marker(tmp_path):
    location = tmp_path / "chromium-1169"
    location.mkdir()
    (location / "INSTALLATION_COMPLETE").write_text("")
    output = f"browser: chromium version 136\n  Install location:    {location}\n"

    with patch(
        "playwright_setup.subprocess.run", return_value=_completed(output)
    ):
        assert _browser_installed("chromium") is True


def test_browser_installed_false_for_other_revision(tmp_path):
    output = (
        "browser: chromium version 136\n"
        f"  Install location:    {tmp_path / 'chromium-999'}\n"
    )

    with patch(
        "playwright_setup.subprocess.run", return_value=_completed(output)
    ):
        assert _browser_installed("chromium") is False


def test_browser_check_works_inside_running_event_loop(tmp_path):
    """
    Раньше проверка использовала sync_playwright() и внутри asyncio-цикла
    всегда возвращала False, из-за чего браузер ставился при каждом логине.
    """
    location = tmp_path / "chromium-1169"
    location.mkdir()
    output = f"browser: chromium version 136\n  Install location:    {location}\n"

    async def main():
        return _browser_installed("chromium")

    with patch(
        "playwright_setup.subprocess.run", return_value=_completed(output)
    ):
        assert asyncio.run(main()) is True


def test_ensure_installs_only_when_browser_missing(tmp_path):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if "--dry-run" in cmd:
            missing = (
                "browser: chromium version 136\n"
                f"  Install location:    {tmp_path / 'chromium-1169'}\n"
            )
            return _completed(missing)
        return _completed("installed")

    with patch("playwright_setup.subprocess.run", side_effect=fake_run):
        ensure_playwright_installed("chromium")

    assert any("install" in cmd and "--dry-run" not in cmd for cmd in calls)


def test_ensure_skips_install_when_marker_exists(tmp_path):
    location = tmp_path / "chromium-1169"
    location.mkdir()
    (location / "INSTALLATION_COMPLETE").write_text("")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        output = f"browser: chromium version 136\n  Install location:    {location}\n"
        return _completed(output)

    with patch("playwright_setup.subprocess.run", side_effect=fake_run):
        ensure_playwright_installed("chromium")

    assert all("--dry-run" in cmd for cmd in calls)


def test_ensure_playwright_installed_when_already_installed():
    with patch("playwright_setup._browser_installed", return_value=True), patch(
        "playwright_setup.subprocess.run"
    ) as mock_run:
        ensure_playwright_installed("chromium")
        mock_run.assert_not_called()


def _frozen_driver_modules():
    mock_driver = MagicMock()
    mock_driver.compute_driver_executable.return_value = ("node.exe", "cli.js")
    mock_driver.get_driver_env.return_value = {"PLAYWRIGHT_BROWSERS_PATH": "/tmp/pw"}
    modules = {
        "playwright": MagicMock(),
        "playwright._impl": MagicMock(),
        "playwright._impl._driver": mock_driver,
    }
    return mock_driver, modules


def test_frozen_install_uses_playwright_driver(monkeypatch):
    """В exe нельзя запускать [sys.executable, '-m', 'playwright']: это перезапуск парсера."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "AvitoParser.exe", raising=False)
    mock_driver, modules = _frozen_driver_modules()
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        return _completed("installed")

    with patch.dict(sys.modules, modules), patch(
        "playwright_setup._browser_installed", return_value=False
    ), patch("playwright_setup.subprocess.run", side_effect=fake_run):
        ensure_playwright_installed("chromium")

    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd == ["node.exe", "cli.js", "install", "chromium"]
    assert "AvitoParser.exe" not in cmd
    assert kwargs["env"] == {"PLAYWRIGHT_BROWSERS_PATH": "/tmp/pw"}


def test_frozen_install_accepts_single_driver_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "AvitoParser.exe", raising=False)
    mock_driver, modules = _frozen_driver_modules()
    mock_driver.compute_driver_executable.return_value = "playwright.cmd"
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return _completed("installed")

    with patch.dict(sys.modules, modules), patch(
        "playwright_setup._browser_installed", return_value=False
    ), patch("playwright_setup.subprocess.run", side_effect=fake_run):
        ensure_playwright_installed("chromium")

    assert calls[0] == ["playwright.cmd", "install", "chromium"]


def test_non_frozen_install_uses_sys_executable(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\python\python.exe", raising=False)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return _completed("installed")

    with patch("playwright_setup._browser_installed", return_value=False), patch(
        "playwright_setup.subprocess.run", side_effect=fake_run
    ):
        ensure_playwright_installed("chromium")

    assert calls == [[r"C:\python\python.exe", "-m", "playwright", "install", "chromium"]]


def test_async_wrapper_runs_check_in_thread():
    with patch("playwright_setup.ensure_playwright_installed") as ensure:
        asyncio.run(ensure_playwright_installed_async("chromium"))

    ensure.assert_called_once_with("chromium")
