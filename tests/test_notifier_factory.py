from dto import AvitoConfig
from integrations.notifications.composite import CompositeNotifier, NullNotifier
from integrations.notifications.factory import build_notifier


def test_tg_token_without_chat_ids_does_not_crash():
    config = AvitoConfig(urls=[], tg_token="123:token")

    notifier = build_notifier(config)

    assert isinstance(notifier, NullNotifier)


def test_vk_token_without_user_ids_does_not_crash():
    config = AvitoConfig(urls=[], vk_token="token")

    notifier = build_notifier(config)

    assert isinstance(notifier, NullNotifier)


def test_tg_token_with_chat_id_builds_composite():
    config = AvitoConfig(urls=[], tg_token="123:token", tg_chat_id=["1", "2"])

    notifier = build_notifier(config)

    assert isinstance(notifier, CompositeNotifier)
    assert len(notifier.notifiers) == 2


def test_vk_token_with_user_id_builds_composite():
    config = AvitoConfig(urls=[], vk_token="token", vk_user_id=["42"])

    notifier = build_notifier(config)

    assert isinstance(notifier, CompositeNotifier)
    assert len(notifier.notifiers) == 1
