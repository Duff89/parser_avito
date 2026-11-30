import os
import subprocess
import sys
from pathlib import Path

from utils.check_secrets import find_filled_secrets, main


def _write(tmp_path, text: str):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _run_cli(tmp_path, config_text: str) -> subprocess.CompletedProcess:
    """Запускает скрипт как в CI, с не-UTF8 консолью (как на Windows-раннере)."""
    config = tmp_path / "config.toml"
    config.write_text(config_text, encoding="utf-8")
    repo_root = Path(__file__).resolve().parents[1]

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1251"
    env["PYTHONPATH"] = str(repo_root)

    return subprocess.run(
        [sys.executable, "-m", "utils.check_secrets", str(config)],
        cwd=repo_root,
        env=env,
        capture_output=True,
    )


def test_cli_works_with_windows_codepage(tmp_path):
    result = _run_cli(tmp_path, '[avito]\nproxy_string = ""\n')

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert b"UnicodeEncodeError" not in result.stderr


def test_cli_error_path_works_with_windows_codepage(tmp_path):
    result = _run_cli(tmp_path, '[avito]\nproxy_string = "user:pass@host:1"\n')

    assert result.returncode == 1
    assert b"Traceback" not in result.stderr
    assert b"UnicodeEncodeError" not in result.stderr


def test_empty_secrets_pass(tmp_path):
    path = _write(
        tmp_path,
        '[avito]\nproxy_string = ""\ncookies_api_key = ""\ntg_token = ""\n',
    )

    assert find_filled_secrets(path) == []
    assert main([str(path)]) == 0


def test_filled_secrets_are_reported(tmp_path):
    path = _write(
        tmp_path,
        '[avito]\nproxy_string = "user:pass@host:1"\ncookies_api_key = "sk-test"\n',
    )

    assert find_filled_secrets(path) == ["proxy_string", "cookies_api_key"]
    assert main([str(path)]) == 1


def test_single_quotes_and_proxy_notifier(tmp_path):
    path = _write(
        tmp_path,
        "[avito]\n"
        "proxy_change_url = 'https://changeip/?proxy_key=abc'\n"
        "proxy_notifier = 'user:pass@host:2'\n",
    )

    assert find_filled_secrets(path) == ["proxy_change_url", "proxy_notifier"]


def test_whitespace_only_value_is_not_a_secret(tmp_path):
    path = _write(tmp_path, '[avito]\nproxy_string = "   "\n')

    assert find_filled_secrets(path) == []


def test_missing_file_returns_error(tmp_path):
    assert main([str(tmp_path / "missing.toml")]) == 2


def test_broken_toml_returns_error(tmp_path):
    path = _write(tmp_path, "[avito\nproxy_string = 1")

    assert main([str(path)]) == 2
