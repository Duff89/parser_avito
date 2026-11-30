# Настройки config.toml

Все параметры читаются из секции `[avito]` файла `config.toml` (см. `config.example.toml`).
Неизвестные/устаревшие ключи при загрузке игнорируются, поэтому старый конфиг не ломает запуск.

## Что парсить

| Ключ | По умолчанию | Описание |
|---|---|---|
| `urls` | — | Список ссылок Avito |
| `count` | `1` | Сколько страниц парсить по каждой ссылке |
| `keys_word_white_list` | `[]` | Обязательные слова |
| `keys_word_black_list` | `[]` | Стоп-слова |
| `seller_black_list` | `[]` | Чёрный список продавцов |
| `min_price` / `max_price` | `0` / `999999999` | Диапазон цены |
| `geo` | `""` | Подстрока адреса |
| `max_age` | `86400` | Максимальный возраст объявления, сек (`0` — не фильтровать) |
| `ignore_reserv` | `true` | Пропускать забронированные |
| `ignore_promotion` | `false` | Пропускать продвинутые |

## Дополнительные данные

| Ключ | По умолчанию | Описание |
|---|---|---|
| `parse_views` | `false` | Просмотры (total/today) из карточки объявления |
| `parse_description` | `false` | Полное описание из карточки вместо анонса |
| `parse_params` | `false` | Характеристики объявления (колонка `Параметры` в Excel) |
| `parse_phone` | `false` | Телефоны. **Пока не работает**: spfa не отдаёт данные, код отключён флагом `PARSE_PHONE_ENABLED` |
| `save_xlsx` | `true` | Сохранение в `result/*.xlsx` |
| `output_dir` | `result` | Каталог результатов |
| `one_file_for_link` | `false` | Отдельный файл на каждую ссылку |

## Уведомления

| Ключ | По умолчанию | Описание |
|---|---|---|
| `tg_token`, `tg_chat_id` | — | Telegram |
| `vk_token`, `vk_user_id` | — | VK |
| `tg_only_text` | `false` | Отправлять только текст без фото |
| `proxy_notifier` | `""` | Прокси для уведомлений |

## Обход блокировок

| Ключ | По умолчанию | Описание |
|---|---|---|
| `proxy_string` | `""` | `user:pass@host:port` |
| `proxy_change_url` | `""` | URL смены IP (мобильный прокси) |
| `use_webdriver` | `true` | Использовать браузер (Playwright) для обхода блокировок |
| `use_bypass_api` | `false` | Покупать cookies через spfa |
| `cookies_api_key` | `""` | Ключ spfa |
| `purchase_cooldown` | `600` | Не покупать cookies чаще, сек |
| `use_own_cookies` | `false` | Свои cookies из `storage/own_cookies.json` (можно вставить cookies из curl в GUI) |
| `block_threshold` | `3` | Сколько блокировок подряд терпеть до смены IP/cookies |
| `max_count_of_retry` | `5` | Попыток на запрос |
| `retry_delay` | `5` | Пауза между попытками, сек |
| `timeout` | `20` | Таймаут запроса, сек |

## Режим работы и логи

| Ключ | По умолчанию | Описание |
|---|---|---|
| `one_time_start` | `false` | Завершиться после одного прохода |
| `pause_general` | `60` | Пауза между проходами в GUI, сек |
| `pause_between_links` | `5` | Пауза между ссылками, сек |
| `log_retention_days` | `5` | Хранить логи, дней |
| `log_max_files` | `10` | Максимум файлов логов |
| `debug_mode` | `0` | Отладка |

## Секреты

`config.toml` добавлен в `.gitignore`, но исторически отслеживается git.
Перед коммитом проверяйте, что `proxy_string`, `proxy_change_url`, `cookies_api_key`,
`tg_token`, `vk_token` пустые: релизный workflow отдельно валит сборку, если они заполнены.
Рабочий шаблон — `config.example.toml`.
