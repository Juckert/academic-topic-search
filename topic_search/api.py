"""HTTP wrapper over SearchPipeline that implements docs/API_CONTRACT.md.

The ASGI entry point is topic_search.asgi:app; see docs/DEPLOY.md.
"""

import json
import logging
import sqlite3
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

from topic_search import database, excel
from topic_search.pipeline import ROOT, SearchPipeline

API_VERSION = "1.0"
API_PREFIX = "/api/v1"
TITLE_LIMIT, ANNOTATION_LIMIT, COMMENT_LIMIT = 500, 3498, 1000
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LISTED = 100  # how many titles and problems of an imported table are listed
RECENT_CHECKS = 500  # checks kept in memory, waiting for a possible decision
METADATA_KEYS = ("year", "department", "program", "work_type", "source_url")
log = logging.getLogger("topic_search.api")


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department: StrictStr | None = Field(default=None, min_length=1, max_length=300)
    year: StrictInt | None = Field(default=None, ge=1900, le=2200)


def valid_title(value):
    value = value.strip()
    if not any(char.isalnum() for char in value) or len(value) > TITLE_LIMIT:
        raise ValueError("invalid title")
    return value


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: StrictStr
    annotation: StrictStr | None = None
    filters: Filters = Filters()

    _title = field_validator("title")(valid_title)

    @field_validator("annotation")
    @classmethod
    def _annotation(cls, value):
        value = value.strip() if value is not None else None
        if value and len(value) > ANNOTATION_LIMIT:
            raise ValueError("annotation too long")
        return value or None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search_id: StrictStr = Field(min_length=1, max_length=128)
    project_id: StrictStr = Field(min_length=1, max_length=128)
    verdict: Literal[database.VERDICTS]
    comment: StrictStr | None = Field(default=None, max_length=COMMENT_LIMIT)


def optional_text(name):
    return Field(default=None, max_length=database.TEXT_LIMITS[name])


class ProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: StrictStr
    year: StrictInt = Field(ge=1990, le=2100)
    goal: StrictStr | None = optional_text("goal")
    result: StrictStr | None = optional_text("result")
    description: StrictStr | None = optional_text("description")
    program: StrictStr | None = optional_text("program")

    _title = field_validator("title")(valid_title)


MESSAGES = {
    "title": f"Введите название темы: до {TITLE_LIMIT} символов, хотя бы одна буква или цифра.",
    "annotation": f"Проверьте длину аннотации: до {ANNOTATION_LIMIT} символов.",
    "filters": "Проверьте значения фильтров.",
    "verdict": "Неизвестное решение.",
    "comment": f"Проверьте длину комментария: до {COMMENT_LIMIT} символов.",
    "year": "Проверьте учебный год.",
    **{name: "Слишком длинный текст." for name in ("goal", "result", "description", "program")},
    None: "Некорректный запрос.",
}


def error(status, code, message, field=None):
    return JSONResponse({"api_version": API_VERSION, "error": {"code": code, "message": message, "field": field}},
                        status_code=status)


def _year(value):
    if type(value) is str and value.strip().isdigit():
        value = int(value.strip())
    return value if type(value) is int and 1900 <= value <= 2200 else None


def _years(value):
    """All valid years of a record: a project may be announced more than once."""
    return [year for year in map(_year, value if isinstance(value, list) else [value]) if year is not None]


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _url(value):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    ok = parts.scheme in ("http", "https") and parts.hostname and parts.username is None and parts.password is None
    return value.strip() if ok else None


def public_metadata(metadata, year=None):
    """Bring corpus metadata to the contract: all five keys, one year as a number, URLs validated.

    A project announced in several years shows the requested one, otherwise the latest.
    """
    years = _years(metadata.get("year"))
    return {"year": year if year in years else max(years, default=None), "department": _text(metadata.get("department")),
            "program": _text(metadata.get("program")), "work_type": _text(metadata.get("work_type")),
            "source_url": _url(metadata.get("source_url"))}


def dataset_info(config_path):
    profile = json.loads((ROOT / config_path).read_text(encoding="utf-8-sig"))
    corpus = json.loads((ROOT / profile["corpus_config"]).read_text(encoding="utf-8-sig"))
    return (str(corpus.get("dataset_id") or Path(corpus["path"]).stem),
            str(corpus.get("dataset_version") or "unversioned"))


def archive_path(config_path):
    """The SQLite archive of a profile, or None if the corpus is a plain file and cannot keep decisions."""
    profile = json.loads((ROOT / config_path).read_text(encoding="utf-8-sig"))
    path = ROOT / json.loads((ROOT / profile["corpus_config"]).read_text(encoding="utf-8-sig"))["path"]
    return path if path.suffix.lower() in database.SUFFIXES else None


def pipeline_version(pipeline):
    configured = getattr(pipeline, "config", {}).get("pipeline_version")
    return configured or pipeline.method + ("+rerank" if pipeline.reranker is not None else "")


