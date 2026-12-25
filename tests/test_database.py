import sqlite3
import tempfile
import unittest
from pathlib import Path

from topic_search.corpus import load_corpus
from topic_search.database import (ArchiveConflict, SCHEMA, add_cards, add_decision, connect, create, decisions_for_topic, import_archive,
                                   list_projects, load_records, remove_project, save_check, stats)
from topic_search.pipeline import SearchPipeline

MAPPING = {"path": "archive.sqlite", "id_field": "id", "title_field": "title", "annotation_field": "annotation",
           "annotation_origin_field": "annotation_origin", "include_annotation": True,
           "metadata_fields": {"year": "year", "program": "program"}}


def card(card_id, year, main=False, **fields):
    return {"id": card_id, "study_year": year, "is_main": main, "title_original": "Исходное название", **fields}


def archive(*projects, version="1"):
    return {"dataset_id": "test", "dataset_version": version, "projects": list(projects)}


ROBOT = {"id": "P1", "title": "Робот-уборщик", "cards": [
    card("c1", 2023, goal="Старая цель"),
    card("c2", 2025, main=True, goal="Расчёт кинематики", result="Модель", program="Мехатроника")]}
DRONE = {"id": "P2", "title": "Беспилотник", "cards": [card("c3", 2024, main=True, needs_review=True)]}


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "archive.sqlite"
        import_archive(self.db, archive(ROBOT, DRONE))

    def check(self, check_id="check-1"):
        save_check(self.db, check_id, "Новая тема", None, "bm25",
                   [{"id": "P1", "score": 2.5, "score_type": "bm25"}, {"id": "P2", "score": 1.0, "score_type": "bm25"}])

    def test_import_counts_projects_and_cards(self):
        result = stats(self.db)
        self.assertEqual((result["projects"], result["cards"], result["projects_with_text"], result["cards_need_review"]), (2, 3, 1, 1))
        self.assertEqual(result["cards_by_year"], {2023: 1, 2024: 1, 2025: 1})

    def test_record_text_comes_from_main_card_only(self):
        robot, drone = load_records(self.db)
        self.assertEqual(robot["annotation"], "Цель: Расчёт кинематики\nРезультат: Модель")
        self.assertEqual((robot["annotation_origin"], robot["program"]), ("original", "Мехатроника"))
        self.assertEqual((drone["annotation"], drone["annotation_origin"]), (None, "missing"))

    def test_synthetic_annotations_can_be_enabled_and_survive_import(self):
        with connect(self.db) as db:
            db.execute("ALTER TABLE project ADD COLUMN annotation TEXT")
            db.execute("ALTER TABLE project ADD COLUMN annotation_source TEXT")
            db.execute("UPDATE project SET annotation = ?, annotation_source = ? WHERE id = 'P1'",
                       ("Lidar navigation", "llm_card_fields"))
        import_archive(self.db, archive(ROBOT, DRONE))
        self.assertEqual(load_corpus(MAPPING, self.root), load_corpus(
            {**MAPPING, "include_synthetic_annotations": False}, self.root))
        original = load_corpus(MAPPING, self.root)
        robot = original.topics[0]
        self.assertEqual(robot.annotation_origin, "original")
        self.assertNotIn("Lidar navigation", robot.text)
        self.assertEqual(SearchPipeline(original).search("lidar")["hits"], [])
        self.assertEqual([hit["id"] for hit in SearchPipeline(original).search("кинематики")["hits"]], ["P1"])

        corpus = load_corpus({**MAPPING, "include_synthetic_annotations": True}, self.root)
        robot, drone = corpus.topics
        self.assertEqual(robot.annotation_origin, "generated")
        self.assertTrue(robot.annotation.startswith("Lidar navigation\n"))
        self.assertIn(ROBOT["cards"][1]["goal"], robot.text)
        self.assertIsNone(drone.annotation)
        self.assertEqual([hit["id"] for hit in SearchPipeline(corpus).search("lidar")["hits"]], ["P1"])

    def test_enabling_synthetic_annotations_supports_legacy_archives(self):
        self.assertEqual(load_corpus(MAPPING, self.root), load_corpus(
            {**MAPPING, "include_synthetic_annotations": True}, self.root))

    def test_synthetic_annotations_switch_requires_a_boolean(self):
        with self.assertRaisesRegex(ValueError, "include_synthetic_annotations must be boolean"):
            load_corpus({**MAPPING, "include_synthetic_annotations": "false"}, self.root)

    def test_search_over_database_finds_card_text_and_every_year(self):
        pipeline = SearchPipeline(load_corpus(MAPPING, self.root), candidate_limit=5, top_k=5)
        self.assertEqual([h["id"] for h in pipeline.search("кинематики")["hits"]], ["P1"])
        for year, expected in ((2023, ["P1"]), (2025, ["P1"]), (2024, [])):
            hits = pipeline.search("уборщик", filters={"year": [year, str(year)]})["hits"]
            self.assertEqual([h["id"] for h in hits], expected)

    def test_reimport_updates_and_keeps_decisions(self):
        self.check()
        add_decision(self.db, "check-1", "P1", "analog")
        renamed = {**ROBOT, "title": "Робот", "cards": [card("c1", 2023, main=True, goal="Новая цель"), card("c2", 2025)]}
        import_archive(self.db, archive(renamed, version="2"))
        robot = load_records(self.db)[0]
        self.assertEqual((robot["title"], robot["annotation"]), ("Робот", "Цель: Новая цель"))
        self.assertEqual(stats(self.db)["projects"], 2)
        self.assertEqual(decisions_for_topic(self.db, "Новая тема")["P1"]["verdict"], "analog")

    def test_invalid_import_changes_nothing(self):
        two_main = {"id": "P3", "title": "Тема", "cards": [card("c8", 2024, main=True), card("c9", 2024, main=True)]}
        no_main = {"id": "P3", "title": "Тема", "cards": [card("c8", 2024)]}
        bad_year = {"id": "P3", "title": "Тема", "cards": [card("c8", "2024/2025", main=True)]}
        stolen = {"id": "P3", "title": "Тема", "cards": [card("c3", 2024, main=True)]}
        before = stats(self.db)
        for broken in (two_main, no_main, bad_year, stolen, {"id": "P3", "title": " ", "cards": []}):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                import_archive(self.db, archive(ROBOT, broken))
        with self.assertRaises(ValueError):
            import_archive(self.db, archive(ROBOT, ROBOT))
        self.assertEqual(stats(self.db), before)

    def test_latest_decision_wins_and_history_stays(self):
        self.check()
        add_decision(self.db, "check-1", "P1", "analog", "похоже")
        add_decision(self.db, "check-1", "P1", "development", "  ")
        decision = decisions_for_topic(self.db, "Новая тема")
        self.assertEqual(list(decision), ["P1"])
        self.assertEqual((decision["P1"]["verdict"], decision["P1"]["comment"]), ("development", None))
        self.assertEqual(stats(self.db)["decisions"], 2)

    def test_decision_follows_the_topic_to_its_next_checks(self):
        self.check("check-1")
        self.check("check-1")  # repeated saving of one check changes nothing
        add_decision(self.db, "check-1", "P1", "analog")
        self.check("check-2")
        self.assertEqual(decisions_for_topic(self.db, " новая ТЕМА. ")["P1"]["verdict"], "analog")
        add_decision(self.db, "check-2", "P1", "not_analog")
        self.assertEqual(decisions_for_topic(self.db, "Новая тема")["P1"]["verdict"], "not_analog")
        self.assertEqual(decisions_for_topic(self.db, "Другая тема"), {})
        self.assertEqual(stats(self.db)["checks"], 2)

    def test_decision_requires_known_verdict_and_found_project(self):
        self.check()
        for arguments in (("check-1", "P1", "duplicate"), ("check-1", "P9", "analog"), ("missing", "P1", "analog")):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                add_decision(self.db, *arguments)
        self.assertEqual(stats(self.db)["decisions"], 0)

    def test_failed_check_is_not_saved_partly(self):
        with self.assertRaises(sqlite3.IntegrityError):
            save_check(self.db, "check-2", "Тема", None, "bm25", [{"id": "нет такого", "score": 1.0, "score_type": "bm25"}])
        self.assertEqual(stats(self.db)["checks"], 0)

    def test_new_cards_make_projects_join_known_ones_or_repeat(self):
        cards = [{"title": "Новый проект", "study_year": 2026, "goal": "Цель"}, {"title": "новыи проект.", "study_year": 2026},
                 {"title": "Беспилотник", "study_year": 2026, "goal": "Летать"}, {"title": "Исходное название", "study_year": 2023}]
        expected = [("project", "P003"), ("repeat", "P003"), ("card", "P2"), ("repeat", "P1")]
        for dry_run in (True, False):
            report = add_cards(self.db, cards, "test.xlsx", dry_run=dry_run)
            self.assertEqual([(r["kind"], r["project_id"]) for r in report], expected)
            self.assertEqual(stats(self.db)["projects"], 2 if dry_run else 3)
        records = {r["id"]: r for r in load_records(self.db)}
        self.assertEqual((records["P2"]["annotation"], records["P2"]["year"]), ("Цель: Летать", [2024, 2026]))  # the first text becomes the main one
        self.assertEqual(records["P1"]["annotation"], "Цель: Расчёт кинематики\nРезультат: Модель")
        self.assertEqual([r["kind"] for r in add_cards(self.db, cards, "test.xlsx")], ["repeat"] * 4)

    def test_repeat_with_a_fuller_text_fills_the_added_card(self):
        cards = [{"title": "Робот-манипулятор", "study_year": 2025, "result": "Чертежи", "program": "Мехатроника"},
                 {"title": "Робот-манипулятор", "study_year": 2025, "goal": "Эскизный проект", "result": "Чертежи и модель"},
                 {"title": "Робот-манипулятор", "study_year": 2025, "goal": "Проект"}]
        for dry_run in (True, False):
            report = add_cards(self.db, cards, "test.xlsx", dry_run=dry_run)
            self.assertEqual([(r["kind"], r["fuller"]) for r in report], [("project", False), ("repeat", True), ("repeat", False)])
        record = {r["id"]: r for r in load_records(self.db)}[report[0]["project_id"]]
        self.assertEqual((record["annotation"], record["program"]), ("Цель: Эскизный проект\nРезультат: Чертежи и модель", "Мехатроника"))
        self.assertEqual(stats(self.db)["cards"], 4)
        original = {"title": "Исходное название", "study_year": 2023, "goal": "Гораздо более подробная цель проекта " * 5}
        self.assertEqual(add_cards(self.db, [original], "test.xlsx")[0]["fuller"], False)  # the original archive does not change
        self.assertEqual({r["id"]: r for r in load_records(self.db)}["P1"]["annotation"], "Цель: Расчёт кинематики\nРезультат: Модель")

    def test_card_without_text_gives_way_to_a_fuller_repeat(self):
        report = add_cards(self.db, [{"title": "Дрон", "study_year": 2025}, {"title": "Дрон", "study_year": 2026},
                                     {"title": "Дрон", "study_year": 2026, "goal": "Доставка"}], "test.xlsx")
        self.assertEqual([r["fuller"] for r in report], [False, False, True])
        self.assertEqual({r["id"]: r for r in load_records(self.db)}[report[0]["project_id"]]["annotation"], "Цель: Доставка")

    def test_invalid_cards_add_nothing(self):
        good = {"title": "Хорошая тема", "study_year": 2026}
        for bad in ({"title": "!!!"}, {"study_year": "2026"}, {"study_year": 26}, {"goal": 1}, {"work_type": "я" * 101}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                add_cards(self.db, [good, {**good, **bad}], "test.xlsx")
        self.assertEqual(stats(self.db)["projects"], 2)

    def test_only_additions_without_decisions_can_be_removed(self):
        add_cards(self.db, [{"title": "Новая тема", "study_year": 2026}, {"title": "Другая тема", "study_year": 2026}], "site")
        hits = [{"id": i, "score": 1.0, "score_type": "bm25"} for i in ("P003", "P004", "P1")]
        save_check(self.db, "check", "Тема", None, "bm25", hits)
        add_decision(self.db, "check", "P003", "analog")
        self.assertEqual({p["id"]: p["removable"] for p in list_projects(self.db)}, {"P1": None, "P2": None, "P003": None, "P004": "project"})
        for project in ("P1", "P003"):
            with self.assertRaises(ArchiveConflict):
                remove_project(self.db, project)
        remove_project(self.db, "P004")
        with self.assertRaises(LookupError):
            remove_project(self.db, "P004")
        self.assertEqual(stats(self.db)["projects"], 3)

    def test_cards_added_to_an_original_project_are_removed_without_it(self):
        add_cards(self.db, [{"title": "Беспилотник", "study_year": 2026, "goal": "Ошибочная цель"}], "wrong.xlsx")
        self.assertEqual([p["removable"] for p in list_projects(self.db)], ["cards", None])
        remove_project(self.db, "P2")
        drone = next(r for r in load_records(self.db) if r["id"] == "P2")
        self.assertEqual((drone["annotation"], drone["year"]), (None, [2024]))

    def test_older_database_is_upgraded_with_its_data(self):
        old = self.root / "old.sqlite"
        connection = sqlite3.connect(old)
        schema = SCHEMA.read_text(encoding="utf-8")
        start = schema.index("CHECK (needs_review IN (0, 1))") + len("CHECK (needs_review IN (0, 1))")
        connection.executescript(schema[:start] + schema[schema.index(") STRICT;", start) - 1:] + "PRAGMA user_version = 1;")
        connection.execute("INSERT INTO project (id, title) VALUES ('P1', 'Старый проект')")
        connection.execute("INSERT INTO card (id, project_id, is_main, study_year, title_original) VALUES ('c', 'P1', 1, 2023, 'Старый проект')")
        connection.commit()
        connection.close()
        self.assertEqual([(p["title"], p["removable"]) for p in list_projects(old)], [("Старый проект", None)])
        self.assertEqual(add_cards(old, [{"title": "Новый", "study_year": 2026}], "site")[0]["project_id"], "P002")

    def test_v2_upgrade_preserves_projects_and_creates_embedding_table(self):
        with connect(self.db) as db:
            db.execute("DROP TABLE project_embedding")
            db.execute("PRAGMA user_version = 2")
        self.assertEqual(len(load_records(self.db)), 2)
        with connect(self.db) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM project_embedding").fetchone()[0], 0)

    def test_empty_archive_accepts_cards(self):
        path = self.root / "new" / "archive.sqlite"
        create(path)
        self.assertEqual(add_cards(path, [{"title": "Первый проект", "study_year": 2026}], "table.xlsx")[0]["project_id"], "P001")

    def test_missing_file_and_foreign_schema_are_rejected(self):
        with self.assertRaises(FileNotFoundError):
            load_records(self.root / "absent.sqlite")
        self.assertFalse((self.root / "absent.sqlite").exists())
        other = self.root / "other.sqlite"
        connection = sqlite3.connect(other)
        connection.execute("PRAGMA user_version = 99")
        connection.close()
        with self.assertRaisesRegex(ValueError, "schema version 99"):
            with connect(other):
                pass


if __name__ == "__main__":
    unittest.main()
