import json
import random
import re
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from loguru import logger
from pydantic import ValidationError

from db_service import SQLiteDBHandler
from dto import AvitoConfig
from filters.ads_filter import AdsFilter
from hide_private_data import log_config
from integrations.notifications.factory import build_notifier
from load_config import load_avito_config
from models import ItemsResponse, Item
from parser.cookies.factory import build_cookies_provider
from parser.export.factory import build_result_storage
from parser.http.client import HttpClient
from parser.proxies.proxy_factory import build_proxy
from parser.url_converter import AvitoUrlConverter
from utils.parse_phone import ParsePhone
from utils.log_cleanup import clean_old_logs
from version import VERSION
from lang import SPFA_PROXY_REQUIRED

# Парсинг телефонов намеренно выключен: spfa пока не отдаёт эти данные как нужно.
# Когда сервис заработает — включить флаг и чекбокс в GUI.
PARSE_PHONE_ENABLED = False

_logging_configured = False


def configure_logging(config: AvitoConfig | None = None) -> None:
    """
    Настраивает файловые логи. Вызывается после загрузки конфига, а не при импорте:
    импорт модуля (тесты, тулинг) не должен создавать файлы и удалять старые логи.

    Повторные вызовы (например, при перезапуске парсера из GUI) ничего не делают,
    иначе loguru начнёт писать каждую строку несколько раз.
    """
    global _logging_configured
    if _logging_configured:
        return

    retention_days = getattr(config, "log_retention_days", 5) if config else 5
    max_files = getattr(config, "log_max_files", 10) if config else 10

    try:
        clean_old_logs("logs", max_age_days=retention_days, max_files=max_files)
    except Exception as err:
        logger.warning(f"Не удалось очистить старые логи: {err}")

    # Заменяем стандартный stderr-хендлер loguru: без diagnose/backtrace,
    # чтобы в трейсбеках не печатались локалы с токенами и cookies.
    try:
        logger.remove()
        logger.add(sys.stderr, level="DEBUG", diagnose=False, backtrace=False)
    except Exception as err:
        logger.warning(f"Не удалось настроить консольные логи: {err}")

    try:
        logger.add(
            "logs/app.log",
            rotation="5 MB",
            retention=f"{retention_days} days",
            compression="zip",
            level="DEBUG",
            # Не печатаем локалы в трейсбеках: там могут быть токены/cookies
            diagnose=False,
            backtrace=False,
        )
        _logging_configured = True
    except Exception as err:
        # Недоступный каталог логов не должен мешать парсингу
        logger.warning(f"Не удалось включить запись логов в файл: {err}")