def create_app(config_path="configs/search.json", *, device=None, pipeline=None, dataset=None, frontend_dist=None, archive=None, reload=None):
    """Build the app. The pipeline is created once; a load failure is logged and answered with 503.

    archive: SQLite file with the projects; found from the profile unless a ready pipeline is passed.
    reload: makes a pipeline over the changed archive; by default the profile is loaded again.
    """
    state = {"pipeline": None, "dataset": dataset or ("topics", "unversioned")}
    try:
        if pipeline is None:
            pipeline = SearchPipeline.from_config(config_path, device=device)
            state["dataset"] = dataset or dataset_info(config_path)
            archive = archive or archive_path(config_path)
        if pipeline.threshold is not None:
            raise ValueError("The API returns the full candidate pool; set threshold to null in the profile")
        state["pipeline"] = pipeline
        log.info("Search profile %s loaded: %s documents, method %s", config_path, len(pipeline.docs), pipeline.method)
    except Exception:
        log.exception("Search pipeline failed to load; API answers 503")
    lock = threading.Lock()
    recent = OrderedDict()  # search_id -> what the check found; saved to the archive only with a decision

    app = FastAPI(title="Academic Topic Search API", docs_url=None, redoc_url=None, openapi_url=None)
    app.router.redirect_slashes = False

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(API_PREFIX):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        loc = next((e["loc"][1:] for e in exc.errors() if len(e.get("loc", ())) > 1 and e["loc"][0] == "body"), ())
        field = ".".join(str(part) for part in loc if isinstance(part, str)) or None
        if field not in ("filters.department", "filters.year", *MESSAGES):
            field = "filters" if field and field.startswith("filters") else None
        return error(422, "invalid_request", MESSAGES[field.split(".")[0] if field else None], field)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        # FastAPI answers 400 for a body it cannot decode (e.g. not UTF-8); the contract uses 422.
        if exc.status_code == 400 and request.url.path.startswith(API_PREFIX):
            return error(422, "invalid_request", MESSAGES[None])
        return await http_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def internal(request, exc):
        log.exception("Unhandled error on %s", request.url.path)
        return error(500, "internal_error", "Внутренняя ошибка сервера. Повторите попытку.")

    def unavailable():
        return error(503, "search_unavailable", "Поиск временно недоступен: корпус или модель не загружены.")

    @app.get(API_PREFIX + "/filters")
    def filters():
        search = state["pipeline"]
        if search is None:
            return unavailable()
        values = [public_metadata(doc.metadata) for doc in search.docs.values()]
        return {"api_version": API_VERSION, "dataset_id": state["dataset"][0], "dataset_version": state["dataset"][1],
                "corpus_size": len(search.docs),
                "departments": sorted({m["department"] for m in values if m["department"] is not None}),
                "years": sorted({year for doc in search.docs.values() for year in _years(doc.metadata.get("year"))}),
                "score_type": search.score_type, "candidate_limit": search.candidate_limit,
                "decisions_enabled": archive is not None}

    @app.post(API_PREFIX + "/search")
    def search(body: SearchRequest):
        search = state["pipeline"]
        if search is None:
            return unavailable()
        selected = {}
        for name, value in (("department", body.filters.department), ("year", body.filters.year)):
            if value is None:
                continue
            if name not in search.corpus.metadata_fields:
                return error(422, "invalid_request", MESSAGES["filters"], "filters." + name)
            # CSV corpora store years as strings; match both representations.
            selected[name] = [value, str(value)] if name == "year" else value
        text = body.title + ("\n\n" + body.annotation if body.annotation else "")
        with lock:
            result = search.search(text, top_k=search.candidate_limit, filters=selected)
        decisions, search_id = {}, uuid.uuid4().hex
        if archive is not None:
            try:
                decisions = database.decisions_for_topic(archive, body.title)
            except (OSError, ValueError, sqlite3.Error):
                log.exception("Decisions are unavailable; the search goes on without them")
            with lock:
                recent[search_id] = {"title": body.title, "annotation": body.annotation, "method": pipeline_version(search),
                                     "hits": result["hits"]}
                while len(recent) > RECENT_CHECKS:
                    recent.popitem(last=False)
        hits = [{"id": hit["id"], "title": hit["title"],
                 "annotation": search.docs[hit["id"]].annotation,
                 "annotation_origin": search.docs[hit["id"]].annotation_origin,
                 "metadata": public_metadata(hit["metadata"], body.filters.year),
                 "similarity": hit["similarity"], "decision": decisions.get(hit["id"]),
                 "score": hit["score"], "score_type": hit["score_type"],
                 "retrieval_score": hit["retrieval_score"], "retrieval_score_type": hit["retrieval_score_type"]}
                for hit in result["hits"]]
        return {"api_version": API_VERSION, "search_id": search_id,
                "query": {"title": body.title, "annotation": body.annotation,
                          "filters": {"department": body.filters.department, "year": body.filters.year}},
                "method": result["method"], "reranker_enabled": result["reranker_enabled"],
                "score_type": result["score_type"],
                "dataset_id": state["dataset"][0], "dataset_version": state["dataset"][1],
                "pipeline_version": pipeline_version(search),
                "corpus_size": result["corpus_size"], "eligible_documents": result["eligible_documents"],
                "candidate_limit": search.candidate_limit, "candidate_count": len(hits),
                "status": result["status"], "empty_reason": result["empty_reason"], "hits": hits}

    @app.post(API_PREFIX + "/decisions")
    def decide(body: DecisionRequest):
        if archive is None:
            return error(503, "decisions_unavailable", "Решения не сохраняются: архив не подключён.")
        with lock:
            check = recent.get(body.search_id)
        if check is None:
            return error(404, "check_not_found", "Проверка устарела. Повторите поиск и примите решение снова.")
        if all(hit["id"] != body.project_id for hit in check["hits"]):
            return error(422, "invalid_request", "Этой работы нет среди найденных.", "project_id")
        database.save_check(archive, body.search_id, **check)
        decision = database.add_decision(archive, body.search_id, body.project_id, body.verdict, body.comment)
        return {"api_version": API_VERSION, "project_id": body.project_id, "decision": decision}

    def no_archive():
        return error(503, "archive_unavailable", "Архив не подключён.")

    def change_archive(change):
        """Change the archive and let the search see it at once."""
        with lock:
            result = change()
            try:
                state["pipeline"] = (reload or state["pipeline"].refreshed)()
            except Exception:
                log.exception("The archive has changed, but the search will see it only after a restart")
        return result

    @app.get(API_PREFIX + "/projects")
    def projects():
        if archive is None:
            return no_archive()
        return {"api_version": API_VERSION, "projects": database.list_projects(archive)}

    @app.post(API_PREFIX + "/projects")
    def add_project(body: ProjectRequest):
        if archive is None or state["pipeline"] is None:
            return no_archive()
        card = {**body.model_dump(exclude={"year"}), "study_year": body.year}
        added = change_archive(lambda: database.add_cards(archive, [card], "Добавлено на сайте", fill=False))[0]
        if added["kind"] == "repeat":
            return error(409, "already_exists", "Проект с таким названием за этот учебный год уже есть в архиве.", "title")
        return {"api_version": API_VERSION, "project_id": added["project_id"], "new_project": added["kind"] == "project"}

    @app.delete(API_PREFIX + "/projects/{project_id}")
    def remove_project(project_id: str):
        if archive is None or state["pipeline"] is None:
            return no_archive()
        try:
            change_archive(lambda: database.remove_project(archive, project_id))
        except LookupError:
            return error(404, "project_not_found", "Такого проекта в архиве нет.")
        except database.ArchiveConflict as conflict:
            return error(409, "cannot_remove", str(conflict))
        return {"api_version": API_VERSION, "project_id": project_id}

    @app.get(API_PREFIX + "/import/template")
    def import_template():
        return Response(excel.template(), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="projects.xlsx"'})

    def import_table(data, name, apply):
        try:
            cards, problems = excel.read_cards(data)
        except excel.ExcelError as failure:
            return error(422, "invalid_request", str(failure), "file")
        def add():
            return database.add_cards(archive, cards, name, dry_run=not apply)
        report = change_archive(add) if apply and cards else add()
        titles = {kind: [item["title"] for item in report if item["kind"] == kind] for kind in ("project", "card", "repeat")}
        return {"api_version": API_VERSION, "applied": apply, "new_projects": len(titles["project"]), "new_cards": len(titles["card"]),
                "repeats": len(titles["repeat"]), "fuller_texts": sum(item["fuller"] for item in report), "problems": len(problems),
                "new_titles": titles["project"][:LISTED], "problem_rows": problems[:LISTED]}

    # The type is checked because a browser never sends it to another site without asking that site first.
    @app.post(API_PREFIX + "/import")
    async def import_cards(request: Request, name: str = Query(default="Таблица Excel", min_length=1, max_length=200), apply: bool = False):
        if archive is None or state["pipeline"] is None:
            return no_archive()
        if request.headers.get("content-type") != XLSX:
            return error(422, "invalid_request", "Нужна таблица Excel в формате .xlsx.", "file")
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > excel.MAX_BYTES:
                return error(422, "invalid_request", "Файл больше 10 МБ.", "file")
        return await run_in_threadpool(import_table, bytes(data), name, apply)

    if frontend_dist is not None:
        dist = Path(frontend_dist)
        if (dist / "index.html").is_file():
            app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
            log.info("Serving frontend from %s", dist)
        else:
            log.warning("Frontend build not found in %s; only the API is served", dist)
    return app
