from loguru import logger

from hide_private_data import mask_sensitive_data
from models import Item
from .base import Notifier


class CompositeNotifier(Notifier):
    def __init__(self, notifiers: list[Notifier]):
        self.notifiers = notifiers

    def notify(self, ad: Item = None, message: str = None):
        for notifier in self.notifiers:
            try:
                notifier.notify(ad=ad, message=message)
            except Exception as e:
                # Без traceback: в локалах может быть токен бота
                logger.error(
                    f"Ошибка отправки уведомления через "
                    f"{notifier.__class__.__name__}: "
                    f"{type(e).__name__}: {mask_sensitive_data(str(e))}"
                )


class NullNotifier(Notifier):
    def notify(self, ad: Item = None, message: str = None):
        pass