class AvitoParse:
    def __init__(
            self,
            config: AvitoConfig,
            stop_event=None
    ):
        self.config = config
        configure_logging(self.config)

        self.proxy = build_proxy(self.config)
        self.cookies_provider = build_cookies_provider(config=config, proxy=self.proxy)
        self.db_handler = SQLiteDBHandler()
        self.notifier = build_notifier(config=config)
        self.result_storage = None
        self.url_converter = AvitoUrlConverter()
        self.stop_event = stop_event
        self.good_request_count = 0
        self.bad_request_count = 0
        self.http = HttpClient(
            proxy=self.proxy,
            cookies=self.cookies_provider,
            timeout=config.timeout,
            max_retries=self.config.max_count_of_retry,
            retry_delay=config.retry_delay,
            block_threshold=config.block_threshold,
            stop_event=stop_event,
        )
        self.ads_filter = AdsFilter(config=config, is_viewed_fn=self.is_viewed)
        log_config(config=self.config, version=VERSION)

    def fetch_data(self, url: str) -> str | None:
        if self.stop_event and self.stop_event.is_set():
            return None

        try:
            response = self.http.request("GET", url)
            self.good_request_count += 1
            return response.text

        except Exception as err:
            self.bad_request_count += 1
            logger.warning(f"Ошибка при запросе {url}: {err}")
            return None

    @staticmethod
    def _api_url_for_page(api_url: str, page: int) -> str:
        parts = urlsplit(api_url)
        query = parse_qsl(parts.query, keep_blank_values=True)
        # Убираем возможный старый номер страницы и ставим канонический `page`:
        # именно его ожидает API Avito.
        query = [(key, value) for key, value in query if key not in {"p", "page"}]
        query.append(("page", str(page)))
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )

    def fetch_api_data(self, api_url: str, page: int) -> dict | None:
        if self.stop_event and self.stop_event.is_set():
            return None

        page_url = self._api_url_for_page(api_url, page)
        try:
            response = self.http.request("GET", page_url)
            self.good_request_count += 1
            return response.json()
        except Exception as err:
            self.bad_request_count += 1
            logger.warning(f"Ошибка при запросе API {page_url}: {err}")
            return None

    @staticmethod
    def _extract_api_catalog(payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {}

        result = payload.get("result")
        candidates = [
            payload.get("catalog"),
            result.get("catalog") if isinstance(result, dict) else None,
            result,
            payload,
        ]
        return next(
            (
                candidate
                for candidate in candidates
                if isinstance(candidate, dict)
                and isinstance(candidate.get("items"), list)
            ),
            {},
        )
    def parse(self):
        if not self.config.one_file_for_link:
            self.result_storage = build_result_storage(config=self.config)

        api_urls = {}
        for source_url in self.config.urls:
            if self.stop_event and self.stop_event.is_set():
                return
            try:
                api_urls[source_url] = self.url_converter.convert(source_url)
            except Exception as err:
                logger.error(
                    f"Не удалось преобразовать ссылку Avito в API URL "
                    f"{source_url}: {err}"
                )

        for link_index, source_url in enumerate(self.config.urls):
            api_url = api_urls.get(source_url)
            if not api_url:
                continue

            if self.config.one_file_for_link:
                self.result_storage = build_result_storage(
                    config=self.config,
                    link_index=link_index,
                )

            ads_in_link = []
            for page in range(1, self.config.count + 1):
                logger.info(f"page={page}")
                if self.stop_event and self.stop_event.is_set():
                    return

                json_data = self.fetch_api_data(api_url=api_url, page=page)
                if not json_data:
                    logger.warning(
                        f"Не удалось получить данные API для {source_url}, "
                        f"повтор через {self.config.pause_between_links} сек."
                    )
                    time.sleep(self.config.pause_between_links)
                    continue

                catalog = self._extract_api_catalog(json_data)
                try:
                    ads_models = ItemsResponse(**catalog)
                except ValidationError as err:
                    logger.error(
                        f"При валидации объявлений произошла ошибка: {err}"
                    )
                    continue

                ads = self._clean_null_ads(ads=ads_models.items)
                logger.info(f"Объявлений перед фильтрацией {len(ads)}")
                ads = self._add_seller_to_ads(ads=ads)
                ads = self._add_promotion_to_ads(ads=ads)

                if not ads:
                    logger.info(
                        "Объявления закончились, завершаю работу с данной ссылкой"
                    )
                    break

                filtered_ads = self.filter_ads(ads=ads)
                self.notifier.notify_many(ads=filtered_ads)
                filtered_ads = self.parse_views(ads=filtered_ads)
                filtered_ads = self.parse_description(ads=filtered_ads)
                filtered_ads = self.parse_params(ads=filtered_ads)
                filtered_ads = self.parse_phone(ads=filtered_ads)

                if filtered_ads:
                    logger.info(f"Сохраняю {len(filtered_ads)} объявлений")
                    self.result_storage.save(filtered_ads)
                    self.__save_viewed(ads=filtered_ads)
                    ads_in_link.extend(filtered_ads)

                logger.info(f"Пауза {self.config.pause_between_links} сек.")
                time.sleep(self.config.pause_between_links)

            if ads_in_link:
                logger.info(
                    f"Всего сохранено по ссылке: {len(ads_in_link)} объявлений"
                )
            else:
                logger.info("Сохранять нечего")

        logger.info(
            f"Хорошие запросы: {self.good_request_count}шт, "
            f"плохие: {self.bad_request_count}шт"
        )

        if self.config.one_time_start:
            self.notifier.notify(
                message="Парсинг Авито завершён. Все ссылки обработаны"
            )

    @staticmethod
    def _clean_null_ads(ads: list[Item]) -> list[Item]:
        """
        Оставляем только объявления с положительным числовым id.

        id приходит из API как int | dict | None. Нечисловой id нельзя положить
        в SQLite (падает весь запрос), поэтому такие объявления отбрасываем сразу,
        а не на середине страницы.
        """
        cleaned = []
        for ad in ads:
            if isinstance(ad.id, int) and not isinstance(ad.id, bool) and ad.id > 0:
                cleaned.append(ad)
            elif ad.id:
                logger.warning(f"Пропускаю объявление с некорректным ID: {ad.id!r}")
        return cleaned

    def filter_ads(self, ads: list[Item]) -> list[Item]:
        return self.ads_filter.apply(ads)

    def _add_seller_to_ads(self, ads: list[Item]) -> list[Item]:
        for ad in ads:
            if seller_id := self._extract_seller_slug(data=ad):
                ad.sellerId = seller_id
        return ads

    @staticmethod
    def _add_promotion_to_ads(ads: list[Item]) -> list[Item]:
        for ad in ads:
            steps = (ad.iva or {}).get("DateInfoStep") if isinstance(ad.iva, dict) else []
            ad.isPromotion = any(
                isinstance(v, dict) and v.get("title") == "Продвинуто"
                for step in (steps or [])
                for v in (
                    (getattr(step, "payload", None) or (step.get("payload") if isinstance(step, dict) else None) or {}).get("vas")
                    or []
                )
            )
        return ads

    @staticmethod
    def _extract_item_details(payload: dict) -> tuple[str | None, int | None, int | None]:
        def nested_dict(value, *keys):
            for key in keys:
                if not isinstance(value, dict):
                    return {}
                value = value.get(key)
            return value if isinstance(value, dict) else {}

        mobile = nested_dict(payload, "success", "mobile")
        mobile_views = nested_dict(mobile, "stats", "views")
        card_params = nested_dict(
            payload, "success", "view", "scenario", "beduin", "main", "params"
        )
        card_views = nested_dict(card_params, "metaDataAndStats", "views")

        def count(value):
            if isinstance(value, bool):
                return None
            if isinstance(value, int):
                return value
            if isinstance(value, float):
                return int(value)
            if isinstance(value, str):
                # Только ASCII-цифры: "²".isdigit() == True, но int("²") падает
                digits = "".join(char for char in value if "0" <= char <= "9")
                return int(digits) if digits else None
            return None

        total = count(mobile_views.get("total"))
        today = count(mobile_views.get("today"))
        if total is None:
            total = count(card_views.get("total"))
        if today is None:
            # Явные проверки на None: 0 просмотров — валидное значение, не "нет данных"
            today_raw = card_views.get("today")
            if today_raw is None:
                today_raw = card_views.get("todayViews")
            if today_raw is None:
                today_raw = card_views.get("today_views")
            today = count(today_raw)

        description = mobile.get("description")
        description = description.strip() if isinstance(description, str) else None
        if not description:
            segments = nested_dict(card_params, "description").get("segments")
            if isinstance(segments, list):
                description = "".join(
                    segment["text"]
                    for segment in segments
                    if isinstance(segment, dict)
                    and isinstance(segment.get("text"), str)
                )
                description = description.replace("\u2028", "\n").strip() or None

        return description or None, total, today

    @staticmethod
    def _extract_params(payload: dict) -> dict[str, str] | None:
        """
        Извлечение характеристик объявления («О помещении», параметры товара).
        Поддерживает сценарии Beduin (mobile API scenario) и mobile.params.
        """
        if not isinstance(payload, dict):
            return None

        def nested_dict(value, *keys):
            for key in keys:
                if not isinstance(value, dict):
                    return {}
                value = value.get(key)
            return value if isinstance(value, dict) else {}

        params_dict: dict[str, str] = {}

        # 1. Beduin scenario: success.view.scenario.beduin.main.params
        card_params = nested_dict(
            payload, "success", "view", "scenario", "beduin", "main", "params"
        )
        if isinstance(card_params, dict):
            for widget_key, widget_data in card_params.items():
                if isinstance(widget_data, dict):
                    items = widget_data.get("items")
                    if isinstance(items, list):
                        for item in items:
                            if isinstance(item, dict):
                                title = item.get("title") or item.get("name") or item.get("label")
                                desc = item.get("description") or item.get("value") or item.get("text")
                                if isinstance(title, str) and title.strip():
                                    if isinstance(desc, (str, int, float)) and str(desc).strip():
                                        params_dict[title.strip()] = str(desc).strip()

        # 2. Mobile API: success.mobile.params / parameters / properties
        mobile = nested_dict(payload, "success", "mobile")
        for container in (mobile.get("params"), mobile.get("parameters"), mobile.get("properties")):
            if isinstance(container, list):
                for item in container:
                    if isinstance(item, dict):
                        title = item.get("title") or item.get("name") or item.get("label")
                        desc = item.get("description") or item.get("value") or item.get("text")
                        if isinstance(title, str) and title.strip():
                            if isinstance(desc, (str, int, float)) and str(desc).strip():
                                params_dict[title.strip()] = str(desc).strip()
            elif isinstance(container, dict):
                for k, v in container.items():
                    if isinstance(k, str) and k.strip() and isinstance(v, (str, int, float)) and str(v).strip():
                        params_dict[k.strip()] = str(v).strip()

        return params_dict if params_dict else None

    def _fallback_from_html(
        self, ad: Item
    ) -> tuple[str | None, int | None, int | None]:
        """
        Резервный путь, если карточка через mobile API недоступна:
        берём полное описание и просмотры со страницы объявления.
        """
        if not ad.urlPath:
            return None, None, None

        url = f"https://www.avito.ru/{str(ad.urlPath).lstrip('/')}"
        try:
            html = self.fetch_data(url)
            if not html:
                return None, None, None
            total_views, today_views = self._extract_views(html)
            description = self._extract_description(html)
            if not ad.sellerName:
                seller_name = self._extract_seller_name(html)
                if seller_name:
                    ad.sellerName = seller_name
            return description, total_views, today_views
        except Exception as err:
            logger.warning(f"Не удалось получить данные со страницы {url}: {err}")
            return None, None, None

    def _enrich_ads(
        self, ads: list[Item], *, views: bool, description: bool, params: bool = False
    ) -> list[Item]:
        total_ads = len(ads)
        for index, ad in enumerate(ads, start=1):
            if self.stop_event and self.stop_event.is_set():
                break
            if not isinstance(ad.id, int) or isinstance(ad.id, bool):
                logger.warning(f"Пропускаю объявление без числового ID: {ad.id}")
                continue

            payload = None
            card_failed = False
            try:
                payload = self.http.fetch_item_data(ad.id)
                if payload is not None:
                    self.good_request_count += 1
            except Exception as err:
                card_failed = True
                self.bad_request_count += 1
                logger.warning(f"Ошибка при запросе карточки {ad.id}: {err}")

            full_description, total_views, today_views = None, None, None
            if payload is not None:
                try:
                    full_description, total_views, today_views = (
                        self._extract_item_details(payload)
                    )
                except Exception as err:
                    logger.warning(f"Ошибка при разборе карточки {ad.id}: {err}")

            # Карточка недоступна (блокировка, сеть, битый JSON) — пробуем HTML.
            # Если API явно ответил 404/410, объявление удалено: страницу не трогаем.
            if card_failed or (payload is not None and (
                (description and not full_description)
                or (views and total_views is None and today_views is None)
            )):
                fb_description, fb_total, fb_today = self._fallback_from_html(ad)
                full_description = full_description or fb_description
                if total_views is None:
                    total_views = fb_total
                if today_views is None:
                    today_views = fb_today

            if payload is not None and (
                params or getattr(self.config, "parse_params", False)
            ):
                item_params = self._extract_params(payload)
                if item_params:
                    ad.params = item_params

            if views:
                ad.total_views = total_views
                ad.today_views = today_views
                logger.info(
                    f"id {ad.id} ({index}/{total_ads}) - "
                    f"{total_views if total_views is not None else 'нет данных'} просмотров всего, "
                    f"{today_views if today_views is not None else 'нет данных'} сегодня"
                )
            if description and full_description:
                ad.description = full_description

            time.sleep(random.uniform(0.1, 0.9))
        return ads

    def parse_views(self, ads: list[Item]) -> list[Item]:
        if not self.config.parse_views:
            return ads

        logger.info("Начинаю парсинг просмотров")
        return self._enrich_ads(
            ads,
            views=True,
            description=getattr(self.config, "parse_description", False),
            params=getattr(self.config, "parse_params", False),
        )

    def parse_description(self, ads: list[Item]) -> list[Item]:
        if not getattr(self.config, "parse_description", False) or self.config.parse_views:
            return ads

        logger.info("Начинаю парсинг полного описания")
        return self._enrich_ads(
            ads,
            views=False,
            description=True,
            params=getattr(self.config, "parse_params", False),
        )

    def parse_params(self, ads: list[Item]) -> list[Item]:
        if not getattr(self.config, "parse_params", False):
            return ads
        if self.config.parse_views or getattr(self.config, "parse_description", False):
            return ads

        logger.info("Начинаю парсинг характеристик объявлений")
        return self._enrich_ads(ads, views=False, description=False, params=True)

    def parse_phone(self, ads: list[Item]) -> list[Item]:
        # Парсинг телефонов пока не включаем: spfa не отдаёт эти данные.
        if not PARSE_PHONE_ENABLED or not self.config.parse_phone:
            return ads

        try:
            return ParsePhone(ads=ads, config=self.config).parse_phones()
        except Exception as err:
            logger.warning(f"Ошибка при парсинге телефонов: {err}")
            return ads

    @staticmethod
    def _extract_views(html: str) -> tuple:
        soup = BeautifulSoup(html, "html.parser")

        def extract_digits(element):
            return int(''.join(filter(str.isdigit, element.get_text()))) if element else None

        total = extract_digits(soup.select_one('[data-marker="item-view/total-views"]'))
        today = extract_digits(soup.select_one('[data-marker="item-view/today-views"]'))

        return total, today

    @staticmethod
    def _extract_description(html: str) -> str | None:
        """Извлекает полный текст описания объявления со страницы Avito (Issue #305)."""
        soup = BeautifulSoup(html, "html.parser")

        # 1. Поиск по data-marker (основной маркер Avito для описания)
        desc_el = soup.select_one('[data-marker="item-description/text"]')
        if desc_el:
            text = desc_el.get_text(separator="\n", strip=True)
            if text:
                return text

        # 2. Поиск по микроразметке Schema.org
        desc_meta = soup.select_one('[itemprop="description"]')
        if desc_meta:
            text = desc_meta.get_text(separator="\n", strip=True)
            if text:
                return text

        # 3. Поиск в JSON-состоянии страницы
        try:
            import html as html_lib
            for script in soup.select('script[type="mime/invalid"][data-mfe-state="true"]'):
                if 'sandbox' not in script.text:
                    data = json.loads(html_lib.unescape(script.text))
                    item_data = data.get('loaderData', {}).get("data", {}).get("item", {})
                    if desc := item_data.get("description"):
                        return desc.strip()
        except Exception:
            pass

        return None

    @staticmethod
    def _extract_seller_slug(data):
        """Извлекает идентификатор/slug продавца из объекта объявления (бренды или профиль пользователя)."""
        user_logo = getattr(data, "userLogo", None)
        if user_logo and getattr(user_logo, "link", None):
            match = re.search(r"/(?:brands|user)/([^/?#'\"\s]+)", str(user_logo.link))
            if match:
                return match.group(1).rstrip("/")

        match = re.search(r"/(?:brands|user)/([a-zA-Z0-9_\-]+)", str(data))
        if match:
            return match.group(1)

        return None

    @staticmethod
    def _extract_seller_name(html: str) -> str | None:
        """Извлекает имя продавца со страницы объявления (Issue #333)."""
        soup = BeautifulSoup(html, "html.parser")
        for marker in ['[data-marker="seller-info/name"]', '[data-marker="seller-link/link"]', '[data-marker="seller-info/label"]']:
            el = soup.select_one(marker)
            if el and el.get_text(strip=True):
                return el.get_text(strip=True)

        try:
            import html as html_lib
            for script in soup.select('script[type="mime/invalid"][data-mfe-state="true"]'):
                if 'sandbox' not in script.text:
                    data = json.loads(html_lib.unescape(script.text))
                    item_data = data.get('loaderData', {}).get("data", {}).get("item", {})
                    seller = item_data.get("seller", {})
                    if name := seller.get("name"):
                        return name.strip()
        except Exception:
            pass

        return None

    def is_viewed(self, ad: Item) -> bool:
        """Проверяет, смотрели мы это или нет. Если цена изменилась, фиксирует старую цену (Issue #214)."""
        price = (
            ad.priceDetailed.value
            if (ad.priceDetailed and getattr(ad.priceDetailed, "value", None) is not None)
            else 0
        )
        if hasattr(self.db_handler, "get_record_price"):
            saved_price = self.db_handler.get_record_price(ad.id)
            if isinstance(saved_price, int):
                if saved_price != price:
                    ad.old_price = saved_price
                    return False
                return True
        return self.db_handler.record_exists(record_id=ad.id, price=price)

    def __save_viewed(self, ads: list[Item]) -> None:
        """Сохраняет просмотренные объявления"""
        try:
            self.db_handler.add_record_from_page(ads=ads)
        except Exception as err:
            logger.info(f"При сохранении в БД ошибка {err}")


if __name__ == "__main__":
    try:
        config = load_avito_config("config.toml")
    except Exception as err:
        logger.error(f"Ошибка загрузки конфига: {err}")
        exit(1)

    if config.use_bypass_api and not (config.proxy_string or "").strip():
        logger.critical(f"SPFA не будет работать без прокси. {SPFA_PROXY_REQUIRED}")
        exit(1)

    if config.use_bypass_api and not config.proxy_change_url:
        logger.warning(
            "SPFA запущен с серверным (статическим) прокси. Если будет много ошибок - установить большие "
            "pause_between_links и pause_general, чтобы снизить риск блокировок."
        )

    while True:
        try:
            parser = AvitoParse(config)
            parser.parse()
            if config.one_time_start:
                logger.info("Парсинг завершен т.к. включён one_time_start в настройках")
                break
            logger.info(f"Парсинг завершен. Пауза {config.pause_general} сек")
            time.sleep(config.pause_general)
        except Exception as err:
            logger.exception(err)
            logger.error(f"Произошла ошибка {err}. Будет повторный запуск через 30 сек.")
            time.sleep(30)
