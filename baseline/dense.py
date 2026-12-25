"""Frozen multilingual E5 on CPU/CUDA; exact cosine retrieval on CPU."""

import copy
import hashlib
import json
import os
import time
import zipfile

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

from baseline.io import ROOT, read_json
from baseline.io import digest
from topic_search.runtime import configure_runtime, runtime_metadata


def average_pool(hidden, attention_mask):
    masked = hidden.masked_fill(~attention_mask[..., None].bool(), 0.0)
    return masked.sum(dim=1) / attention_mask.sum(dim=1)[..., None].clamp(min=1)


class VectorIndex:
    def __init__(self, doc_ids, vectors):
        matrix = np.asarray(vectors, dtype=np.float32)
        if matrix.ndim != 2 or not len(doc_ids) or matrix.shape[0] != len(doc_ids):
            raise ValueError("Nonempty document IDs and matching 2D vectors required")
        if len(set(doc_ids)) != len(doc_ids) or not np.isfinite(matrix).all():
            raise ValueError("Unique IDs and finite vectors required")
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        if np.any(norms == 0):
            raise ValueError("Zero document vector")
        self.doc_ids = list(doc_ids)
        self.vectors = matrix / norms

    def search_vector(self, vector, limit=10):
        query = np.asarray(vector, dtype=np.float32)
        if limit < 1 or query.shape != (self.vectors.shape[1],) or not np.isfinite(query).all():
            raise ValueError("Positive limit and finite query of matching dimension required")
        norm = np.linalg.norm(query)
        if norm == 0:
            raise ValueError("Zero query vector")
        scores = self.vectors @ (query / norm)
        return sorted(zip(self.doc_ids, map(float, scores)), key=lambda pair: (-pair[1], pair[0]))[:limit]


class DenseSearch:
    def __init__(self, documents, config, *, archive_path=None, synthetic=False):
        if config["pooling"] != "attention_mask_mean" or not config["normalize"]:
            raise ValueError("Normalized mean pooling is required")
        if config["search"] != "exact_cosine":
            raise ValueError("Only exact cosine search supported")
        self.config = config
        self.archive_path = archive_path
        self.synthetic = synthetic
        self.query_encoding_ms = 0.0
        self.ranking_ms = 0.0
        self.query_count = 0
        self.last_query = None
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        self.device = configure_runtime(config,torch)
        model_dir = ROOT / config["model_dir"]
        manifest_path = model_dir / "download_manifest.json"
        if not manifest_path.is_file():
            raise ValueError("Run python -m baseline.download_model first")
        self.model_manifest = read_json(manifest_path)
        if any(self.model_manifest[key] != config[key] for key in ("model_id", "revision")):
            raise ValueError("Downloaded model revision differs from model config")
        for name, expected in self.model_manifest["sha256"].items():
            if digest(model_dir / name) != expected:
                raise ValueError(f"Model file hash mismatch: {name}")
        start = time.perf_counter()
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
        self.model = AutoModel.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False,
                                              use_safetensors=True, attn_implementation="eager")
        self.model.to(device=self.device,dtype=torch.float32)
        self.model.eval()
        self.load_ms = (time.perf_counter() - start) * 1000
        start = time.perf_counter()
        self.index = self.build_index(documents)
        self.index_ms = (time.perf_counter() - start) * 1000

    def build_index(self, documents, *, kind="card"):
        ids, texts = zip(*documents)
        if self.archive_path is None:
            return VectorIndex(ids, self.document_vectors(texts))
        from topic_search.embeddings import archive_vectors
        if kind == "card" and self.synthetic:
            kind = "annotated"
        vectors = archive_vectors(self.archive_path, kind, ids, texts, self.config, self.model_manifest, self.encode)
        return VectorIndex(ids, vectors)

    def reindexed(self, documents, *, archive_path=None, synthetic=False):
        """The same loaded model over other documents."""
        other = copy.copy(self)
        other.archive_path = archive_path
        other.synthetic = synthetic
        other.index = other.build_index(documents)
        return other

    def document_vectors(self, texts):
        """File cache for standalone experiments without a SQLite archive."""
        prefix = self.config["document_prefix"]
        if not self.config.get("cache_dir"):
            return self.encode(texts, prefix)
        def digest_of(value):
            return hashlib.sha256(value.encode("utf-8")).hexdigest()
        settings = json.dumps([self.model_manifest["sha256"], prefix, self.config["max_length"], self.config["pooling"]], sort_keys=True)
        path = ROOT / self.config["cache_dir"] / (digest_of(settings) + ".npz")
        known = {}
        try:
            with np.load(path, allow_pickle=False) as saved:
                if saved["vectors"].shape == (len(saved["keys"]), self.config["dimensions"]) and np.isfinite(saved["vectors"]).all():
                    known = dict(zip(saved["keys"].tolist(), saved["vectors"]))
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            pass  # nothing is saved yet, or the file is damaged
        new = {digest_of(text): text for text in texts if digest_of(text) not in known}
        if new:
            known.update(zip(new, self.encode(list(new.values()), prefix)))
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(f".{os.getpid()}.tmp")
            with partial.open("wb") as stream:
                np.savez(stream, keys=np.array(list(known)), vectors=np.stack(list(known.values())))
            os.replace(partial, path)
        return np.stack([known[digest_of(text)] for text in texts])

    def encode(self, texts, prefix):
        chunks = []
        for start in range(0, len(texts), self.config["batch_size"]):
            inputs = [prefix + text for text in texts[start:start + self.config["batch_size"]]]
            batch = self.tokenizer(inputs, max_length=self.config["max_length"], padding=True,
                                   truncation=True, return_tensors="pt")
            batch = {name:value.to(self.device) for name,value in batch.items()}
            with torch.inference_mode():
                hidden = self.model(**batch).last_hidden_state
                pooled = average_pool(hidden, batch["attention_mask"])
                vectors = torch.nn.functional.normalize(pooled, p=2, dim=1)
            chunks.append(vectors.cpu().numpy())
        if not chunks:
            raise ValueError("Cannot encode empty batch")
        output = np.concatenate(chunks)
        if output.shape[1] != self.config["dimensions"] or not np.isfinite(output).all():
            raise ValueError("Unexpected embedding shape or nonfinite values")
        return output

    def query_vector(self, query):
        """Vector of a search query. The last one is kept: the similarity step needs the query just searched."""
        last = self.last_query
        if last is not None and last[0] == query:
            return last[1]
        start = time.perf_counter()
        vector = self.encode([query], self.config["query_prefix"])[0]
        self.query_encoding_ms += (time.perf_counter() - start) * 1000
        self.last_query = (query, vector)
        return vector

    def search(self, query, limit=10):
        if not query.strip():
            return []
        vector = self.query_vector(query)
        start = time.perf_counter()
        hits = self.index.search_vector(vector, limit)
        self.ranking_ms += (time.perf_counter() - start) * 1000
        self.query_count += 1
        return hits

    def metadata(self):
        return {"model_files": self.model_manifest, "model_load_ms": self.load_ms,
                "index_ms": self.index_ms, "query_encoding_total_ms": self.query_encoding_ms,
                "ranking_total_ms": self.ranking_ms, "query_count": self.query_count,
                "timing_note": "Single sequential run; query timing includes device-to-host transfer; no throughput benchmark",
                "runtime": runtime_metadata(self.device,torch),
                "torch": torch.__version__, "numpy": np.__version__}
