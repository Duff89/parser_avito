import tempfile
import zipfile
from pathlib import Path

import pytest
from openpyxl import load_workbook

from models import Item
from parser.export.composite import CompositeResultStorage
from parser.export.excel import ExcelStorage


class _FailingStorage:
    name = "failing"

    def save(self, ads):
        raise PermissionError("Excel file is locked")


class _GoodStorage:
    name = "good"

    def __init__(self):
        self.saved = []

    def save(self, ads):
        self.saved.extend(ads)


def test_composite_raises_when_any_storage_fails():
    """Ошибка записи не должна теряться: иначе парсер пометит объявления viewed."""
    storage = CompositeResultStorage([_FailingStorage()])

    with pytest.raises(PermissionError):
        storage.save([Item(id=1)])


def test_composite_tries_every_storage_before_raising():
    good = _GoodStorage()
    storage = CompositeResultStorage([_FailingStorage(), good])

    with pytest.raises(PermissionError):
        storage.save([Item(id=1)])

    assert [ad.id for ad in good.saved] == [1]


def test_excel_save_leaves_no_temporary_files():
    with tempfile.TemporaryDirectory() as tmp_dir:
        file_path = Path(tmp_dir) / "atomic.xlsx"
        excel = ExcelStorage(file_path=file_path)

        excel.save([Item(id=1, title="Первый")])
        excel.save([Item(id=2, title="Второй")])

        workbook = load_workbook(file_path)
        assert workbook.active.max_row == 3  # заголовок + 2 строки
        assert [p.name for p in Path(tmp_dir).iterdir()] == ["atomic.xlsx"]


def test_excel_keeps_previous_rows_if_new_save_fails(monkeypatch):
    """Неудачная запись новой страницы не должна портить уже сохранённый файл."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        file_path = Path(tmp_dir) / "keep.xlsx"
        excel = ExcelStorage(file_path=file_path)
        excel.save([Item(id=1, title="Сохранённый")])

        def broken_save(workbook):
            raise OSError("disk full")

        monkeypatch.setattr(excel, "_atomic_save", broken_save)
        with pytest.raises(OSError):
            excel.save([Item(id=2, title="Потерянный")])

        workbook = load_workbook(file_path)
        assert workbook.active.max_row == 2
        assert workbook.active.cell(row=2, column=1).value == "Сохранённый"


def _write_truncated_xlsx(path):
    """Имитация файла, оборванного во время записи (как result/avito.xlsx)."""
    import zipfile

    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("docProps/app.xml", "<Properties/>")
        archive.writestr("xl/theme/theme1.xml", "<theme/>")


def test_truncated_xlsx_is_backed_up_and_recreated(tmp_path):
    path = tmp_path / "avito.xlsx"
    _write_truncated_xlsx(path)

    ExcelStorage(path)

    workbook = load_workbook(path)
    assert workbook.active.max_row == 1  # остался только заголовок

    backups = list(tmp_path.glob("avito.corrupt-*.xlsx"))
    assert len(backups) == 1
    with zipfile.ZipFile(backups[0]) as archive:
        assert "[Content_Types].xml" not in archive.namelist()
    assert not list(tmp_path.glob(".*.tmp"))


def test_empty_xlsx_is_recreated(tmp_path):
    path = tmp_path / "empty.xlsx"
    path.write_bytes(b"")

    ExcelStorage(path)

    assert load_workbook(path).active.max_row == 1


def test_save_recovers_if_file_broken_after_init(tmp_path):
    path = tmp_path / "avito.xlsx"
    excel = ExcelStorage(path)
    excel.save([Item(id=1, title="Первый")])

    # Файл испортила другая программа уже после создания ExcelStorage
    _write_truncated_xlsx(path)

    excel.save([Item(id=2, title="Второй")])

    workbook = load_workbook(path)
    values = [cell.value for cell in workbook.active[2]]
    assert values[0] == "Второй"
    assert list(tmp_path.glob("avito.corrupt-*.xlsx"))


def test_old_xlsx_without_params_column_gets_new_header(tmp_path):
    from openpyxl import Workbook

    from parser.export.excel import ExcelStorage

    path = tmp_path / "old_format.xlsx"
    old_headers = ExcelStorage.headers[:-1]  # формат 3.2.23: без «Параметры»

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(old_headers)
    sheet.append(["старое"] * len(old_headers))
    workbook.save(path)

    storage = ExcelStorage(path)
    storage.save([Item(id=1, title="Новое", params={"Площадь": "60 м²"})])

    workbook = load_workbook(path)
    sheet = workbook.active

    assert [cell.value for cell in sheet[1]] == ExcelStorage.headers
    new_row = [cell.value for cell in sheet[3]]
    assert new_row[14] == "Площадь: 60 м²"
