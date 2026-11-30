"""
Клиент для запросов парсера (curl_cffi)
"""
import os
import sys
import time

from curl_cffi import requests
from loguru import logger

from parser.cookies.base import CookiesProvider
from parser.proxies.proxy import Proxy
from hide_private_data import mask_sensitive_data
from utils.browser_profile import guess_impersonate


def get_ca_bundle() -> str | bool:
    """
    Определяет путь к бандлу SSL-сертификатов CA либо False при их отсутствии/недоступности.
    Предотвращает сбой curl: (77) в PyInstaller-сборках (_MEIPASS) и при путях с не-ASCII символами.
    """
    # 1. Проверяем переменные окружения
    for env_var in ("SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
        path = os.environ.get(env_var)
        if path and os.path.isfile(path):
            return _normalize_ca_path(path)

    # 2. Проверяем certifi
    try:
        import certifi
        cert_path = certifi.where()
        if cert_path and os.path.isfile(cert_path):
            return _normalize_ca_path(cert_path)
    except Exception:
        pass

    # 3. Проверяем распакованный каталог PyInstaller (_MEIPASS)
    if hasattr(sys, "_MEIPASS"):
        mei_path = os.path.join(sys._MEIPASS, "certifi", "cacert.pem")
        if os.path.isfile(mei_path):
            return _normalize_ca_path(mei_path)

    # 4. Если бандл не найден на диске, отключаем проверку во избежание ошибки curl 77
    logger.warning(
        "SSL CA bundle (cacert.pem) не найден на диске. "
        "Проверка SSL будет отключена для предотвращения ошибки curl (77)."
    )
    return False


def _normalize_ca_path(path: str) -> str:
    """Преобразует путь к сертификату в формат, совместимый с Windows libcurl."""
    if sys.platform == "win32":
        # Если путь содержит не-ASCII символы (например, кириллицу в имени пользователя Windows),
        # libcurl может завершиться с ошибкой (77). Получаем короткий 8.3 путь.
        if not all(ord(c) < 128 for c in path):
            try:
                import ctypes
                buf = ctypes.create_unicode_buffer(1024)
                if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024) > 0:
                    short_path = buf.value
                    if short_path and os.path.isfile(short_path) and all(ord(c) < 128 for c in short_path):
                        return short_path
            except Exception:
                pass
    return path


class HttpError(RuntimeError):
    """Базовая ошибка HTTP-клиента."""


class HttpStatusError(HttpError):
    """Сервер вернул код, повторять запрос бессмысленно (например, 404)."""

    def __init__(self, status_code: int, url: str, response=None):
        super().__init__(f"HTTP {status_code} для {url}")
        self.status_code = status_code
        self.url = url
        self.response = response


class HttpRequestCancelled(HttpError):
    """Запрос прерван пользователем (нажат «Стоп»)."""


