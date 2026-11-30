from hide_private_data import mask_sensitive_data


def test_proxy_password_with_special_chars_is_masked():
    text = "AvitoConfig(proxy_string='user:p@ss!word%42@example.com:8080')"

    masked = mask_sensitive_data(text)

    assert "p@ss!word" not in masked
    assert "user:***@example.com:8080" in masked


def test_simple_proxy_is_masked():
    masked = mask_sensitive_data("proxy_string='user:secret@host.example:8080'")

    assert "secret" not in masked
    assert "host.example:8080" in masked


def test_telegram_token_in_url_is_masked():
    text = (
        "429 Client Error for url: "
        "https://api.telegram.org/bot123456789:AAH_secret-token_123/sendMessage"
    )

    masked = mask_sensitive_data(text)

    assert "AAH_secret-token_123" not in masked
    assert "bot123456789:***" in masked


def test_proxy_change_key_is_masked():
    fake_key = "deadbeef" * 4
    text = (
        "https://changeip.example.com/"
        f"?proxy_key={fake_key}&format=json"
    )

    masked = mask_sensitive_data(text)

    assert fake_key not in masked
    assert "proxy_key=***" in masked


def test_spfa_api_key_is_masked():
    fake_key = "sk_" + "live_FAKEKEY1234567890"
    masked = mask_sensitive_data(f"cookies_api_key='{fake_key}'")

    assert fake_key not in masked


def test_plain_text_is_unchanged():
    text = "Парсинг завершён, объявлений: 10"

    assert mask_sensitive_data(text) == text
