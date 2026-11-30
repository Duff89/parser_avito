from io import BytesIO
from unittest.mock import patch

from load_config import load_avito_config


def test_load_config_ignores_obsolete_fields():
    config_data = BytesIO(
        b'[avito]\nurls = ["https://www.avito.ru/test"]\n'
        b'obsolete_option = "value"\n'
    )

    with patch("builtins.open", return_value=config_data):
        config = load_avito_config("config.toml")

    assert config.urls == ["https://www.avito.ru/test"]
    assert not hasattr(config, "obsolete_option")


def test_save_avito_config_is_atomic(tmp_path, monkeypatch):
    from load_config import save_avito_config

    monkeypatch.chdir(tmp_path)
    save_avito_config({"avito": {"urls": ["https://www.avito.ru/test"]}})

    assert (tmp_path / "config.toml").exists()
    assert not list(tmp_path.glob(".*.tmp"))
    assert load_avito_config("config.toml").urls == ["https://www.avito.ru/test"]
