-- Schema 3. One current embedding per project and indexed field.
CREATE TABLE project_embedding (
    project_id    TEXT NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('title', 'card', 'annotated')),
    text_hash     TEXT NOT NULL,
    model_id      TEXT NOT NULL,
    revision      TEXT NOT NULL,
    settings_hash TEXT NOT NULL,
    dimensions    INTEGER NOT NULL CHECK (dimensions > 0),
    vector        BLOB NOT NULL CHECK (length(vector) = 4 * dimensions),
    PRIMARY KEY (project_id, kind)
) STRICT;
