from pathlib import Path
from threading import Lock
from datetime import datetime
import io
import os
import zipfile

from openpyxl import Workbook, load_workbook
from loguru import logger
from tzlocal import get_localzone

from parser.export.base import ResultStorage
from models import Item

class ExcelStorage(ResultStorage):
    """
    Сохранение результатов парсинга в XLSX
    """
    name = "excel"
    headers = [
        "Название",
        "Цена",
        "URL",
        "Описание",
        "Дата публикации",
        "Продавец",
        "Адрес",
        "Адрес пользователя",
        "Координаты",
        "Изображения",
        "Поднято",
        "Просмотры (всего)",
        "Просмотры (сегодня)",
        "Телефон",
        "Параметры"
    ]

    def __init__(self, file_path: Path):
        self.file_path = file_path

        # создаём директорию
        self.file_path.parent.mkdir(parents=True, exist_ok=True)

        # lock для потокобезопасной записи
        self._lock = Lock()

        # создаём файл, если его нет
        if not self.file_path.exists():
            self._create_file()
        else:
            self._validate_existing_file()

    def _new_workbook(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Data"
        sheet.append(self.headers)
        return workbook

    def _create_file(self) -> None:
        self._atomic_save(self._new_workbook())

    def _validate_existing_file(self) -> None:
        """
        Проверяем, что файл действительно открывается как xlsx.

        Прерванная запись (или файл от старой версии парсера) оставляет
        «обрезанный» zip, который потом валит каждое сохранение
        KeyError: "There is no item named '[Content_Types].xml'".

        Читаем через bytes: на Windows открытый openpyxl'ом файл нельзя
        переименовать, а нам нужно уметь заменить повреждённый файл.
        """
        try:
            data = self.file_path.read_bytes()
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                    raise KeyError(
                        "There is no item named '[Content_Types].xml' in the archive"
                    )
        except Exception as err:
            self._recover_corrupted_file(err)

    def _load_or_recover(self):
        try:
            data = self.file_path.read_bytes()
            return load_workbook(io.BytesIO(data))
        except Exception as err:
            self._recover_corrupted_file(err)
            return self._new_workbook()

    def _recover_corrupted_file(self, err: Exception) -> None:
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        backup = self.file_path.with_name(
            f"{self.file_path.stem}.corrupt-{stamp}{self.file_path.suffix}"
        )
        backed_up = True
        try:
            os.replace(self.file_path, backup)
        except OSError as rename_err:
            backed_up = False
            logger.error(
                f"Повреждённый файл {self.file_path} не удалось переименовать: {rename_err}"
            )
            try:
                self.file_path.unlink()
            except OSError:
                raise RuntimeError(
                    f"Файл результатов {self.file_path} повреждён и не может быть "
                    "перезаписан. Закройте его в Excel и запустите парсинг снова."
                ) from err

        if backed_up:
            logger.warning(
                f"Файл результатов {self.file_path.name} повреждён ({err}). "
                f"Он сохранён как {backup.name}, создаю новый."
            )
        else:
            logger.warning(
                f"Файл результатов {self.file_path.name} повреждён ({err}) "
                "и был удалён, создаю новый."
            )
        self._create_file()

    def _atomic_save(self, workbook) -> None:
        """
        Пишем во временный файл рядом и подменяем основной одной операцией.
        Иначе прерывание записи (диск, Ctrl+C, kill) оставляет битый xlsx
        и теряются все ранее сохранённые страницы.
        """
        tmp_path = self.file_path.with_name(f".{self.file_path.name}.tmp")
        try:
            workbook.save(tmp_path)
            os.replace(tmp_path, self.file_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _get_ad_time(ad: Item):
        if not ad.sortTimeStamp:
            return ""
        try:
            return (
                datetime
                .fromtimestamp(ad.sortTimeStamp / 1000, tz=get_localzone())
                .replace(tzinfo=None)
            )
        except Exception:
            return ""

    @staticmethod
    def _get_item_coords(ad: Item) -> str:
        if ad.coords and isinstance(ad.coords, dict):
            lat = ad.coords.get("lat")
            lng = ad.coords.get("lng")
            if lat is not None and lng is not None:
                return f"{lat};{lng}"
        return ""

    @staticmethod
    def _get_item_address_user(ad: Item) -> str:
        if ad.coords and isinstance(ad.coords, dict) and "address_user" in ad.coords:
            return str(ad.coords["address_user"] or "")
        return ""

    @staticmethod
    def _get_largest_image_url(img) -> str:
        try:
            if not getattr(img, "root", None):
                return ""
            def _calc_dim(k: str) -> int:
                parts = k.split("x")
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    return int(parts[0]) * int(parts[1])
                return 0
            best_key = max(img.root.keys(), key=_calc_dim)
            return str(img.root[best_key])
        except Exception as err:
            logger.error(f"При определении лучшего изображения ошибка: {err}")
            return ""

    @staticmethod
    def excel_safe(value):
        # Formula Injection fix
        if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    def _ensure_headers(self, sheet) -> None:
        """
        Дописывает в существующий файл колонки, которых в нём ещё нет.

        Например, в 3.2.23 было 14 колонок: без миграции новые строки писали
        «Параметры» в безымянную 15-ю колонку, а старые оставались с 14.
        """
        existing = [cell.value for cell in sheet[1]]
        if existing[: len(self.headers)] == list(self.headers):
            return

        added = []
        for header in self.headers:
            if header not in existing:
                existing.append(header)
                sheet.cell(row=1, column=len(existing), value=header)
                added.append(header)

        if added:
            logger.info(
                f"В файл результатов добавлены новые колонки: {', '.join(added)}"
            )

    def save(self, ads: list[Item]) -> None:
        if not ads:
            return

        with self._lock:
            workbook = self._load_or_recover()
            sheet = workbook.active
            self._ensure_headers(sheet)

            for ad in ads:
                images_urls = [
                    self._get_largest_image_url(img)
                    for img in (ad.images or [])
                ]

                price_value = (
                    ad.priceDetailed.value
                    if (ad.priceDetailed and getattr(ad.priceDetailed, "value", None) is not None)
                    else 0
                )

                url_path = ad.urlPath or ""
                if not url_path.startswith("/") and url_path:
                    url_path = f"/{url_path}"
                item_url = f"https://www.avito.ru{url_path}" if url_path else ""

                seller_val = getattr(ad, "sellerName", None) or getattr(ad, "sellerId", "")
                if getattr(ad, "sellerName", None) and getattr(ad, "sellerId", None) and ad.sellerName != ad.sellerId:
                    seller_val = f"{ad.sellerName} ({ad.sellerId})"

                row = [
                    self.excel_safe(ad.title),
                    price_value,
                    self.excel_safe(item_url),
                    self.excel_safe(ad.description),
                    self._get_ad_time(ad),
                    self.excel_safe(seller_val),
                    self.excel_safe(ad.location.name if ad.location else ""),
                    self.excel_safe(self._get_item_address_user(ad)),
                    self.excel_safe(self._get_item_coords(ad)),
                    self.excel_safe(";".join(images_urls)),
                    "Да" if ad.isPromotion else "Нет",
                    ad.total_views if ad.total_views is not None else "",
                    ad.today_views if ad.today_views is not None else "",
                    self.excel_safe(ad.phone or ""),
                    self.excel_safe(
                        "; ".join(f"{k}: {v}" for k, v in ad.params.items())
                        if isinstance(getattr(ad, "params", None), dict)
                        else (ad.params or "")
                    ),
                ]

                sheet.append(row)

            self._atomic_save(workbook)



