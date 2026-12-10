"""Read project cards from an Excel file and make a template for new ones."""

import io
import re
import warnings
import zipfile

from topic_search.database import too_long

MAX_BYTES, MAX_UNPACKED, MAX_ROWS = 10 * 1024 * 1024, 100 * 1024 * 1024, 5000
HEADER_ROWS = 10  # the table header is looked for in the first rows of each sheet

# Field -> accepted column names, the preferred first. Some tables keep texts in the «Извлечено» columns
# and only mark with 1 the columns named after the fields.
COLUMNS = {
    "study_year": ("учебный год", "год"),
    "title": ("название проекта", "название", "полное название", "тема"),
    "goal": ("извлечено: цель", "цель"),
    "result": ("извлечено: результат", "планируемый результат", "требуемый результат", "результат"),
    "description": ("извлечено: описание", "описание", "описание работы"),
    "criteria": ("извлечено: критерии", "критерии оценки", "критерии приёмки", "критерии"),
    "program": ("образовательная программа", "программа"),
    "work_type": ("тип работы", "тип проводимых работ"),
    "complexity": ("уровень сложности", "сложность"),
}
TEMPLATE = (("Учебный год", 14), ("Название проекта", 50), ("Цель", 45), ("Планируемый результат", 45), ("Описание", 60),
            ("Критерии оценки", 40), ("Образовательная программа", 30), ("Тип работы", 20), ("Уровень сложности", 14))
EXAMPLE = ("2026/2027", "Пример: сервис бронирования аудиторий", "Упростить поиск свободных аудиторий", "Работающий веб-сервис",
           "Студенты и сотрудники видят свободные аудитории и бронируют их.", "Сервис открыт для пользователей", None, "Прикладной", "B")
PERSON = re.compile(r"[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:вича|вичу|вичем|вич|вна|вны|вне|вной)")


class ExcelError(ValueError):
    """The file cannot be read; the message is for the user."""


def study_year(value):
    """First year of 2024/2025, 2024-2025, 2024/25 or 2024; None if this is not a year."""
    match = re.fullmatch(r"\s*(\d{4})(?:\.0)?(?:\s*[/–—-]\s*(\d{2}|\d{4}))?\s*", str(value if value is not None else ""))
    return int(match[1]) if match and 1990 <= int(match[1]) <= 2100 else None


def clean(value):
    """Text of a cell, or None. Numbers are marks, not text; people's names and contacts are dropped."""
    if not isinstance(value, str):
        return None
    text = re.split(r"Организация:|Заказчик:|Руководитель проекта", value)[0]
    text = re.sub(r"\s+", " ", PERSON.sub(" ", text)).strip(" '\"`‘’—-")
    return None if re.fullmatch(r"[\d.,%]*", text) else text


def _header(sheet):
    for number, row in enumerate(sheet.iter_rows(max_row=HEADER_ROWS, values_only=True), 1):
        names = {re.sub(r"\s+", " ", v).strip().lower(): n for n, v in reversed(list(enumerate(row))) if isinstance(v, str)}
        found = {field: [names[c] for c in columns if c in names] for field, columns in COLUMNS.items()}
        if found["study_year"] and found["title"]:
            return number, found
    return None


def read_cards(data):
    """Cards and problems of the first suitable sheet. A problem is {"row", "message"}; such rows are left out."""
    from openpyxl import load_workbook
    if len(data) > MAX_BYTES:
        raise ExcelError("Файл больше 10 МБ.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            if sum(item.file_size for item in package.infolist()) > MAX_UNPACKED:
                raise ExcelError("Файл слишком велик после распаковки.")
        warnings.filterwarnings("ignore", module="openpyxl")  # formatting it does not support is of no use here
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ExcelError:
        raise
    except Exception as error:  # openpyxl raises many kinds of errors on a damaged file
        raise ExcelError("Не удалось прочитать файл. Нужна таблица Excel в формате .xlsx.") from error
    try:
        sheet, place = next(((s, h) for s in book.worksheets if (h := _header(s))), (None, None))
        if sheet is None:
            raise ExcelError("В таблице нет столбцов «Учебный год» и «Название проекта». Скачайте шаблон и заполните его.")
        header, columns = place
        cards, problems = [], []
        for number, row in enumerate(sheet.iter_rows(min_row=header + 1, values_only=True), header + 1):
            if all(v is None or not str(v).strip() for v in row):
                continue
            if len(cards) + len(problems) >= MAX_ROWS:
                raise ExcelError(f"В таблице больше {MAX_ROWS} строк. Разделите её на части.")
            def cells(field):
                return [row[c] for c in columns[field] if c < len(row)]
            title = next((t for t in map(clean, cells("title")) if t), None)
            year = next((y for y in map(study_year, cells("study_year")) if y), None)
            if title and title.startswith("Пример:"):
                continue
            if not title or not any(c.isalpha() for c in title):
                problems.append({"row": number, "message": "Нет названия проекта."})
            elif len(title) > 500:
                problems.append({"row": number, "message": "Название длиннее 500 символов."})
            elif year is None:
                problems.append({"row": number, "message": "Не понятен учебный год. Нужно, например, 2026/2027."})
            else:
                texts = {f: next((t for t in map(clean, cells(f)) if t), None) for f in COLUMNS if f not in ("title", "study_year")}
                if long := too_long(texts):
                    problems.append({"row": number, "message": f"Слишком длинный текст в столбце «{COLUMNS[long][-1].capitalize()}»."})
                    continue
                cards.append({"title": title.rstrip(" ."), "study_year": year, "source_location": f"строка {number}", **texts})
        return cards, problems
    finally:
        book.close()


def template():
    """An empty table with the expected columns and one example row, as file bytes."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    book = Workbook()
    sheet = book.active
    sheet.title = "Проекты"
    for column, ((name, width), example) in enumerate(zip(TEMPLATE, EXAMPLE), 1):
        head, cell = sheet.cell(1, column, name), sheet.cell(2, column, example)
        head.font = Font(name="Arial", bold=True, color="FFFFFF")
        head.fill = PatternFill("solid", start_color="204C97")
        head.alignment = cell.alignment = Alignment(wrap_text=True, vertical="top")
        cell.font = Font(name="Arial", italic=True, color="666666")
        sheet.column_dimensions[head.column_letter].width = width
    sheet.freeze_panes = "A2"
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()
