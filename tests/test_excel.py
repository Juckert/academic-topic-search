import importlib.util
import io
import unittest

AVAILABLE = importlib.util.find_spec("openpyxl") is not None


def table(*sheets):
    """File bytes of a workbook; every argument is a list of rows."""
    from openpyxl import Workbook
    book = Workbook()
    book.remove(book.active)
    for number, rows in enumerate(sheets):
        sheet = book.create_sheet(f"Лист {number}")
        for row in rows:
            sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


@unittest.skipUnless(AVAILABLE, "Install requirements-api.txt for Excel tests")
class ExcelTests(unittest.TestCase):
    def read(self, *sheets):
        from topic_search.excel import read_cards
        return read_cards(table(*sheets))

    def test_study_years(self):
        from topic_search.excel import study_year
        for value in ("2024/2025", "2024-2025", "2024/25", " 2024 ", 2024, 2024.0):
            self.assertEqual(study_year(value), 2024, value)
        for value in (None, "", "скоро", 24, "1812", "2024 год"):
            self.assertIsNone(study_year(value), value)

    def test_template_columns(self):
        cards, problems = self.read([["Учебный год", "Название проекта", "Цель", "Планируемый результат", "Образовательная программа"],
                                     ["2026/2027", " Робот. ", "Ездить", None, "Мехатроника"], [None, "  ", None, None, None]])
        self.assertEqual(problems, [])
        self.assertEqual({k: v for k, v in cards[0].items() if v}, {"title": "Робот", "study_year": 2026, "goal": "Ездить", "program": "Мехатроника",
                                                                    "source_location": "строка 2"})

    def test_texts_are_preferred_to_marks(self):
        cards, _ = self.read([["Сводка"]], [["Отчёт"], ["Год", "Название проекта", "Цель", "Образовательная программа", "Извлечено: цель"],
                                             ["2024/2025", "Робот", 1, 1, "Настоящая цель"], ["2024/2025", "Дрон", 1, 0, None]])
        self.assertEqual([(c["title"], c["goal"], c["program"], c["source_location"]) for c in cards],
                         [("Робот", "Настоящая цель", None, "строка 3"), ("Дрон", None, None, "строка 4")])

    def test_names_and_contacts_are_dropped(self):
        cards, _ = self.read([["Год", "Название", "Описание"], [2024, "Робот", "Собрать робота. Куратор Иванов  Иван Иванович помогает. Заказчик: Завод"]])
        self.assertEqual(cards[0]["description"], "Собрать робота. Куратор помогает.")

    def test_bad_rows_are_reported_and_left_out(self):
        cards, problems = self.read([["Год", "Название", "Тип работы"], [2024, None, "x"], ["?", "Тема", None], [2024, "я" * 501, None], [2024, "Тема", "я" * 101], [2024, "Хорошая тема", None]])
        self.assertEqual([c["title"] for c in cards], ["Хорошая тема"])
        self.assertEqual([p["row"] for p in problems], [2, 3, 4, 5])

    def test_unreadable_files(self):
        from topic_search.excel import MAX_BYTES, ExcelError, read_cards
        for data in (b"", b"text", b"PK\x03\x04 damaged", b"0" * (MAX_BYTES + 1)):
            with self.assertRaises(ExcelError):
                read_cards(data)
        with self.assertRaisesRegex(ExcelError, "столбцов"):
            self.read([["Имя", "Возраст"], ["а", 1]])


if __name__ == "__main__":
    unittest.main()
