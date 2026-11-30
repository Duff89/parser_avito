import asyncio
import threading
import time
import os
import sys
import tomllib
from dataclasses import fields
from pathlib import Path

# Инициализация путей к SSL сертификатам для предотвращения ошибки curl (77) в PyInstaller
try:
    from parser.http.client import get_ca_bundle
    ca_bundle = get_ca_bundle()
    if isinstance(ca_bundle, str) and os.path.isfile(ca_bundle):
        os.environ.setdefault("CURL_CA_BUNDLE", ca_bundle)
        os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_bundle)
except Exception:
    pass

import flet as ft
from loguru import logger

from dto import AvitoConfig
from integrations.notifications.factory import build_notifier
from lang import *
from load_config import save_avito_config, load_avito_config
from parser_cls import AvitoParse, configure_logging
from utils import prompt_user_login
from utils.curl_cookies import CurlCookiesError, parse_curl_cookies, save_own_cookies
from version import VERSION


def main(page: ft.Page):
    page.title = f'Parser Avito v {VERSION}'
    page.window.icon = str(Path(__file__).parent / "assets" / "logo.ico")
    page.theme_mode = ft.ThemeMode.DARK
    page.vertical_alignment = ft.MainAxisAlignment.CENTER
    page.window.width = 1000
    page.window.height = 980
    page.window.min_width = 650
    page.window.min_height = 500
    page.padding = 20

    page.window.maximized = True

    is_run = False
    stop_event = threading.Event()

    def set_up():
        """Загружает настройки из config.toml и применяет к интерфейсу"""
        try:
            config = load_avito_config("config.toml")
        except Exception as err:
            logger.error(f"Ошибка при загрузке конфига: {err}")
            return

        # Файловые логи включаем с настройками из конфига, а не при импорте модуля
        configure_logging(config)

        url_input.value = "\n".join(config.urls or [])
        tg_chat_id.value = "\n".join(config.tg_chat_id or [])
        tg_token.value = config.tg_token or ""
        vk_token.value = config.vk_token or ""
        vk_user_id.value = "\n".join(config.vk_user_id or [])
        count_page.value = str(config.count)
        keys_word_white_list.value = "\n".join(config.keys_word_white_list or [])
        keys_word_black_list.value = "\n".join(config.keys_word_black_list or [])
        max_price.value = str(config.max_price)
        min_price.value = str(config.min_price)
        geo.value = config.geo or ""
        proxy.value = config.proxy_string or ""
        proxy_change_ip.value = config.proxy_change_url or ""
        pause_general.value = config.pause_general or 60
        pause_between_links.value = config.pause_between_links or 5
        max_age.value = config.max_age or 0
        seller_black_list.value = "\n".join(config.seller_black_list or [])
        ignore_ads_in_reserv.value = config.ignore_reserv
        ignore_promote_ads.value = config.ignore_promotion
        max_count_of_retry.value = config.max_count_of_retry or 5
        one_time_start.value = config.one_time_start
        one_file_for_link.value = config.one_file_for_link
        parse_views.value = config.parse_views
        parse_description.value = getattr(config, "parse_description", False)
        parse_params.value = getattr(config, "parse_params", False)
        save_xlsx.value = config.save_xlsx
        use_webdriver.value = config.use_webdriver
        use_bypass_api.value = config.use_bypass_api
        cookies_api_key.value = config.cookies_api_key
        purchase_cooldown.value = str(config.purchase_cooldown)
        use_own_account.value = config.use_own_cookies
        parse_phone.value = config.parse_phone
        proxy_notifier.value = config.proxy_notifier
        tg_only_text.value = config.tg_only_text
        retry_delay.value = config.retry_delay
        timeout.value = config.timeout
        block_threshold.value = config.block_threshold

        page.update()

    def to_int_safe(value, default=0):
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    def save_config():
        """Сохраняет настройки в TOML"""
        values = {
            "tg_token": tg_token.value or "",
            "tg_chat_id": tg_chat_id.value.splitlines() if tg_chat_id.value else [],
            "vk_token": vk_token.value or "",
            "vk_user_id": vk_user_id.value.splitlines() if vk_user_id.value else [],
            "urls": url_input.value.splitlines() if url_input.value else [],
            "count": to_int_safe(count_page.value, 1),
            "keys_word_white_list": keys_word_white_list.value.splitlines() if keys_word_white_list.value else [],
            "keys_word_black_list": keys_word_black_list.value.splitlines() if keys_word_black_list.value else [],
            "seller_black_list": seller_black_list.value.splitlines() if seller_black_list.value else [],
            "max_price": to_int_safe(max_price.value, 999999999),
            "min_price": to_int_safe(min_price.value, 0),
            "geo": geo.value or "",
            "proxy_string": proxy.value or "",
            "proxy_change_url": proxy_change_ip.value or "",
            "pause_general": to_int_safe(pause_general.value, 3),
            "pause_between_links": to_int_safe(pause_between_links.value, 1),
            "max_age": to_int_safe(max_age.value, 0),
            "max_count_of_retry": to_int_safe(max_count_of_retry.value, 5),
            "ignore_reserv": ignore_ads_in_reserv.value,
            "ignore_promotion": ignore_promote_ads.value,
            "one_time_start": one_time_start.value,
            "one_file_for_link": one_file_for_link.value,
            "parse_views": parse_views.value,
            "parse_description": parse_description.value,
            "parse_params": parse_params.value,
            "save_xlsx": save_xlsx.value,
            "use_webdriver": use_webdriver.value,
            "use_bypass_api": use_bypass_api.value,
            "cookies_api_key": cookies_api_key.value,
            "purchase_cooldown": to_int_safe(purchase_cooldown.value, 600),
            "use_own_cookies": use_own_account.value,
            "parse_phone": parse_phone.value,
            "proxy_notifier": proxy_notifier.value,
            "tg_only_text": tg_only_text.value,
            "retry_delay": to_int_safe(retry_delay.value, 5),
            "timeout": to_int_safe(timeout.value, 20),
            "block_threshold": to_int_safe(block_threshold.value, 3),
        }

        # Ключи без элемента управления в GUI (log_retention_days, log_max_files,
        # output_dir, debug_mode) нельзя терять при каждом нажатии «Старт».
        merged = {}
        try:
            with open("config.toml", "rb") as f:
                existing = tomllib.load(f).get("avito", {})
            known_fields = {field.name for field in fields(AvitoConfig)}
            merged = {key: value for key, value in existing.items() if key in known_fields}
        except FileNotFoundError:
            pass
        except Exception as err:
            logger.warning(f"Не удалось прочитать текущий config.toml: {err}")

        merged.update(values)
        save_avito_config({"avito": merged})
        logger.debug("Настройки сохранены в config.toml")

    def close_dlg(e):
        dlg_modal_proxy.open = False
        page.update()

    def logger_console_init():
        logger.add(
            logger_console_widget,
            format="{time:HH:mm:ss} - {message}",
            diagnose=False,
            backtrace=False,
        )

    def logger_console_widget(message):
        MAX_LOG_LINES = 500
        console_widget.controls.append(
            ft.Text(
                message.rstrip(),
                size=12,
                color=ft.colors.GREEN,
            )
        )

        # ограничиваем количество строк в консоли
        if len(console_widget.controls) > MAX_LOG_LINES:
            console_widget.controls.pop(0)

        page.update()

    def telegram_log_test(e):
        """Тестирование отправки уведомлений"""
        logger.info("Проверка настроек уведомлений")

        try:
            config = AvitoConfig(
                tg_token=tg_token.value,
                tg_chat_id=tg_chat_id.value.split(),
                proxy_notifier=proxy_notifier.value,
                urls=[] # заглушка
            )

            notifier = build_notifier(config=config)
            notifier.notify(message="✅ Это тестовое сообщение")

        except Exception as err:
            logger.error(f"Ошибка при проверке Telegram: {err}")

    def vk_log_test(e):
        """Тестирование отправки уведомлений VK"""
        logger.info("Проверка настроек VK")

        try:
            config = AvitoConfig(
                vk_token=vk_token.value,
                vk_user_id=vk_user_id.value.splitlines(),
                urls=[] # заглушка
            )

            notifier = build_notifier(config=config)
            notifier.notify(message="✅ Это тестовое сообщение от парсера Avito")

        except Exception as err:
            logger.error(f"Ошибка при проверке VK: {err}")

    dlg_modal_proxy = ft.AlertDialog(
        modal=True,
        title=ft.Text("Помощь по разделу:"),
        content=ft.Container(
            content=ft.Text(PROXY_PANEL_HELP, size=14),
            width=600,
            height=600,
            padding=10
        ),
        actions=[
            ft.TextButton("Купить прокси",
                          on_click=lambda e: page.launch_url(
                              PROXY_LINK)),
            ft.TextButton("Зарегистрироваться на spfa.pro",
                          on_click=lambda e: page.launch_url(
                              SPFA_LINK)),
            ft.TextButton("Отмена", on_click=close_dlg),

        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )


    def open_dlg_modal(e):
        page.overlay.append(dlg_modal_proxy)
        dlg_modal_proxy.open = True
        page.update()

    def on_click_use_own_cookies(e):
        cookies_exist = os.path.exists("storage/own_cookies.json")

        account_login_btn.text = (
            "Cookies уже есть" if cookies_exist else
            "Войти в аккаунт (обязательно)" if use_own_account.value else
            "Войти в аккаунт (опционально)"
        )
        page.update()

    async def btn_prompt_user_login_handler(e):
        await prompt_user_login.wrapper()
        page.update()
        await asyncio.sleep(2)
        on_click_use_own_cookies(None)
        if not os.path.exists("storage/own_cookies.json"):
            # Браузер мог не открыться — предлагаем ручной способ через curl
            show_message("Не удалось войти в аккаунт?", CURL_COOKIES_FALLBACK_HINT)
        logger.info("update")


    def start_parser(e):
        nonlocal is_run

        if is_run:
            # Обработчик возвращается мгновенно, поэтому второй клик по «Старт»
            # мог бы запустить ещё один воркер с тем же is_run/stop_event.
            logger.debug("Парсер уже запущен, повторный старт проигнорирован")
            return

        result_proxy = check_string()
        result_own_cookies = check_own_cookies()
        if not result_proxy or not result_own_cookies:
            return

        # Взаимоисключающие режимы cookies: иначе свои cookies молча игнорируются
        if use_bypass_api.value and use_own_account.value:
            show_message(COOKIES_MODE_CONFLICT_TITLE, COOKIES_MODE_CONFLICT)
            return
        if use_bypass_api.value and not (cookies_api_key.value or "").strip():
            show_message(COOKIES_MODE_CONFLICT_TITLE, SPFA_NEED_API_KEY)
            return
        if (proxy_change_ip.value or "").strip() and not (proxy.value or "").strip():
            show_message(COOKIES_MODE_CONFLICT_TITLE, PROXY_CHANGE_WITHOUT_PROXY)
            return

        logger.info("Старт")
        stop_event.clear()
        try:
            save_config()
        except Exception as err:
            logger.error(f"Не удалось сохранить настройки: {err}")
        console_widget.height = 700
        start_btn.visible = False
        stop_btn.visible = True
        is_run = True
        page.update()

        def _worker():
            nonlocal is_run
            try:
                parse_ok = False
                while is_run and not stop_event.is_set():
                    parse_ok = False
                    try:
                        config = load_avito_config("config.toml")
                        parser = AvitoParse(config, stop_event=stop_event)
                        parser.parse()
                        parse_ok = True
                    except Exception as err:
                        logger.exception(f"Ошибка в процессе парсинга: {err}")

                    if not is_run or stop_event.is_set():
                        break

                    # Закрываем окно только после успешного прогона: при ошибке
                    # one_time_start не должен «съедать» повторную попытку.
                    if one_time_start.value and parse_ok:
                        stop_event.set()
                        try:
                            page.window.close()
                        except Exception as err:
                            logger.warning(f"Не удалось закрыть окно: {err}")
                        break

                    logger.info("Пауза между повторами")
                    for _ in range(to_int_safe(pause_general.value, 60)):
                        if not is_run or stop_event.is_set():
                            break
                        time.sleep(1)
            finally:
                # Сброс кнопок обязателен при любом выходе: без него ошибка в
                # воркере навсегда оставляет «Останавливаюсь...» с disabled=True.
                is_run = False
                logger.info("Завершено")
                try:
                    start_btn.text = "Старт"
                    start_btn.disabled = False
                    start_btn.visible = True
                    stop_btn.visible = False
                    page.update()
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def stop_parser(e):
        nonlocal is_run
        stop_event.set()
        logger.debug("Стоп")
        is_run = False
        console_widget.height = 100
        stop_btn.visible = False
        start_btn.visible = True
        start_btn.text = "Останавливаюсь..."
        start_btn.disabled = True
        page.update()

    def check_own_cookies():
        if use_own_account.value and not os.path.exists("storage/own_cookies.json"):
            dlg_modal = ft.AlertDialog(
                modal=True,
                title=ft.Text("Не найден cookies"),
                content=ft.Text(NOT_FOUND_OWN_COOKIES),
                actions=[
                    ft.TextButton("Понятно", on_click=lambda e: page.close(dlg_modal)),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            page.open(dlg_modal)
            return False
        return True

    def check_string():
        if use_bypass_api.value and not (proxy.value or "").strip():
            dlg_modal = ft.AlertDialog(
                modal=True,
                title=ft.Text("Для spfa.pro требуется прокси"),
                content=ft.Text(SPFA_PROXY_REQUIRED),
                actions=[
                    ft.TextButton("Купить прокси",
                                  on_click=lambda e: page.launch_url(
                                      PROXY_LINK)),
                    ft.TextButton("Понятно", on_click=lambda e: page.close(dlg_modal)),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            page.open(dlg_modal)
            return False
        if proxy.value and ("proxy.site" not in proxy.value or "@" not in proxy.value):
            dlg_modal = ft.AlertDialog(
                modal=True,
                title=ft.Text("Проблемы с прокси"),
                content=ft.Text(UNSUPPORT_PROXY),
                actions=[
                    ft.TextButton("Купить совместимые прокси",
                                  on_click=lambda e: page.launch_url(
                                      PROXY_LINK)),
                    ft.TextButton("Понятно", on_click=lambda e: page.close(dlg_modal)),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            page.open(dlg_modal)
            return False
        return True

    def check_api_key_exist(e):
        if parse_phone.value and not cookies_api_key.value:
            parse_phone.value = False
            dlg_modal = ft.AlertDialog(
                modal=True,
                title=ft.Text("Не заполнен api ключ"),
                content=ft.Text(NEED_TO_INSERT_API_KEY),
                actions=[
                    ft.TextButton("Зарегистрироваться на spfa",
                                  on_click=lambda e: page.launch_url(
                                      SPFA_LINK)),
                    ft.TextButton("Понятно", on_click=lambda e: page.close(dlg_modal)),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            page.open(dlg_modal)
            return False
        return True

    def panel(title: str, content: list[ft.Control], expanded=False):
        panel_ref = ft.Ref[ft.ExpansionPanel]()

        def toggle(e):
            panel_ref.current.expanded = not panel_ref.current.expanded
            page.update()

        return ft.ExpansionPanel(
            ref=panel_ref,
            header=ft.Container(
                content=ft.ListTile(
                    title=ft.Text(title, weight=ft.FontWeight.BOLD),
                ),
                on_click=toggle,
            ),
            content=ft.Container(
                content=ft.Column(content, spacing=10),
                padding=15
            ),
            expanded=expanded
        )

    url_input = ft.TextField(
        label="Вставьте начальную ссылку или ссылки. Используйте Enter между значениями",
        multiline=True,
        min_lines=3,
        max_lines=100,
        expand=True,
        tooltip=URL_INPUT_HELP,
        text_size=12,
        height=70,

    )
    min_price = ft.TextField(label="Минимальная цена", width=300, expand=True, text_size=12, height=40,
                             tooltip=MIN_PRICE_HELP)
    max_price = ft.TextField(label="Максимальная цена", width=300, expand=True, text_size=12, height=40,
                             tooltip=MAX_PRICE_HELP)
    keys_word_white_list = ft.TextField(
        label="Ключевые слова (через Enter)",
        multiline=True,
        min_lines=1,
        max_lines=50,
        width=400,
        expand=True,
        tooltip=KEYWORD_INPUT_HELP,
        text_size=12, height=60,
    )
    keys_word_black_list = ft.TextField(
        label="Черный список ключевых слов (через Enter)",
        multiline=True,
        min_lines=1,
        max_lines=50,
        width=400,
        expand=True,
        tooltip=KEYWORD_BLACK_INPUT_HELP,
        text_size=12, height=60,
    )
    count_page = ft.TextField(label="Количество страниц", width=450, expand=True, tooltip=COUNT_PAGE_HELP, text_size=12,
                              height=40, )


    max_age = ft.TextField(label="Макс. возраст объявления (в сек.)", width=400, text_size=12, height=40, expand=True,
                           tooltip=MAX_AGE_HELP)

    tg_token = ft.TextField(label="Token telegram", width=400, text_size=12, height=50, expand=True,
                            tooltip=TG_TOKEN_HELP)
    tg_chat_id = ft.TextField(label="Chat id telegram. Можно несколько через Enter", width=400,
                              multiline=True, expand=True, text_size=12, height=50, tooltip=TG_CHAT_ID_HELP)
    proxy_notifier = ft.TextField(label="Прокси для tg", width=400,
                              multiline=False, expand=True, text_size=12, height=50, tooltip=PROXY_NOTIFIER_HELP)
    tg_only_text = ft.Checkbox("Присылать только текст без изображений", value=False, tooltip=TG_ONLY_TEXT_HELP)
    btn_test_tg = ft.ElevatedButton(text="Проверить tg", disabled=False, on_click=telegram_log_test, expand=True,
                                    tooltip=BTN_TEST_TG_HELP)
    vk_token = ft.TextField(label="Token VK (сообщества)", width=400, text_size=12, height=50, expand=True,
                            tooltip="Токен доступа VK API от имени сообщества")
    vk_user_id = ft.TextField(label="User ID VK. Можно несколько через Enter", width=400,
                              multiline=True, expand=True, text_size=12, height=50,
                              tooltip="ID пользователей VK для отправки сообщений")
    btn_test_vk = ft.ElevatedButton(text="Проверить VK", disabled=False, on_click=vk_log_test, expand=True,
                                    tooltip="Отправить тестовое сообщение в VK")
    proxy = ft.TextField(label="Прокси в формате username:password@mproxy.site:port", width=400, expand=True,
                         tooltip=PROXY_HELP,
                         password=True,
                         can_reveal_password=True,
                         )
    proxy_change_ip = ft.TextField(
        label="Ссылка для изменения IP, в формате https://changeip.mobileproxy.rent/?proxy_key=*** (только для мобильных прокси)", width=400,
        expand=True, tooltip=PROXY_CHANGE_IP_HELP)
    proxy_btn_panel_help = ft.FilledButton(text="Помощь (если ничего непонятно)", on_click=open_dlg_modal, expand=True,
                                       tooltip=PROXY_BTN_HELP_HELP)

    proxy_help_icon = ft.IconButton(
        icon=ft.icons.HELP_OUTLINE,
        tooltip="Cправка по прокси:\n\n"
                "• Если есть мобильный прокси — заполните оба поля\n"
                "• Если это серверный прокси — только первое поле\n"
                "• Не знаете, что это вообще такое - кликайте <Помощь> ниже\n",
        icon_size=20,
    )

    cookies_api_key = ft.TextField(
        label="API ключ сервиса обхода блокировок spfa.pro (опционально)",
        password=True,
        can_reveal_password=True,
        expand=True,
    )
    purchase_cooldown = ft.TextField(
        label="Пауза между покупками cookies (сек.)",
        value="600",
        width=250,
        text_size=12,
        height=40,
        tooltip="Минимальное время между покупками новых cookies через spfa.pro (чтобы не сжечь баланс)",
    )
    use_bypass_api = ft.Checkbox("Использовать spfa сервис", value=False)
    bypass_api_key_help_icon = ft.IconButton(
        icon=ft.icons.HELP_OUTLINE,
        tooltip="api-key:\n\n"
                "• Зарегистрируйтесь на spfa.pro, чтобы его получить\n"
                "• Данный ключ поможет в обходе блокировок\n",
        icon_size=20,
    )

    use_own_account = ft.Checkbox("Использовать свой аккаунт", value=False, on_change=on_click_use_own_cookies)

    if os.path.exists("storage/own_cookies.json"):
        btn_text = "🔐 Cookies уже есть (если нужно заменить - кликни)"
    else:
        if use_own_account.value:
            btn_text = "🔐 Войти в аккаунт (опционально)"
        else:
            btn_text = "🔐 Войти в аккаунт (обязательно)"

    account_login_btn = ft.ElevatedButton(
        text=btn_text,
        icon=ft.icons.LOGIN,
        on_click=btn_prompt_user_login_handler, expand=True,
        tooltip=PROMPT_USER_LOGIN_HELP
    )
    account_login_btn_help_icon = ft.IconButton(
        icon=ft.icons.HELP_OUTLINE,
        tooltip="Можно использовать свой аккаунт:\n\n"
                "• Такой способ будет стабильно работать\n"
                "• Есть риск блокировки этого аккаунта\n",
        icon_size=20,
    )

    def show_message(title: str, text: str) -> None:
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(title),
            content=ft.Text(text, selectable=True),
            actions=[
                ft.TextButton("Понятно", on_click=lambda e: page.close(dlg)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.open(dlg)

    def open_curl_cookies_dialog(e=None):
        curl_field = ft.TextField(
            label="Команда curl",
            hint_text="curl 'https://www.avito.ru/...' -H '...' -b 'sessid=...; auth=1; ...'",
            multiline=True,
            min_lines=8,
            max_lines=12,
            text_size=12,
            autofocus=True,
        )
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(CURL_COOKIES_DIALOG_TITLE),
            content=ft.Column(
                [
                    ft.Text(
                        CURL_COOKIES_WARNING,
                        color=ft.colors.RED_400,
                        size=12,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(CURL_COOKIES_HOWTO, size=12),
                    curl_field,
                ],
                tight=True,
                spacing=10,
                width=700,
            ),
            actions_alignment=ft.MainAxisAlignment.END,
        )

        def save_from_curl(e):
            try:
                parsed = parse_curl_cookies(curl_field.value or "")
            except CurlCookiesError as err:
                show_message(CURL_COOKIES_INVALID_TITLE, str(err))
                return

            try:
                path = save_own_cookies(parsed)
            except OSError as err:
                show_message(
                    CURL_COOKIES_INVALID_TITLE,
                    CURL_COOKIES_SAVE_ERROR.format(err=err),
                )
                return

            page.close(dlg)
            # Раз пользователь добавил свои cookies — включаем соответствующий режим.
            # spfa и свои cookies взаимоисключающие: иначе фабрика выберет spfa.
            bypass_was_enabled = bool(use_bypass_api.value)
            use_bypass_api.value = False
            use_own_account.value = True
            on_click_use_own_cookies(None)
            page.update()
            # В логи попадает только количество, значения cookies не логируются
            logger.info(f"Cookies из curl сохранены: {len(parsed.cookies)} шт.")

            message = CURL_COOKIES_SAVED.format(
                count=len(parsed.cookies),
                path=path,
            )
            if bypass_was_enabled:
                message += "\n\nСторонний сервис cookies (spfa) отключён."
            show_message("Cookies сохранены", message)

        dlg.actions = [
            ft.TextButton("Отмена", on_click=lambda e: page.close(dlg)),
            ft.FilledButton(
                "Сохранить",
                icon=ft.icons.SAVE,
                on_click=save_from_curl,
            ),
        ]
        page.open(dlg)

    curl_cookies_btn = ft.OutlinedButton(
        text=CURL_COOKIES_BTN,
        icon=ft.icons.KEY,
        on_click=lambda e: open_curl_cookies_dialog(),
        tooltip=CURL_COOKIES_HELP,
    )

    geo = ft.TextField(label="Ограничение по городу", width=400, expand=True, text_size=12, height=40,
                       tooltip=GEO_HELP)
    seller_black_list = ft.TextField(
        label="Черный список продавцов (через Enter)",
        multiline=True,
        min_lines=1,
        max_lines=100,
        expand=True,
        tooltip=BLACK_LIST_OF_SELLER_HELP,
        text_size=12,
        height=50,
    )
    start_btn = ft.FilledButton(
        "Старт",
        on_click=start_parser,
        expand=True
    )

    stop_btn = ft.OutlinedButton(
        "Стоп",
        on_click=stop_parser,
        visible=False,
        style=ft.ButtonStyle(bgcolor=ft.colors.RED_400),
        expand=True
    )
    console_widget = ft.ListView(
        expand=True,
        spacing=2,
        auto_scroll=True,
    )

    buy_me_coffe_btn = ft.TextButton("Продвинуть разработку",
                                     on_click=lambda e: page.launch_url(DONAT_LINK),
                                     style=ft.ButtonStyle(color=ft.colors.GREEN_300), expand=True,
                                     tooltip=BUY_ME_COFFE_BTN_HELP)
    report_issue_btn = ft.TextButton("Сообщить о проблеме", on_click=lambda e: page.launch_url(
        "https://github.com/Duff89/parser_avito/issues"), style=ft.ButtonStyle(color=ft.colors.GREY), expand=True,
                                     tooltip=REPORT_ISSUE_BTN_HELP)
    ignore_ads_in_reserv = ft.Checkbox(label="Игнор-ть резервы", value=True, tooltip=IGNORE_RESERV_HELP)
    ignore_promote_ads = ft.Checkbox(label="Игнор-ть продвинутые", value=False)
    one_time_start = ft.Checkbox(label="Выключить после завершения работы", value=False, tooltip=ONE_TIME_START_HELP)
    one_file_for_link = ft.Checkbox(label="Отдельный файл для каждой ссылки", value=False,
                                    tooltip=ONE_FILE_FOR_LINK_HELP)
    parse_views = ft.Checkbox(label="Парсить просмотры", value=False,
                                    tooltip=PARSE_VIEWS_HELP)
    parse_description = ft.Checkbox(label="Парсить описание полностью", value=False,
                                    tooltip="Загружает полное описание из карточки вместо краткого анонса")
    parse_params = ft.Checkbox(label="Парсить характеристики", value=False,
                               tooltip=PARSE_PARAMS_HELP)
    parse_phone = ft.Checkbox(label="Парсить телефоны", value=False, on_change=check_api_key_exist,
                              tooltip=PARSE_PHONE_HELP)

    save_xlsx = ft.Checkbox(label="Сохранять в Excel", value=True,
                              tooltip=SAVE_XLSX_HELP)

    # Паузы и повторы
    pause_general = ft.TextField(label="Пауза в секундах между повторами", width=400, expand=True, text_size=12,
                                 height=40, tooltip=PAUSE_GENERAL_HELP)
    pause_between_links = ft.TextField(label="Пауза в секундах между каждой ссылкой", width=400, text_size=12,
                                       height=40, expand=True, tooltip=PAUSE_BETWEEN_LINKS_HELP)
    max_count_of_retry = ft.TextField(label="Макс. кол-во повторов", width=300, text_size=12, height=40, expand=True,
                                      tooltip=MAX_COUNT_OF_RETRY_HELP)
    retry_delay = ft.TextField(label="Пауза между неудачными повторами", width=300, text_size=12, height=40, expand=True,
                                      tooltip=RETRY_DELAY_HELP)
    timeout = ft.TextField(label="Таймаут для запросов", width=300, text_size=12, height=40, expand=True,
                                      tooltip=TIMEOUT_HELP)
    block_threshold = ft.TextField(label="Попыток перед разблокировкой", width=300, text_size=12, height=40, expand=True,
                                      tooltip=BLOCK_THRESHOLD_HELP)


    accordion = ft.ExpansionPanelList(
        expand_icon_color=ft.colors.GREEN_300,
        elevation=2,
        divider_color=ft.colors.GREY_700,
        controls=[
            panel(
                "🔴 Основные параметры",
                [
                    url_input,
                    ft.Row([min_price, max_price]),
                    count_page,
                ],
                expanded=True
            ),

            panel(
                "🟡 Фильтрация",
                [
                    ft.Row([keys_word_white_list, keys_word_black_list]),
                    seller_black_list,
                    ft.Row([geo,max_age]),
                    ft.Row([ignore_ads_in_reserv, ignore_promote_ads]),
                ]
            ),

            panel(
                "📨 Уведомления",
                [
                    ft.Text("Telegram", weight=ft.FontWeight.BOLD),
                    ft.Row([tg_token, tg_chat_id]),
                    ft.Row([proxy_notifier, ]),
                    ft.Row([btn_test_tg, tg_only_text]),

                    ft.Divider(),

                    ft.Text("VK", weight=ft.FontWeight.BOLD),
                    ft.Row([vk_token, vk_user_id]),
                    btn_test_vk
                ]
            ),

            panel(
                "🌐 Прокси и обход блокировок",
                [
                    ft.Container(
                        content=ft.Column([
                            # Карточка 1: Сторонний сервис
                            ft.Container(
                                content=ft.Column([
                                    ft.Row([
                                        ft.Icon(ft.icons.CLOUD, color=ft.colors.BLUE_400),
                                        ft.Text("Сторонний сервис (spfa.pro)", size=14, weight=ft.FontWeight.W_500),
                                    ]),
                                    ft.Container(
                                        content=ft.Column([
                                            ft.Row([use_bypass_api, cookies_api_key, bypass_api_key_help_icon]),
                                            purchase_cooldown,
                                        ]),
                                        margin=ft.margin.only(left=25, top=5),
                                    ),
                                ]),
                                padding=10,
                                border=ft.border.all(1, ft.colors.GREY_700),
                                border_radius=8,
                                margin=ft.margin.only(bottom=8),
                                ink=True,
                            ),

                            # Карточка 2: Мобильные прокси
                            ft.Container(
                                content=ft.Column([
                                    ft.Row([
                                        ft.Icon(ft.icons.PHONE_ANDROID, color=ft.colors.GREEN_400),
                                        ft.Text("Мобильные/серверные прокси", size=14, weight=ft.FontWeight.W_500),
                                    ]),
                                    ft.Container(
                                        content=ft.Column([
                                            ft.Row([proxy, proxy_change_ip, proxy_help_icon]),
                                        ]),
                                        margin=ft.margin.only(left=25, top=5),
                                    ),
                                ]),
                                padding=10,
                                border=ft.border.all(1, ft.colors.GREY_700),
                                border_radius=8,
                                margin=ft.margin.only(bottom=8),
                                ink=True,
                            ),

                            # Карточка 3: Свой аккаунт
                            ft.Container(
                                content=ft.Column([
                                    ft.Row([
                                        ft.Icon(ft.icons.PERSON, color=ft.colors.PURPLE_400),
                                        ft.Text("Свой аккаунт", size=14, weight=ft.FontWeight.W_500),
                                    ]),
                                    ft.Container(
                                        content=ft.Column(
                                            [
                                                use_own_account,
                                                ft.Row(
                                                    [
                                                        account_login_btn,
                                                        account_login_btn_help_icon,
                                                    ],
                                                    spacing=8,
                                                ),
                                                curl_cookies_btn,
                                            ],
                                            spacing=4,
                                        ),
                                        margin=ft.margin.only(left=25, top=5),
                                    ),
                                ]),
                                padding=10,
                                border=ft.border.all(1, ft.colors.GREY_700),
                                border_radius=8,
                                margin=ft.margin.only(bottom=8),
                                ink=True,
                            ),

                            # Кнопка помощи
                            ft.Container(
                                content=ft.Row(
                                    [proxy_btn_panel_help],
                                    alignment=ft.MainAxisAlignment.CENTER,
                                ),
                                margin=ft.margin.only(top=5),
                            ),
                        ]),
                        padding=5,
                    )
                ]
            ),

            panel(
                "⚙️ Поведение парсера",
                [
                    ft.Row([pause_general, pause_between_links, block_threshold]),
                    ft.Row([max_count_of_retry, retry_delay, timeout]),
                    ft.Row([one_time_start, one_file_for_link]),
                    ft.Row([parse_views,
                            parse_description,
                            parse_params,
                            # parse_phone пока отключён: spfa не поддерживает (PARSE_PHONE_ENABLED)
                            save_xlsx]),
                ]
            ),

            panel(
                "▶️ Запуск",
                [
                    console_widget,
                    start_btn,
                    stop_btn,
                ]
            ),
        ]
    )

    use_webdriver = ft.Checkbox(label="Использовать браузер", value=True,
                            tooltip=USE_WEBDRIVER_HELP)


    other_btn = ft.Row(
        [buy_me_coffe_btn, report_issue_btn],
        alignment=ft.MainAxisAlignment.CENTER
    )

    def start_page():
        page.add(
            ft.Column(
                [
                    other_btn,
                    accordion,
                ],
                expand=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=20
            )
        )

    set_up()
    start_page()
    logger_console_init()


if __name__ == "__main__":
    ft.app(
        target=main,
        assets_dir="assets",
    )
