import tempfile
import unittest
from pathlib import Path

from topic_search.corpus import from_records, load_corpus
from topic_search.database import import_archive, stats
from topic_search.pipeline import ROOT, SearchPipeline

try:
    from fastapi.testclient import TestClient
    from topic_search.api import XLSX, create_app
    from topic_search.excel import read_cards
    from tests.test_excel import table
except ImportError:
    TestClient = None

RETRIEVAL_TYPE = {"bm25": "bm25", "dense": "cosine", "hybrid": "rrf"}
MAPPING = {"id_field": "id", "title_field": "title", "annotation_field": "annotation",
           "annotation_origin_field": "origin",
           "metadata_fields": {"year": "year", "department": "department", "source_url": "url"}}
RECORDS = [
    {"id": "a", "title": "Устойчивость банков", "annotation": "Описание", "origin": "generated",
     "year": 2026, "department": "Финансы", "url": "https://example.org/a"},
    {"id": "b", "title": "Устойчивость российских банков к кризисам", "annotation": None,
     "year": "2025", "department": "Финансы", "url": "javascript:alert(1)"},
    {"id": "c", "title": "Информационная система лаборатории", "annotation": "Текст",
     "year": 2026, "department": "Информатика", "url": None},
]


def assert_contract(case, result, query):
    """Mirror of frontend/src/api.ts validateResult."""
    hits = result["hits"]
    case.assertEqual(result["api_version"], "1.0")
    case.assertEqual(result["query"], query)
    expected = "reranker_logit" if result["reranker_enabled"] else RETRIEVAL_TYPE[result["method"]]
    case.assertEqual(result["score_type"], expected)
    case.assertEqual(len(hits), result["candidate_count"])
    case.assertLessEqual(result["candidate_count"], min(result["candidate_limit"], result["eligible_documents"]))
    case.assertLessEqual(result["eligible_documents"], result["corpus_size"])
    case.assertEqual(result["status"] == "results", bool(hits))
    case.assertEqual(result["empty_reason"] is None, bool(hits))
    case.assertIn(result["empty_reason"], (None, "filters_or_exclusions", "no_candidates"))
    case.assertEqual(len({h["id"] for h in hits}), len(hits))
    for index, hit in enumerate(hits):
        case.assertEqual(hit["score_type"], result["score_type"])
        case.assertEqual(hit["retrieval_score_type"], RETRIEVAL_TYPE[result["method"]])
        case.assertEqual(hit["annotation"] is None, hit["annotation_origin"] == "missing")
        case.assertEqual(set(hit["metadata"]), {"year", "department", "program", "work_type", "source_url"})
        if index:
            case.assertLessEqual(hit["score"], hits[index - 1]["score"])


