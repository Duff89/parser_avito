import json
import time
from pathlib import Path

import requests
from loguru import logger

from parser.cookies.base import CookiesProvider

API_URL = "https://spfa.pro/api"

COOKIES_500_HINT = (
    "❌ Сервис cookies вернул ошибку 500 при покупке cookies.\n"
    "   Если Вы видите это уже не первый раз — проверьте прокси: скорее всего он "
    "не работает или намертво заблокирован.\n"
    "   По возможности смените гео/оборудование."
)


class ExternalApiCookiesProvider(CookiesProvider):
    MAX_STATUS_HISTORY = 20
    SPFA_REQUEST_TIMEOUT = 120
    # spfa выдаёт cookies под конкретный IP и держит их не дольше 12 часов
    COOKIE_MAX_AGE = 12 * 60 * 60

    def __init__(
        self,
        config,
        storage_path: str | Path = "storage/cookies_external.json",
        proxy=None,
    ):
        self.api_key = config.cookies_api_key
        self.proxy = config.proxy_string
        self.purchase_cooldown = config.purchase_cooldown
        self.storage_path = Path(storage_path)
        self.proxy_handler = proxy

        self.last_id: str | None = None
        self.last_cookies: dict | None = None
        self.user_agent: str | None = None
        self.fingerprint: dict | None = None
        self.mobile: bool | None = None

        self.unblock_started_at: float | None = None
        self.UNBLOCK_TIMEOUT = 300  # 5 минут
        self.PAUSE_FOR_ERROR = 120 # 2 минуты
        self.NOT_BALANCE = 300 # 5 минуты
        self.WAIT_FIRST_FOR_UNBLOCK = 5  # 5 сек, пауза для первой разблокировки
        self.WAIT_FOR_NEW = 3  # 3 сек, пауза после покупки для стабильности
        self.WAIT_FOR_UNBLOCK = 10 # пауза при долгой разблокировке

        self.status_history: list[int] = []  # новые: последние коды
        self.last_purchase_at: float | None = None  # новые: время последней покупки

        self._load_from_disk()

        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def get(self) -> dict:
        if self.last_cookies:
            return self.last_cookies

        return self._get_new_cookies()

    def get_user_agent(self) -> str | None:
        if not self.last_cookies or not self.user_agent:
            self._get_new_cookies()
        return self.user_agent

    def get_fingerprint(self) -> dict | None:
        if not self.last_cookies or not self.fingerprint:
            self._get_new_cookies()
        return self.fingerprint

    def update(self, response):
        """
        Обновляем историю кодов ответа.
        Сохраняем на диск только при изменении или плохом коде.
        """
        if response is None:
            return

        code = getattr(response, "status_code", None)
        if code is None:
            return

        response_cookies = dict(response.cookies)
        if response_cookies:
            if self.last_cookies is None:
                self.last_cookies = {}
            self.last_cookies.update(response_cookies)

        last_code = self.status_history[-1] if self.status_history else None
        self.status_history.append(code)
        if len(self.status_history) > self.MAX_STATUS_HISTORY:
            self.status_history.pop(0)

        # Успешный ответ означает, что cookies рабочие: ожидание разблокировки
        # больше не актуально, иначе следующие блокировки будут менять IP впустую.
        if code == 200 and self.unblock_started_at is not None:
            self.unblock_started_at = None

        # сохраняем только если:
        # 1) код изменился относительно последнего
        # 2) код плохой (403 или 429)
        # 3) первый код (нет истории)
        if response_cookies or code != last_code or code in (403, 429, 439) or last_code is None:
            self._save_to_disk()

    def handle_block(self):
        """
        Пытаемся разблокировать cookies.
        Если не получилось — получаем новые.
        """

        now = time.time()

        # ---- Нет cookies вообще ----
        if not self.last_id:
            logger.warning("⚠️ Нет cookies id — запрашиваем новые cookies")
            self._get_new_cookies()
            return

        # ---- Проверяем историю кодов и время последней покупки ----
        if self.last_purchase_at and (now - self.last_purchase_at) < self.purchase_cooldown:
            logger.info(
                f"⏱ С последней покупки прошло меньше {self.purchase_cooldown} сек. "
                f"| id={self.last_id} | пытаемся разблокировать"
            )
            # идем к разблокировке
        elif (
                len(self.status_history) >= self.MAX_STATUS_HISTORY
                and all(code in (403, 429, 439) for code in self.status_history[-self.MAX_STATUS_HISTORY:])
        ):
            logger.warning(
                "⚠️ Все последние 20 кодов плохие (403/429/439) — покупаем новые cookies"
            )
            self._get_new_cookies()
            return

        # ---- Уже ждём разблокировку ----
        if self.unblock_started_at:
            elapsed = now - self.unblock_started_at

            if elapsed < self.UNBLOCK_TIMEOUT:
                logger.info(
                    f"⏳ Ожидаем завершения разблокировки | id={self.last_id} | прошло={int(elapsed)}с"
                )

                return

            logger.warning(
                f"⌛ Превышено время ожидания разблокировки | id={self.last_id}"
            )
            self.unblock_started_at = None  # сбрасываем и пробуем дальше

        logger.info(f"🔓 Пытаемся разблокировать cookies | id={self.last_id}")

        try:
            res = requests.post(
                f"{API_URL}/unblock/",
                json={
                    "id": self.last_id,
                    "api_key": self.api_key,
                    "proxy": self.proxy
                },
                headers=self.headers,
                timeout=self.SPFA_REQUEST_TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error(
                f"❌ Ошибка при запросе к API разблокировки | id={self.last_id} | {e}"
            )
            self._get_new_cookies()
            return

        # ---- Сервер принял задачу ----
        if res.status_code in (200, 202):
            self.unblock_started_at = now
            # Если сервис сразу вернул рабочие cookies — ждать больше нечего
            if self._apply_unblock_result(res):
                self.unblock_started_at = None
            logger.info(f"⏳ Разблокировка запущена | id={self.last_id}")
            time.sleep(self.WAIT_FIRST_FOR_UNBLOCK)
            return

        # ---- Уже в процессе ----
        if res.status_code == 409:
            self.unblock_started_at = self.unblock_started_at or now
            logger.info(f"⏳ Разблокировка уже выполняется | id={self.last_id}")
            time.sleep(self.WAIT_FOR_UNBLOCK)
            return

        # ---- Слишком поздно ----
        if res.status_code == 410:
            logger.info(f"⏰ Истёк срок разблокировки cookies | id={self.last_id}")

        # ---- Фатальные ошибки ----
        elif res.status_code == 403:
            time.sleep(self.NOT_BALANCE)
            logger.error("⛔ Доступ запрещён: неверный API key, нет прав или не хватает баланса")

        elif res.status_code == 404:
            time.sleep(self.PAUSE_FOR_ERROR)
            logger.warning(f"❌ Cookies не найдены на сервере | id={self.last_id}")

        elif res.status_code == 503:
            logger.warning("🚧 Сервис временно недоступен, ждём")
            time.sleep(self.PAUSE_FOR_ERROR)
            return

        else:
            # Тело ответа может содержать cookies — логируем только размер
            logger.error(
                f"❌ Неожиданный ответ от сервера | статус={res.status_code} "
                f"| длина ответа={len(res.text or '')}"
            )
            return

        # ---- Только здесь можно покупать новые ----
        logger.warning(f"➡️ Покупаем новые cookies вместо id={self.last_id}")
        self.unblock_started_at = None
        self._get_new_cookies()

    def _get_new_cookies(self) -> dict:
        # Единая точка контроля бюджета: покупка не чаще purchase_cooldown,
        # с какого бы пути сюда ни пришли (get(), get_fingerprint(), handle_block()).
        now = time.time()
        if (
            self.last_id
            and self.last_cookies
            and self.last_purchase_at
            and (now - self.last_purchase_at) < self.purchase_cooldown
        ):
            left = int(self.purchase_cooldown - (now - self.last_purchase_at))
            logger.warning(
                f"⏱ Покупка cookies заблокирована purchase_cooldown "
                f"(осталось ~{left} сек), используем текущие | id={self.last_id}"
            )
            return self.last_cookies

        logger.info("🛒 Запрашиваем покупку новых cookies у сервиса")

        try:
            res = requests.post(
                f"{API_URL}/cookies/mobile/",
                json={
                    "api_key": self.api_key,
                    "mobile": True,
                    "proxy": self.proxy
                },
                headers=self.headers,
                timeout=self.SPFA_REQUEST_TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error(f"❌ Не удалось связаться с сервисом cookies | ошибка={e}")
            self._handle_purchase_failure()
            raise

        # ---- Обработка HTTP ошибок ----
        if res.status_code == 401:
            logger.error("⛔ Не передан API key при запросе cookies")
            self._handle_purchase_failure(self.PAUSE_FOR_ERROR, rotate_proxy=False)
            res.raise_for_status()

        if res.status_code == 403:
            logger.error("⛔ Доступ запрещён: неверный API key или недостаточно средств")
            self._handle_purchase_failure(self.NOT_BALANCE, rotate_proxy=False)
            res.raise_for_status()

        if res.status_code == 503:
            logger.warning("🚧 Сервис cookies временно недоступен (парсер не готов)")
            self._handle_purchase_failure(self.PAUSE_FOR_ERROR, rotate_proxy=False)
            res.raise_for_status()

        # 500 чаще всего означает, что spfa не смог отработать через наш прокси
        if res.status_code == 500:
            logger.error(COOKIES_500_HINT)
            self._handle_purchase_failure(self.PAUSE_FOR_ERROR)
            res.raise_for_status()

        if not res.ok:
            logger.error(
                f"❌ Ошибка при покупке cookies | статус={res.status_code} "
                f"| длина ответа={len(res.text or '')}"
            )
            self._handle_purchase_failure(self.PAUSE_FOR_ERROR)
            res.raise_for_status()

        # ---- Успешный ответ ----
        try:
            payload = res.json()
            if not payload.get("success"):
                self._handle_purchase_failure(rotate_proxy=False)
                raise RuntimeError("Сервис cookies вернул success=false")
            data = payload.get("results", {})
        except ValueError:
            logger.error("❌ Сервер вернул некорректный JSON при покупке cookies")
            self._handle_purchase_failure(rotate_proxy=False)
            raise

        self.last_id = data.get("id")
        self.last_cookies = data.get("cookies")
        self.fingerprint = data.get("fingerprint")
        self.mobile = data.get("mobile")

        fingerprint_headers = (
            self.fingerprint.get("headers", {})
            if isinstance(self.fingerprint, dict)
            else {}
        )
        self.user_agent = data.get("user_agent") or fingerprint_headers.get("user-agent")

        if (
            not self.last_id
            or not isinstance(self.last_cookies, dict)
            or not self.last_cookies
            or not self.user_agent
            or not isinstance(self.fingerprint, dict)
            or not self.fingerprint.get("impersonate")
            or not isinstance(fingerprint_headers, dict)
            or not fingerprint_headers
        ):
            # Не логируем data целиком: там могут быть cookies/fingerprint
            logger.error(
                f"❌ Ответ сервера без cookies | ключи ответа="
                f"{sorted(data) if isinstance(data, dict) else type(data).__name__}"
            )
            self._handle_purchase_failure(rotate_proxy=False)
            raise RuntimeError("Сервер вернул неполные данные cookies")

        self.last_purchase_at = time.time()  # новое: сохраняем дату и время покупки
        self.status_history.clear()  # сбрасываем историю последних кодов после покупки

        logger.info(f"✅ Cookies успешно получены | id={self.last_id}")

        self._save_to_disk()
        logger.debug("💾 Cookies сохранены на диск")
        time.sleep(self.WAIT_FOR_NEW)
        return self.last_cookies

    def _handle_purchase_failure(
        self,
        pause: int | None = None,
        rotate_proxy: bool = True,
    ) -> None:
        # Смена IP помогает только при сетевой ошибке. При 401/403 (ключ, баланс)
        # или кривом ответе сервиса менять IP бессмысленно и вредно.
        if rotate_proxy and self.proxy_handler is not None:
            try:
                self.proxy_handler.handle_block()
            except Exception as err:
                logger.warning(
                    f"Не удалось сменить IP после ошибки получения cookies: {err}"
                )

        if pause is not None:
            time.sleep(pause)

    def _apply_unblock_result(self, response) -> bool:
        """Если сервис вернул в ответе на разблокировку новые cookies — применяем."""
        try:
            payload = response.json()
        except ValueError:
            return False
        if not isinstance(payload, dict):
            return False

        data = payload.get("results")
        if not isinstance(data, dict) or not data:
            return False

        applied = False
        cookies = data.get("cookies")
        if isinstance(cookies, dict) and cookies:
            self.last_cookies = cookies
            applied = True

        fingerprint = data.get("fingerprint")
        if isinstance(fingerprint, dict) and fingerprint:
            self.fingerprint = fingerprint
            headers = fingerprint.get("headers")
            if isinstance(headers, dict) and headers.get("user-agent"):
                self.user_agent = headers["user-agent"]
            applied = True

        if data.get("user_agent"):
            self.user_agent = data["user_agent"]
            applied = True

        if applied:
            logger.info("🔓 Разблокировка вернула обновлённые cookies")
            self._save_to_disk()
        return applied

    def _save_to_disk(self):
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "id": self.last_id,
                "cookies": self.last_cookies,
                "user_agent": self.user_agent,
                "fingerprint": self.fingerprint,
                "mobile": self.mobile,
                "proxy": self.proxy,
                "saved_at": time.time(),
                "status_history": self.status_history,
                "last_purchase_at": self.last_purchase_at,
            }
            self.storage_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.debug("💾 Cookies сохранены на диск")
        except Exception as err:
            logger.warning(f"Не удалось сохранить cookies локально: {err}")

    def _reset_cached_cookies(self) -> None:
        self.last_id = None
        self.last_cookies = None
        self.user_agent = None
        self.fingerprint = None
        self.mobile = None
        self.status_history = []
        self.last_purchase_at = None

    def _load_from_disk(self):
        if not self.storage_path.exists():
            logger.info("Нет сохраненных cookies")
            return

        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            self.last_id = data.get("id")
            self.last_cookies = data.get("cookies")
            self.user_agent = data.get("user_agent")
            self.fingerprint = data.get("fingerprint")
            self.mobile = data.get("mobile")
            self.status_history = data.get("status_history", [])
            self.last_purchase_at = data.get("last_purchase_at")

            if not (
                self.last_id
                and self.last_cookies
                and self.user_agent
                and self.fingerprint
            ):
                logger.warning(
                    "Cookies файл есть, но нет id, cookies или user_agent в нем"
                )
                return

            saved_at = data.get("saved_at")
            saved_proxy = data.get("proxy")
            age = time.time() - saved_at if isinstance(saved_at, (int, float)) else None

            if age is None:
                logger.warning(
                    "В файле cookies нет времени сохранения — запрашиваем новые"
                )
            elif age > self.COOKIE_MAX_AGE:
                logger.warning(
                    f"Сохранённые cookies устарели ({int(age / 3600)} ч, "
                    f"лимит {self.COOKIE_MAX_AGE // 3600} ч) — запрашиваем новые"
                )
            elif saved_proxy != self.proxy:
                logger.warning(
                    "Сохранённые cookies выданы для другого прокси — запрашиваем новые"
                )
            else:
                logger.info("Загружаем сохраненные cookies с диска")
                return

            self._reset_cached_cookies()

        except Exception as err:
            logger.warning(f"Не удалось загрузить cookies локально: {err}")
            self._reset_cached_cookies()
