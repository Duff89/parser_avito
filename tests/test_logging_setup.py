from unittest.mock import patch

import parser_cls
from dto import AvitoConfig


def test_configure_logging_uses_config_and_is_idempotent(monkeypatch):
    monkeypatch.setattr(parser_cls, "_logging_configured", False)
    config = AvitoConfig(urls=[], log_retention_days=30, log_max_files=3)

    with patch("parser_cls.clean_old_logs") as clean, patch(
        "parser_cls.logger.remove"
    ) as remove, patch("parser_cls.logger.add") as add:
        parser_cls.configure_logging(config)
        parser_cls.configure_logging(config)

    clean.assert_called_once_with("logs", max_age_days=30, max_files=3)
    remove.assert_called_once_with()

    # Первый хендлер — stderr без diagnose, второй — файл с retention из конфига
    assert add.call_count == 2
    file_call = add.call_args_list[1]
    assert file_call.args[0] == "logs/app.log"
    assert file_call.kwargs["retention"] == "30 days"
    assert file_call.kwargs["compression"] == "zip"
    assert file_call.kwargs["diagnose"] is False


def test_configure_logging_does_not_fail_on_unwritable_dir(monkeypatch):
    monkeypatch.setattr(parser_cls, "_logging_configured", False)

    with patch("parser_cls.clean_old_logs", side_effect=OSError("no access")), patch(
        "parser_cls.logger.remove"
    ), patch("parser_cls.logger.add", side_effect=OSError("no access")):
        parser_cls.configure_logging(AvitoConfig(urls=[]))

    # Ошибки логирования не должны доходить до вызывающего кода
    assert parser_cls._logging_configured is False
