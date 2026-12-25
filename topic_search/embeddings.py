"""Persistent E5 vectors for SQLite project archives."""

import hashlib
import json

import numpy as np

from topic_search.database import connect


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def archive_vectors(path, kind, ids, texts, config, manifest, encode):
    """Reuse exact text matches, keeping one row per project and field."""
    prefix = config["document_prefix"]
    dimensions = config["dimensions"]
    settings = digest(json.dumps([manifest["sha256"], prefix, config["max_length"],
                                  config["pooling"], config["normalize"]], sort_keys=True))
    model = (config["model_id"], config["revision"], settings, dimensions)
    hashes = [digest(text) for text in texts]
    wanted = set(hashes)
    known = {}
    current = {}
    with connect(path) as db:
        rows = db.execute("""SELECT project_id, kind, text_hash, vector FROM project_embedding
                             WHERE model_id = ? AND revision = ? AND settings_hash = ? AND dimensions = ?""", model)
        for project_id, field, key, blob in rows:
            if key not in wanted:
                continue
            vector = np.frombuffer(blob, dtype="<f4")
            if vector.size == dimensions and np.isfinite(vector).all() and np.any(vector):
                known[key] = vector
                if field == kind:
                    current[project_id] = key

    # Release the read connection before running the model or taking the write lock.
    missing = {key: text for key, text in zip(hashes, texts) if key not in known}
    if missing:
        known.update(zip(missing, encode(list(missing.values()), prefix), strict=True))
    updates = [(pid, kind, key, *model, known[key].astype("<f4", copy=False).tobytes())
               for pid, key in zip(ids, hashes) if current.get(pid) != key]
    if updates:
        with connect(path) as db:
            db.executemany("""INSERT INTO project_embedding
                              (project_id, kind, text_hash, model_id, revision, settings_hash, dimensions, vector)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                              ON CONFLICT(project_id, kind) DO UPDATE SET
                                  text_hash = excluded.text_hash, model_id = excluded.model_id,
                                  revision = excluded.revision, settings_hash = excluded.settings_hash,
                                  dimensions = excluded.dimensions, vector = excluded.vector""", updates)
    return np.stack([known[key] for key in hashes])
