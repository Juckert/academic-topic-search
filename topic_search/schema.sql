-- Topic archive. The schema version is stored in PRAGMA user_version (see database.py).

-- Which corpus the database holds. Always one row.
CREATE TABLE dataset (
    only_row    INTEGER PRIMARY KEY CHECK (only_row = 1),
    id          TEXT NOT NULL,
    version     TEXT NOT NULL,
    imported_at TEXT NOT NULL
) STRICT;

-- A project is what search returns. Repeated cards of one project are merged here.
CREATE TABLE project (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL CHECK (trim(title) <> ''),
    actual_result TEXT          -- what was really delivered; a planned result stays in card.result
) STRICT;

-- A card is one source record: the same project may be announced again in another year.
CREATE TABLE card (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL REFERENCES project (id),
    is_main         INTEGER NOT NULL DEFAULT 0 CHECK (is_main IN (0, 1)),
    study_year      INTEGER NOT NULL CHECK (study_year BETWEEN 1900 AND 2200),  -- 2024 means 2024/2025
    title_original  TEXT NOT NULL,  -- as in the source, before corrections
    goal            TEXT,
    result          TEXT,
    description     TEXT,
    criteria        TEXT,
    program         TEXT,
    work_type       TEXT,
    complexity      TEXT,
    source          TEXT,           -- source document
    source_location TEXT,           -- place inside the document
    needs_review    INTEGER NOT NULL DEFAULT 0 CHECK (needs_review IN (0, 1)),
    added_at        TEXT            -- when it was added by a user; null for the original archive
) STRICT;

CREATE INDEX card_project ON card (project_id);
CREATE INDEX card_year ON card (study_year);
-- The main card supplies the text of a project, so there is exactly one source for it.
CREATE UNIQUE INDEX card_one_main ON card (project_id) WHERE is_main = 1;

-- A topic somebody checked against the archive.
CREATE TABLE topic_check (
    id              TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    title           TEXT NOT NULL CHECK (trim(title) <> ''),
    annotation      TEXT,
    method          TEXT NOT NULL,
    dataset_version TEXT NOT NULL
) STRICT;

-- What the search found for that topic, as it was at the time of the check.
CREATE TABLE check_hit (
    check_id   TEXT NOT NULL REFERENCES topic_check (id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES project (id),
    rank       INTEGER NOT NULL CHECK (rank >= 1),
    score      REAL NOT NULL,
    score_type TEXT NOT NULL,
    PRIMARY KEY (check_id, project_id),
    UNIQUE (check_id, rank)
) STRICT;

-- Expert verdict on one found project. Rows are only added: a changed mind is a new row.
CREATE TABLE decision (
    id         INTEGER PRIMARY KEY,
    check_id   TEXT NOT NULL,
    project_id TEXT NOT NULL,
    verdict    TEXT NOT NULL CHECK (verdict IN ('analog', 'development', 'not_analog')),
    comment    TEXT,
    decided_at TEXT NOT NULL,
    FOREIGN KEY (check_id, project_id) REFERENCES check_hit (check_id, project_id) ON DELETE CASCADE
) STRICT;

CREATE INDEX decision_hit ON decision (check_id, project_id);

-- The verdict in force: the latest one for each found project.
CREATE VIEW current_decision AS
SELECT d.*
FROM decision AS d
WHERE d.id = (SELECT max(x.id) FROM decision AS x WHERE x.check_id = d.check_id AND x.project_id = d.project_id);