class HttpClient:
    ITEM_API_URL = "https://m.avito.ru/api/1/card/items/{item_id}"
    ITEM_API_HEADERS = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "ru-RU,ru;q=0.9",
        "referer": "https://m.avito.ru/",
        "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?1",
        "sec-ch-ua-platform": '"Android"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "user-agent": (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Mobile Safari/537.36"
        ),
    }
    FINGERPRINT_HEADERS = (
        "user-agent",
        "sec-ch-ua",
        "sec-ch-ua-mobile",
        "sec-ch-ua-platform",
    )
    BLOCK_STATUSES = (403, 429, 439)
    RETRYABLE_STATUSES = (408, 425)
    CURL_CA_ERROR_MARKERS = (
        "(77)",
        "certificate verify locations",
        "trust anchors",
    )

    def __init__(
        self,
        proxy: Proxy,
        cookies: CookiesProvider | None = None,
        timeout: int = 30,
        max_retries: int = 5,
        retry_delay: int = 5,
        block_threshold: int = 3,
        stop_event=None,
        verify: str | bool | None = None,
    ):
        self.proxy = proxy
        self.cookies = cookies
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.block_threshold = block_threshold
        self.stop_event = stop_event
        self.verify = get_ca_bundle() if verify is None else verify

        self._block_attempts = 0
        self._client = self._build_client()

    def _build_client(self) -> requests.Session:
        fingerprint = self.cookies.get_fingerprint() if self.cookies else None
        fingerprint = fingerprint if isinstance(fingerprint, dict) else {}
        fingerprint_headers = fingerprint.get("headers", {})
        fingerprint_headers = (
            dict(fingerprint_headers) if isinstance(fingerprint_headers, dict) else {}
        )

        # UA нужен только чтобы подобрать профиль, если он не задан явно.
        # Сами заголовки (UA, sec-ch-ua, Accept-Language, accept) не выставляем:
        # их отдаёт curl_cffi для impersonate, и так они совпадают с TLS.
        user_agent = fingerprint_headers.get("user-agent")
        if not user_agent and self.cookies:
            user_agent = self.cookies.get_user_agent()

        impersonate = fingerprint.get("impersonate") or guess_impersonate(user_agent)
        session = requests.Session(impersonate=impersonate, verify=self.verify)

        # Заголовки из fingerprint (spfa/свои cookies) принадлежат тому же
        # браузеру, что и cookies, поэтому их применяем как есть.
        if fingerprint_headers:
            session.headers.update(fingerprint_headers)

        # referer не входит в fingerprint, но нужен Avito
        session.headers["referer"] = "https://www.avito.ru/"

        if self.cookies:
            session.cookies.update(self.cookies.get())

        proxy = self.proxy.get_httpx_proxy()
        if proxy:
            session.proxies = {
                "http": proxy,
                "https": proxy,
            }

        return session

    def _reset_client(self) -> None:
        self._client.close()
        self._client = self._build_client()

    def _recover_session(self) -> None:
        """Сменить IP и обновить cookies в правильном порядке."""
        self.proxy.handle_block()
        if self.cookies:
            self.cookies.handle_block()
        self._reset_client()
        self._block_attempts = 0

    def _safe_recover(self) -> None:
        """
        Восстановление не должно ломать цикл ретраев: ошибка смены IP или
        покупки cookies (RuntimeError от сервиса, таймаут, что угодно) — это
        повод продолжить попытки, а не выбросить исключение наружу.
        """
        try:
            self._recover_session()
        except Exception as err:
            # В тексте ошибки может быть URL с прокси/ключом смены IP
            logger.warning(
                f"Не удалось восстановить сессию: {mask_sensitive_data(str(err))}"
            )
            self._block_attempts = 0

    def _maybe_recover(self, message: str) -> None:
        if self._block_attempts >= self.block_threshold:
            logger.warning(message)
            self._safe_recover()

    def _cancelled(self) -> bool:
        stop_event = getattr(self, "stop_event", None)
        return stop_event is not None and stop_event.is_set()

    def _wait(self, seconds: float) -> bool:
        """Пауза, прерываемая по stop_event. Возвращает False, если отменили."""
        if seconds <= 0:
            return not self._cancelled()

        stop_event = getattr(self, "stop_event", None)
        if stop_event is None:
            time.sleep(seconds)
            return True

        deadline = time.monotonic() + seconds
        while True:
            if stop_event.is_set():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(0.5, remaining))

    def _handle_ca_bundle_error(self, err: Exception) -> bool:
        """
        Ошибка curl (77) означает, что libcurl не смог прочитать CA-бандл.
        Переключаем сессию на verify=False, чтобы парсинг не падал целиком.
        """
        err_msg = str(err)
        if not any(marker in err_msg for marker in self.CURL_CA_ERROR_MARKERS):
            return False
        if getattr(self, "verify", True) is False:
            return False

        logger.warning(
            f"Ошибка curl (77) установки CA сертификата: {err}. "
            "Автоматически переключаем HttpClient на verify=False, "
            "чтобы не останавливать парсинг."
        )
        self.verify = False
        self._reset_client()
        return True

    def request(self, method: str, url: str, **kwargs):
        last_exc = None

        for attempt in range(1, self.max_retries + 1):
            if self._cancelled():
                raise HttpRequestCancelled(f"Запрос отменён: {url}")

            try:
                response = self._client.request(
                    method,
                    url,
                    timeout=self.timeout,
                    **kwargs,
                )
            except requests.RequestsError as e:
                last_exc = e

                # Ошибка CA не связана с IP/прокси: просто повторяем без проверки SSL
                if self._handle_ca_bundle_error(e):
                    continue

                self._block_attempts += 1
                logger.warning(
                    f"Request error (attempt {attempt}): "
                    f"{mask_sensitive_data(str(e))}"
                )
                self._maybe_recover(
                    "Достигнут лимит сетевых ошибок, обновляем proxy и cookies"
                )
                if not self._wait(self.retry_delay):
                    raise HttpRequestCancelled(f"Запрос отменён: {url}") from e
                continue

            if self.cookies:
                self.cookies.update(response)

            status = getattr(response, "status_code", None)

            # Блокировка: меняем IP и cookies
            if status in self.BLOCK_STATUSES:
                self._block_attempts += 1
                logger.warning(
                    f"Запрос заблокирован ({status}) к {url}, "
                    f"попытка {self._block_attempts}"
                )
                self._maybe_recover("Достигнут лимит блокировок, запускается обработка")
                if not self._wait(self.retry_delay):
                    raise HttpRequestCancelled(f"Запрос отменён: {url}")
                continue

            # Серверные ошибки и таймауты — повторяем, считаем как сбой сессии
            if isinstance(status, int) and (
                status >= 500 or status in self.RETRYABLE_STATUSES
            ):
                last_exc = HttpStatusError(status, url, response)
                self._block_attempts += 1
                logger.warning(
                    f"Сервер ответил {status} на {url}, попытка {attempt}"
                )
                self._maybe_recover(
                    "Достигнут лимит серверных ошибок, обновляем proxy и cookies"
                )
                if not self._wait(self.retry_delay):
                    raise HttpRequestCancelled(f"Запрос отменён: {url}")
                continue

            # Остальные 4xx — это ответ по существу (404 у удалённого объявления,
            # 400 у неверного запроса). Повторять и менять из-за них IP нельзя.
            if isinstance(status, int) and status >= 400:
                raise HttpStatusError(status, url, response)

            self._block_attempts = 0
            return response

        raise RuntimeError("HTTP запросы были неуспешными") from last_exc

    def _card_headers(self) -> dict:
        headers = dict(self.ITEM_API_HEADERS)
        session = getattr(self, "_client", None)
        session_headers = getattr(session, "headers", None)
        # curl_cffi хранит заголовки в Headers (MutableMapping, не dict)
        get_header = getattr(session_headers, "get", None)
        if not callable(get_header):
            return headers

        user_agent = get_header("user-agent")
        # Если куплены мобильные cookies, их fingerprint важнее дефолтного профиля:
        # иначе UA, sec-ch-* и TLS-имперсонация будут из разных устройств.
        if isinstance(user_agent, str) and " Mobile " in user_agent:
            for key in self.FINGERPRINT_HEADERS:
                value = get_header(key)
                if value:
                    headers[key] = value
        return headers

    def fetch_item_data(self, item_id: int) -> dict | None:
        """Загрузить JSON карточки объявления через mobile API."""
        try:
            response = self.request(
                "GET",
                self.ITEM_API_URL.format(item_id=item_id),
                headers=self._card_headers(),
            )
        except HttpStatusError as err:
            if err.status_code in (400, 404, 410):
                logger.info(
                    f"Карточка {item_id}: HTTP {err.status_code}, данных нет"
                )
                return None
            raise

        logger.info(f"Карточка {item_id}: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Ответ карточки не является JSON-объектом")
        return payload
