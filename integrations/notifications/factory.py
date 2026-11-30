from dto import AvitoConfig
from integrations.notifications.base import Notifier
from integrations.notifications.composite import NullNotifier, CompositeNotifier
from integrations.notifications.telegram import TelegramNotifier
from integrations.notifications.vk import VKNotifier


def build_notifier(config: AvitoConfig) -> Notifier:
    notifiers = []

    if config.tg_token:
        # tg_chat_id может быть None, если в конфиге его нет
        for _chat_id in (config.tg_chat_id or []):
            notifiers.append(TelegramNotifier(bot_token=config.tg_token,
                                              chat_id=_chat_id,
                                              proxy=config.proxy_notifier,
                                              only_text=config.tg_only_text
                                              ))

    if config.vk_token:
        for _user_id in (config.vk_user_id or []):
            notifiers.append(VKNotifier(vk_token=config.vk_token, user_id=_user_id))

    if notifiers:
        return CompositeNotifier(notifiers)

    return NullNotifier()  # если уведомления вообще не нужны
