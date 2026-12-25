"""SQLite archive of projects, their source cards, topic checks and expert decisions.

python -m topic_search.database import projects.json
python -m topic_search.database add projects.xlsx [--dry-run]
python -m topic_search.database stats

The tables are described in schema.sql and embeddings.sql, the import format in docs/DATABASE.md.
"""

import argparse
import json
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from baseline.search import tokenize

SCHEMA_VERSION = 3
# How to bring an older database up to date, by its version.
EMBEDDINGS = Path(__file__).with_name("embeddings.sql").read_text(encoding="utf-8")
MIGRATIONS = {
    1: "ALTER TABLE card ADD COLUMN added_at TEXT;",
    2: EMBEDDINGS,
}
SCHEMA = Path(__file__).with_name("schema.sql")
SUFFIXES = (".sqlite", ".sqlite3", ".db")
VERDICTS = ("analog", "development", "not_analog")
TEXT_FIELDS = ("goal", "result", "description")
# Optional texts of a card and their greatest length: longer ones would not fit into the search response.
TEXT_LIMITS = {"goal": 3500, "result": 3500, "description": 3500, "criteria": 3500, "program": 300, "work_type": 100, "complexity": 100}
CARD_FIELDS = ("id", "project_id", "is_main", "study_year", "title_original", "goal", "result", "description", "criteria",
               "program", "work_type", "complexity", "source", "source_location", "needs_review")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect(path, *, create=False):
    """Open the database for one transaction: commit on success, roll back on error, always close."""
    path = Path(path)
    if not create and not path.is_file():
        raise FileNotFoundError(f"Database not found: {path}")
    connection = sqlite3.connect(path, timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and create:
            # executescript commits on its own, so the schema goes in together with its version.
            schema = SCHEMA.read_text(encoding="utf-8") + "\n" + EMBEDDINGS
            connection.executescript(f"BEGIN;{schema}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;")
            version = SCHEMA_VERSION
        while version in MIGRATIONS:
            connection.executescript(f"BEGIN;{MIGRATIONS[version]}PRAGMA user_version = {version + 1};COMMIT;")
            version += 1
        if version != SCHEMA_VERSION:
            raise ValueError(f"Database schema version {version}, expected {SCHEMA_VERSION}")
        with connection:
            yield connection
    finally:
        connection.close()


class ArchiveConflict(ValueError):
    """The change contradicts the archive; the message is for the user."""


def title_key(title):
    """Titles with the same key belong to one project. Scanned cards often lose the breve of «й»."""
    return " ".join(tokenize(title)).replace("й", "и")


def too_long(fields):
    """The first text that exceeds its limit, or None."""
    return next((name for name, limit in TEXT_LIMITS.items() if len(fields.get(name) or "") > limit), None)


def _text(value, where):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{where}: text or null required")
    return value.strip() or None


def _card(card, project_id, is_main):
    where = f"Card {card.get('id')}"
    year = card.get("study_year")
    if type(year) is not int:
        raise ValueError(f"{where}: study_year must be an integer, the first year of 2024/2025")
    row = {name: _text(card.get(name), where) for name in CARD_FIELDS if name not in ("is_main", "study_year", "needs_review")}
    if not row["id"] or not row["title_original"]:
        raise ValueError(f"{where}: id and title_original required")
    return {**row, "project_id": project_id, "is_main": int(is_main), "study_year": year, "needs_review": int(bool(card.get("needs_review")))}


def create(path, dataset_id="projects", dataset_version="1"):
    """Make an empty archive."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path, create=True) as db:
        db.execute("INSERT INTO dataset VALUES (1, ?, ?, ?)", (dataset_id, dataset_version, now()))


def import_archive(path, data):
    """Create the database or update it. Existing checks and decisions are kept; nothing is deleted."""
    if not isinstance(data, dict):
        raise ValueError("The import file must hold a JSON object")
    projects = data.get("projects")
    dataset = (_text(data.get("dataset_id"), "dataset_id"), _text(data.get("dataset_version"), "dataset_version"))
    if not all(dataset) or not isinstance(projects, list) or not projects:
        raise ValueError("dataset_id, dataset_version and a nonempty list of projects required")
    project_rows, card_rows, project_ids, card_ids = [], [], set(), set()
    for project in projects:
        project_id, title = _text(project.get("id"), "Project id"), _text(project.get("title"), "Project title")
        if not project_id or not title or project_id in project_ids:
            raise ValueError(f"Project {project_id}: unique id and title required")
        project_ids.add(project_id)
        cards = project.get("cards")
        if not isinstance(cards, list) or not cards:
            raise ValueError(f"Project {project_id}: at least one card required")
        main = [bool(card.get("is_main")) for card in cards]
        if sum(main) != 1:
            raise ValueError(f"Project {project_id}: exactly one main card required")
        rows = [_card(card, project_id, flag) for card, flag in zip(cards, main)]
        for row in rows:
            if row["id"] in card_ids:
                raise ValueError(f"Duplicate card id {row['id']}")
            card_ids.add(row["id"])
        project_rows.append({"id": project_id, "title": title, "actual_result": _text(project.get("actual_result"), f"Project {project_id}")})
        card_rows += rows

    columns, values = ", ".join(CARD_FIELDS), ", ".join(":" + name for name in CARD_FIELDS)
    updates = ", ".join(f"{name} = excluded.{name}" for name in CARD_FIELDS if name != "id")
    with connect(path, create=True) as db:
        db.execute("""INSERT INTO dataset VALUES (1, ?, ?, ?) ON CONFLICT (only_row) DO UPDATE
                      SET id = excluded.id, version = excluded.version, imported_at = excluded.imported_at""", (*dataset, now()))
        db.executemany("""INSERT INTO project (id, title, actual_result) VALUES (:id, :title, :actual_result) ON CONFLICT (id) DO UPDATE
                          SET title = excluded.title, actual_result = coalesce(excluded.actual_result, actual_result)""", project_rows)
        # The main card may change, and a project may have only one at any moment.
        db.executemany("UPDATE card SET is_main = 0 WHERE project_id = :id", project_rows)
        db.executemany("UPDATE card SET is_main = 0 WHERE id = :id", card_rows)
        db.executemany(f"INSERT INTO card ({columns}) VALUES ({values}) ON CONFLICT (id) DO UPDATE SET {updates}", card_rows)
        orphans = [r[0] for r in db.execute("SELECT id FROM project WHERE id NOT IN (SELECT project_id FROM card WHERE is_main = 1)")]
        if orphans:
            raise ValueError(f"Projects left without a main card: {', '.join(orphans)}")


def load_records(path, *, include_synthetic_annotations=False):
    """Load main card text and optionally include synthetic project annotations."""
    if type(include_synthetic_annotations) is not bool:
        raise ValueError("include_synthetic_annotations must be boolean")
    labels = {"goal": "Цель", "result": "Результат", "description": "Описание"}
    with connect(path) as db:
        years = {}
        for row in db.execute("SELECT DISTINCT project_id, study_year FROM card ORDER BY study_year"):
            years.setdefault(row["project_id"], []).append(row["study_year"])
        annotation_column = "NULL AS annotation"
        if include_synthetic_annotations:
            columns = {column["name"] for column in db.execute("PRAGMA table_info(project)")}
            if "annotation" in columns:
                annotation_column = "p.annotation"
        rows = db.execute(f"""SELECT p.id, p.title, {annotation_column},
                                    c.goal, c.result, c.description, c.program, c.work_type
                             FROM project AS p JOIN card AS c ON c.project_id = p.id AND c.is_main = 1 ORDER BY p.id""").fetchall()
    records = []
    for row in rows:
        synthetic = (row["annotation"] or "").strip()
        parts = [f"{labels[name]}: {row[name]}" for name in TEXT_FIELDS if row[name]]
        if synthetic:
            parts.insert(0, synthetic)
        annotation = "\n".join(parts) or None
        origin = "generated" if synthetic else ("original" if annotation else "missing")
        records.append({"id": row["id"], "title": row["title"], "annotation": annotation,
                        "annotation_origin": origin, "year": years[row["id"]],
                        "department": None, "program": row["program"], "work_type": row["work_type"], "source_url": None})
    return records


def fullness(card):
    """How much a card says about its project."""
    return sum(len(card[name] or "") for name in TEXT_FIELDS)


def add_cards(path, cards, source, *, dry_run=False, fill=True):
    """Add cards: dicts with title, study_year and optional card fields. Returns what each of them became.

    A card with a known title joins that project, unless the project already has a card of that year.
    kind: "project" — a new project, "card" — another year of a known project, "repeat" — already in the archive.
    One project is often announced in several copies of a card that lost different parts when scanned.
    So with fill a repeat gives its texts to the added card of that year if it says more ("fuller": True);
    fields the repeat lacks keep their values.
    The original archive does not change.
    """
    rows = []
    for card in cards:
        title, where = _text(card.get("title"), "title"), f"Card {card.get('title')!r}"
        year = card.get("study_year")
        if not title or not title_key(title) or len(title) > 500:
            raise ValueError(f"{where}: a title of at most 500 characters required")
        if type(year) is not int or not 1990 <= year <= 2100:
            raise ValueError(f"{where}: study_year must be a year")
        fields = {name: _text(card.get(name), where) for name in TEXT_LIMITS}
        if too_long(fields):
            raise ValueError(f"{where}: {too_long(fields)} is too long")
        rows.append({"title": title, "study_year": year, "source_location": _text(card.get("source_location"), where), **fields})

    with connect(path) as db:
        known, years, main_text, year_cards = {}, {}, {}, {}
        for row in db.execute("SELECT p.id, p.title, c.id AS card_id, c.title_original, c.study_year, c.is_main, c.goal, c.result, "
                              "c.description, c.added_at FROM project AS p JOIN card AS c ON c.project_id = p.id ORDER BY p.id"):
            known.setdefault(title_key(row["title"]), row["id"])
            known.setdefault(title_key(row["title_original"]), row["id"])
            years.setdefault(row["id"], set()).add(row["study_year"])
            year_cards.setdefault((row["id"], row["study_year"]), []).append(
                {"id": row["card_id"], "added": row["added_at"] is not None, "size": fullness(row)})
            if row["is_main"]:
                main_text[row["id"]] = any(row[name] for name in TEXT_FIELDS)
        number = max((int(i[1:]) for i in years if re.fullmatch("P[0-9]+", i)), default=0)
        report = []
        for row in rows:
            key, has_text = title_key(row["title"]), any(row[name] for name in TEXT_FIELDS)
            project_id = known.get(key)
            if project_id is None:
                kind, number = "project", number + 1
                project_id = known[key] = f"P{number:03d}"
                years[project_id] = set()
            else:
                kind = "repeat" if row["study_year"] in years[project_id] else "card"
            same = year_cards.setdefault((project_id, row["study_year"]), [])
            fuller = kind == "repeat" and fill and len(same) == 1 and same[0]["added"] and fullness(row) > same[0]["size"]
            report.append({"kind": kind, "project_id": project_id, "title": row["title"], "study_year": row["study_year"], "fuller": fuller})
            if kind == "repeat":
                if fuller:
                    same[0]["size"] = fullness(row)
                    becomes_main = not main_text[project_id]
                    main_text[project_id] = True
                    if not dry_run:
                        names = [*TEXT_LIMITS, "source_location"]
                        db.execute(f"UPDATE card SET {', '.join(f'{name} = coalesce(:{name}, {name})' for name in names)} WHERE id = :id",
                                   {**{name: row[name] for name in names}, "id": same[0]["id"]})
                        if becomes_main:
                            db.execute("UPDATE card SET is_main = (id = ?) WHERE project_id = ?", (same[0]["id"], project_id))
                continue
            same.append({"id": f"{row['study_year']}-{project_id}", "added": True, "size": fullness(row)})
            years[project_id].add(row["study_year"])
            # The first card with a text speaks for the project.
            is_main = kind == "project" or has_text and not main_text[project_id]
            if is_main:
                main_text[project_id] = has_text
            if dry_run:
                continue
            if kind == "project":
                db.execute("INSERT INTO project (id, title) VALUES (?, ?)", (project_id, row["title"]))
            elif is_main:
                db.execute("UPDATE card SET is_main = 0 WHERE project_id = ?", (project_id,))
            values = {**row, "id": f"{row['study_year']}-{project_id}", "project_id": project_id, "is_main": int(is_main),
                      "title_original": row["title"], "source": source, "added_at": now()}
            del values["title"]
            db.execute(f"INSERT INTO card ({', '.join(values)}) VALUES ({', '.join(':' + name for name in values)})", values)
    return report


def remove_project(path, project_id):
    """Undo additions: remove an added project, or the cards added to a project of the original archive."""
    with connect(path) as db:
        cards = db.execute("SELECT added_at FROM card WHERE project_id = ?", (project_id,)).fetchall()
        if not cards:
            raise LookupError(project_id)
        added = sum(card["added_at"] is not None for card in cards)
        if not added:
            raise ArchiveConflict("Проект из исходного архива удалить нельзя.")
        whole = added == len(cards)
        if whole and db.execute("SELECT 1 FROM decision WHERE project_id = ?", (project_id,)).fetchone():
            raise ArchiveConflict("По проекту есть решения руководителя, удалить его нельзя.")
        db.execute("DELETE FROM card WHERE project_id = ? AND added_at IS NOT NULL", (project_id,))
        if whole:
            db.execute("DELETE FROM check_hit WHERE project_id = ?", (project_id,))
            db.execute("DELETE FROM project WHERE id = ?", (project_id,))
        elif not db.execute("SELECT 1 FROM card WHERE project_id = ? AND is_main = 1", (project_id,)).fetchone():
            db.execute("""UPDATE card SET is_main = 1 WHERE id = (SELECT id FROM card WHERE project_id = ?
                          ORDER BY coalesce(goal, result, description) IS NULL, study_year, id LIMIT 1)""", (project_id,))


def list_projects(path):
    """Everything the archive page shows, by title."""
    with connect(path) as db:
        cards = {}
        for row in db.execute("SELECT * FROM card ORDER BY study_year, id"):
            cards.setdefault(row["project_id"], []).append(row)
        decided = {row[0] for row in db.execute("SELECT DISTINCT project_id FROM decision")}
        projects = db.execute("SELECT id, title FROM project").fetchall()
    result = []
    for project in projects:
        own = cards[project["id"]]
        main = next(card for card in own if card["is_main"])
        added = sum(card["added_at"] is not None for card in own)
        result.append({"id": project["id"], "title": project["title"], "years": sorted({card["study_year"] for card in own}),
                       **{name: main[name] for name in TEXT_LIMITS},
                       "sources": sorted({card["source"] for card in own if card["source"]}),
                       # What remove_project would take away.
                       "removable": "cards" if 0 < added < len(own) else "project" if added and project["id"] not in decided else None})
    return sorted(result, key=lambda project: (title_key(project["title"]), project["id"]))


def save_check(path, check_id, title, annotation, method, hits):
    """Store a checked topic with everything the search found, unless it is already stored.

    hits: dicts with id, score, score_type, best first.
    """
    with connect(path) as db:
        if db.execute("SELECT 1 FROM topic_check WHERE id = ?", (check_id,)).fetchone():
            return
        version = db.execute("SELECT version FROM dataset").fetchone()["version"]
        db.execute("INSERT INTO topic_check VALUES (?, ?, ?, ?, ?, ?)", (check_id, now(), title, annotation, method, version))
        db.executemany("INSERT INTO check_hit VALUES (?, ?, ?, ?, ?)",
                       [(check_id, hit["id"], rank, hit["score"], hit["score_type"]) for rank, hit in enumerate(hits, 1)])


def add_decision(path, check_id, project_id, verdict, comment=None):
    """Record a verdict on a project found by this check. Earlier verdicts stay in the history."""
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
    with connect(path) as db:
        if not db.execute("SELECT 1 FROM check_hit WHERE check_id = ? AND project_id = ?", (check_id, project_id)).fetchone():
            raise ValueError("The check did not find this project")
        values = {"verdict": verdict, "comment": _text(comment, "comment"), "decided_at": now()}
        db.execute("INSERT INTO decision (check_id, project_id, verdict, comment, decided_at) VALUES (?, ?, ?, ?, ?)",
                   (check_id, project_id, *values.values()))
        return values


def decisions_for_topic(path, title):
    """Verdicts in force for a topic, by project. The same title may have been checked many times: the latest verdict counts."""
    words = tokenize(title)
    with connect(path) as db:
        rows = db.execute("""SELECT d.project_id, d.verdict, d.comment, d.decided_at, c.title
                             FROM current_decision AS d JOIN topic_check AS c ON c.id = d.check_id ORDER BY d.id""").fetchall()
    return {row["project_id"]: {"verdict": row["verdict"], "comment": row["comment"], "decided_at": row["decided_at"]}
            for row in rows if tokenize(row["title"]) == words}


def stats(path):
    with connect(path) as db:
        def count(sql):
            return db.execute(sql).fetchone()[0]
        dataset = db.execute("SELECT * FROM dataset").fetchone()
        return {"dataset": f"{dataset['id']} {dataset['version']}", "imported_at": dataset["imported_at"],
                "projects": count("SELECT count(*) FROM project"),
                "projects_with_text": count("SELECT count(*) FROM card WHERE is_main = 1 AND coalesce(goal, result, description) IS NOT NULL"),
                "cards": count("SELECT count(*) FROM card"),
                "cards_need_review": count("SELECT count(*) FROM card WHERE needs_review = 1"),
                "cards_by_year": {r[0]: r[1] for r in db.execute("SELECT study_year, count(*) FROM card GROUP BY study_year ORDER BY study_year")},
                "checks": count("SELECT count(*) FROM topic_check"), "decisions": count("SELECT count(*) FROM decision")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    load = commands.add_parser("import", help="create the database from a JSON file or update it")
    load.add_argument("source", type=Path)
    add = commands.add_parser("add", help="add cards from an Excel table; a missing database is created")
    add.add_argument("source", type=Path)
    add.add_argument("--dry-run", action="store_true", help="only show what would be added")
    show = commands.add_parser("stats", help="show what the database holds")
    for command in (load, add, show):
        command.add_argument("--db", type=Path, default=Path("data/projects.sqlite"))
    args = parser.parse_args(argv)
    try:
        if args.command == "import":
            data = json.loads(args.source.read_text(encoding="utf-8-sig"))
            args.db.parent.mkdir(parents=True, exist_ok=True)
            import_archive(args.db, data)
        elif args.command == "add":
            from topic_search.excel import read_cards
            cards, problems = read_cards(args.source.read_bytes())
            if not args.db.exists():
                create(args.db)
            report = add_cards(args.db, cards, args.source.name, dry_run=args.dry_run)
            for kind, label in (("project", "new projects"), ("card", "new cards of known projects"), ("repeat", "already in the archive")):
                print(f"{label}: {sum(item['kind'] == kind for item in report)}")
            print(f"repeats with a fuller text: {sum(item['fuller'] for item in report)}")
            for problem in problems:
                print(f"row {problem['row']}: {problem['message']}")
            if args.dry_run:
                return
        print(json.dumps(stats(args.db), ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error) as error:
        sys.exit(f"{type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