@unittest.skipIf(TestClient is None, "Install requirements-api.txt for API tests")
class ApiTests(unittest.TestCase):
    def setUp(self):
        pipeline = SearchPipeline(from_records(RECORDS, MAPPING), candidate_limit=50, top_k=5)
        self.client = TestClient(create_app(pipeline=pipeline, dataset=("test", "1")), raise_server_exceptions=False)

    def search(self, title, annotation=None, department=None, year=None):
        body = {"title": title, "annotation": annotation, "filters": {"department": department, "year": year}}
        return self.client.post("/api/v1/search", json=body)

    def test_project_announced_in_two_years_matches_both(self):
        records = [{"id": "a", "title": "Робот", "annotation": None, "year": [2023, 2025]}]
        pipeline = SearchPipeline(from_records(records, MAPPING), candidate_limit=50, top_k=5)
        self.client = TestClient(create_app(pipeline=pipeline, dataset=("test", "1")), raise_server_exceptions=False)
        self.assertEqual(self.client.get("/api/v1/filters").json()["years"], [2023, 2025])
        for year, found in ((2023, 1), (2024, 0), (2025, 1)):
            result = self.search("Робот", year=year).json()
            self.assertEqual(result["candidate_count"], found)
            self.assertTrue(all(hit["metadata"]["year"] == year for hit in result["hits"]))
        self.assertEqual(self.search("Робот").json()["hits"][0]["metadata"]["year"], 2025)

    def test_filters(self):
        response = self.client.get("/api/v1/filters")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {
            "api_version": "1.0", "dataset_id": "test", "dataset_version": "1", "corpus_size": 3,
            "departments": ["Информатика", "Финансы"], "years": [2025, 2026],
            "score_type": "bm25", "candidate_limit": 50, "decisions_enabled": False})

    def test_search_matches_contract(self):
        response = self.search("  Устойчивость банков ", annotation="   ")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        result = response.json()
        query = {"title": "Устойчивость банков", "annotation": None, "filters": {"department": None, "year": None}}
        assert_contract(self, result, query)
        self.assertEqual([h["id"] for h in result["hits"]], ["a", "b"])
        first, second = result["hits"]
        self.assertEqual((first["annotation"], first["annotation_origin"]), ("Описание", "generated"))
        self.assertEqual(first["metadata"]["source_url"], "https://example.org/a")
        self.assertEqual((second["annotation"], second["annotation_origin"]), (None, "missing"))
        self.assertEqual(second["metadata"]["year"], 2025)
        self.assertIsNone(second["metadata"]["source_url"])
        self.assertEqual((result["dataset_id"], result["pipeline_version"]), ("test", "bm25"))

    def test_filters_apply_and_string_years_match(self):
        result = self.search("Устойчивость банков", year=2025).json()
        assert_contract(self, result, {"title": "Устойчивость банков", "annotation": None,
                                       "filters": {"department": None, "year": 2025}})
        self.assertEqual(([h["id"] for h in result["hits"]], result["eligible_documents"]), (["b"], 1))
        empty = self.search("Устойчивость банков", department="Физика").json()
        self.assertEqual((empty["status"], empty["empty_reason"], empty["hits"]), ("empty", "filters_or_exclusions", []))
        none = self.search("Квантовая хромодинамика").json()
        self.assertEqual((none["empty_reason"], none["candidate_count"]), ("no_candidates", 0))

    def test_invalid_requests(self):
        cases = [({"title": "!!!"}, "title"), ({"title": "x" * 501}, "title"),
                 ({"title": "тема", "annotation": "x" * 3499}, "annotation"),
                 ({"title": "тема", "filters": {"year": True}}, "filters.year"),
                 ({"title": "тема", "filters": {"year": "2026"}}, "filters.year"),
                 ({"title": "тема", "filters": {"faculty": "x"}}, "filters"),
                 ({"title": "тема", "extra": 1}, None), ({}, "title")]
        for body, field in cases:
            with self.subTest(body=body):
                response = self.client.post("/api/v1/search", json=body)
                self.assertEqual(response.status_code, 422)
                payload = response.json()
                self.assertEqual((payload["error"]["code"], payload["error"]["field"]), ("invalid_request", field))
                self.assertTrue(payload["error"]["message"])
        broken = self.client.post("/api/v1/search", content=b"{", headers={"Content-Type": "application/json"})
        self.assertEqual((broken.status_code, broken.json()["error"]["field"]), (422, None))
        not_utf8 = self.client.post("/api/v1/search", content=b'{"title":"\xff"}',
                                    headers={"Content-Type": "application/json"})
        self.assertEqual((not_utf8.status_code, not_utf8.json()["error"]["code"]), (422, "invalid_request"))

    def test_unconfigured_filter_field_rejected(self):
        pipeline = SearchPipeline(from_records(RECORDS, {**MAPPING, "metadata_fields": {}}), candidate_limit=5, top_k=5)
        client = TestClient(create_app(pipeline=pipeline))
        response = client.post("/api/v1/search", json={"title": "тема", "filters": {"department": "Финансы"}})
        self.assertEqual((response.status_code, response.json()["error"]["field"]), (422, "filters.department"))

    def test_no_trailing_slash_redirect(self):
        response = self.client.get("/api/v1/filters/", follow_redirects=False)
        self.assertEqual(response.status_code, 404)

    def test_load_failure_returns_503(self):
        with self.assertLogs("topic_search.api", "ERROR"):
            client = TestClient(create_app("configs/missing-profile.json"))
        for response in (client.get("/api/v1/filters"), client.post("/api/v1/search", json={"title": "тема"})):
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["code"], "search_unavailable")

    def test_threshold_profile_rejected(self):
        pipeline = SearchPipeline(from_records(RECORDS, MAPPING), candidate_limit=5, top_k=5,
                                  threshold={"score_type": "bm25", "value": 1})
        with self.assertLogs("topic_search.api", "ERROR"):
            app = create_app(pipeline=pipeline)
        self.assertEqual(TestClient(app).get("/api/v1/filters").status_code, 503)

    def test_internal_error_hides_details(self):
        pipeline = SearchPipeline(from_records(RECORDS, MAPPING), candidate_limit=5, top_k=5)
        pipeline.search = lambda *args, **kwargs: 1 / 0
        client = TestClient(create_app(pipeline=pipeline), raise_server_exceptions=False)
        with self.assertLogs("topic_search.api", "ERROR"):
            response = client.post("/api/v1/search", json={"title": "тема"})
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (500, "internal_error"))
        self.assertNotIn("ZeroDivision", response.text)

    def decision_client(self, folder):
        path = Path(folder) / "archive.sqlite"
        if not path.exists():
            import_archive(path, {"dataset_id": "test", "dataset_version": "1", "projects": [
                {"id": f"P{n}", "title": title, "cards": [{"id": f"c{n}", "study_year": 2025, "is_main": True, "title_original": title}]}
                for n, title in enumerate(("Робот-уборщик", "Мобильный робот"))]})
        def reload():
            return SearchPipeline(load_corpus({**MAPPING, "path": "archive.sqlite", "annotation_origin_field": "annotation_origin",
                                               "metadata_fields": {"year": "year"}}, folder), candidate_limit=5, top_k=5)
        return TestClient(create_app(pipeline=reload(), archive=path, reload=reload), raise_server_exceptions=False), path

    def test_decision_is_saved_and_shown_in_later_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            self.client, path = self.decision_client(folder)
            self.assertTrue(self.client.get("/api/v1/filters").json()["decisions_enabled"])
            check = self.search("Робот для склада").json()
            self.assertEqual([h["decision"] for h in check["hits"]], [None, None])
            self.assertEqual(stats(path)["checks"], 0)  # a check without a decision leaves no trace
            body = {"search_id": check["search_id"], "project_id": "P1", "verdict": "development", "comment": " другой этап "}
            saved = self.client.post("/api/v1/decisions", json=body)
            self.assertEqual((saved.status_code, saved.json()["project_id"]), (200, "P1"))
            self.assertEqual((saved.json()["decision"]["verdict"], saved.json()["decision"]["comment"]), ("development", "другой этап"))
            self.client, _ = self.decision_client(folder)  # the service was restarted
            found = {h["id"]: h["decision"] for h in self.search("робот для СКЛАДА").json()["hits"]}
            self.assertEqual((found["P1"]["verdict"], found["P0"]), ("development", None))
            self.assertTrue(all(h["decision"] is None for h in self.search("Робот для завода").json()["hits"]))
            self.assertEqual((stats(path)["checks"], stats(path)["decisions"]), (1, 1))

    def test_wrong_decisions_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            self.client, path = self.decision_client(folder)
            good = {"search_id": self.search("Мобильный уборщик").json()["search_id"], "project_id": "P1", "verdict": "analog"}
            for change, status, code, field in (
                    ({"verdict": "duplicate"}, 422, "invalid_request", "verdict"), ({"comment": "я" * 1001}, 422, "invalid_request", "comment"),
                    ({"project_id": "P9"}, 422, "invalid_request", "project_id"), ({"search_id": "old"}, 404, "check_not_found", None)):
                with self.subTest(change=change):
                    response = self.client.post("/api/v1/decisions", json={**good, **change})
                    self.assertEqual((response.status_code, response.json()["error"]["code"], response.json()["error"]["field"]), (status, code, field))
            self.assertEqual(stats(path)["decisions"], 0)

    def test_decisions_need_an_archive(self):
        response = self.client.post("/api/v1/decisions", json={"search_id": "x", "project_id": "a", "verdict": "analog"})
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (503, "decisions_unavailable"))

    def test_damaged_archive_does_not_stop_search(self):
        with tempfile.TemporaryDirectory() as folder:
            self.client, path = self.decision_client(folder)
            path.write_bytes(b"damaged")
            with self.assertLogs("topic_search.api", "ERROR"):
                self.assertEqual(self.search("Робот").status_code, 200)

    def test_added_project_is_found_at_once_and_can_be_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            self.client, path = self.decision_client(folder)
            body = {"title": " Сервис бронирования аудиторий ", "year": 2026, "goal": "Найти свободное место"}
            added = self.client.post("/api/v1/projects", json=body).json()
            self.assertEqual((added["project_id"], added["new_project"]), ("P002", True))
            self.assertEqual([h["id"] for h in self.search("бронирования").json()["hits"]], ["P002"])
            self.assertEqual(self.client.get("/api/v1/filters").json()["years"], [2025, 2026])
            listed = {p["id"]: p for p in self.client.get("/api/v1/projects").json()["projects"]}
            self.assertEqual((listed["P002"]["goal"], listed["P002"]["removable"], listed["P0"]["removable"]), ("Найти свободное место", "project", None))
            again = self.client.post("/api/v1/projects", json={**body, "title": "сервис бронирования аудиторий!"})
            self.assertEqual((again.status_code, again.json()["error"]["code"]), (409, "already_exists"))
            later = self.client.post("/api/v1/projects", json={**body, "year": 2027}).json()
            self.assertEqual((later["project_id"], later["new_project"]), ("P002", False))
            self.assertEqual(self.client.delete("/api/v1/projects/P002").status_code, 200)
            self.assertEqual(self.search("бронирования").json()["hits"], [])
            for project, status in (("P002", 404), ("P0", 409)):
                self.assertEqual(self.client.delete(f"/api/v1/projects/{project}").status_code, status)

    def test_wrong_projects_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            self.client, path = self.decision_client(folder)
            good = {"title": "Новая тема", "year": 2026}
            for change, field in (({"title": "!!!"}, "title"), ({"year": 26}, "year"), ({"year": "2026"}, "year"), ({"goal": "я" * 3501}, "goal"),
                                  ({"program": "я" * 301}, "program"), ({"extra": 1}, None)):
                with self.subTest(change=change):
                    response = self.client.post("/api/v1/projects", json={**good, **change})
                    self.assertEqual((response.status_code, response.json()["error"]["field"]), (422, field))
            self.assertEqual(stats(path)["projects"], 2)

    def test_excel_is_previewed_before_it_is_imported(self):
        with tempfile.TemporaryDirectory() as folder:
            self.client, path = self.decision_client(folder)
            data = table([["Учебный год", "Название проекта", "Цель"], ["2026/2027", "Дрон-курьер", "Доставка"], ["2025/2026", "мобильный РОБОТ", None],
                          ["2026/2027", "Мобильный робот", None], ["потом", "Без года", None],
                          ["2026/2027", "Дрон-курьер", "Доставка посылок"]])
            def send(query="", **extra):
                return self.client.post("/api/v1/import" + query, **{"content": data, "headers": {"content-type": XLSX}, **extra})
            preview = send().json()
            self.assertEqual([preview[k] for k in ("applied", "new_projects", "new_cards", "repeats", "fuller_texts", "problems")], [False, 1, 1, 2, 1, 1])
            self.assertEqual((preview["new_titles"], preview["problem_rows"][0]["row"]), (["Дрон-курьер"], 5))
            self.assertEqual(stats(path)["projects"], 2)
            self.assertTrue(send("?apply=true&name=новые.xlsx").json()["applied"])
            self.assertEqual([h["title"] for h in self.search("курьер").json()["hits"]], ["Дрон-курьер"])
            self.assertEqual((stats(path)["projects"], stats(path)["cards"]), (3, 4))
            self.assertEqual([send("?apply=true").json()[k] for k in ("repeats", "fuller_texts")], [4, 0])
            self.assertEqual(stats(path)["cards"], 4)
            for extra in ({"content": b"not a table"}, {"headers": {"content-type": "text/plain"}}, {"content": table([["Имя"], ["Тема"]])}):
                response = send(**extra)
                self.assertEqual((response.status_code, response.json()["error"]["field"]), (422, "file"))

    def test_template_can_be_imported_back(self):
        response = self.client.get("/api/v1/import/template")
        self.assertEqual((response.status_code, response.headers["content-type"]), (200, XLSX))
        self.assertEqual(read_cards(response.content), ([], []))  # the example row is not a project

    def test_archive_pages_need_an_archive(self):
        for method, path in (("get", "projects"), ("delete", "projects/a")):
            response = getattr(self.client, method)(f"/api/v1/{path}")
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (503, "archive_unavailable"))

    def test_serves_frontend_build(self):
        cache = ROOT / ".cache" / "tests"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            (Path(directory) / "index.html").write_text("<!doctype html><title>app</title>", encoding="utf-8")
            pipeline = SearchPipeline(from_records(RECORDS, MAPPING), candidate_limit=5, top_k=5)
            client = TestClient(create_app(pipeline=pipeline, frontend_dist=directory))
            self.assertIn("<title>app</title>", client.get("/").text)
            self.assertEqual(client.get("/api/v1/filters").status_code, 200)


if __name__ == "__main__":
    unittest.main()
