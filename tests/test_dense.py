import importlib.util
import unittest

AVAILABLE = all(importlib.util.find_spec(name) is not None for name in ("torch", "numpy", "transformers"))


@unittest.skipUnless(AVAILABLE, "Install requirements-dense.txt for dense tests")
class DenseTests(unittest.TestCase):
    def test_cosine_normalization_and_ties(self):
        from baseline.dense import VectorIndex
        index = VectorIndex(["b", "a", "c"], [[4, 0], [2, 0], [0, 3]])
        result = index.search_vector([10, 0])
        self.assertEqual([doc_id for doc_id, _ in result], ["a", "b", "c"])
        self.assertAlmostEqual(result[0][1], 1)
        self.assertAlmostEqual(result[2][1], 0)

    def test_masked_pool_excludes_padding(self):
        import torch
        from baseline.dense import average_pool
        hidden = torch.tensor([[[2., 4.], [4., 8.], [100., 100.]]])
        mask = torch.tensor([[1, 1, 0]])
        self.assertTrue(torch.equal(average_pool(hidden, mask), torch.tensor([[3., 6.]])))

    def test_invalid_vectors_rejected(self):
        from baseline.dense import VectorIndex
        for vectors in ([[0, 0]], [[float("nan"), 1]]):
            with self.assertRaises(ValueError):
                VectorIndex(["a"], vectors)
        with self.assertRaises(ValueError):
            VectorIndex(["a", "a"], [[1, 0], [0, 1]])
        index = VectorIndex(["a"], [[1, 0]])
        with self.assertRaises(ValueError):
            index.search_vector([1, 0, 0])

    def test_document_vectors_are_reused_until_texts_or_model_change(self):
        import tempfile
        from pathlib import Path
        import numpy as np
        from baseline.dense import DenseSearch
        with tempfile.TemporaryDirectory() as folder:
            search, calls = object.__new__(DenseSearch), []
            search.config = {"document_prefix": "passage: ", "cache_dir": folder, "max_length": 8, "pooling": "mean", "dimensions": 2}
            search.model_manifest = {"sha256": {"model": "1"}}
            search.encode = lambda texts, prefix: calls.append(texts) or np.ones((len(texts), 2), dtype=np.float32)
            first = search.document_vectors(["а", "б"])
            self.assertTrue(np.array_equal(search.document_vectors(["а", "б"]), first))
            self.assertEqual(len(calls), 1)
            search.document_vectors(["а", "в"])
            search.model_manifest = {"sha256": {"model": "2"}}
            search.document_vectors(["а", "б"])
            self.assertEqual(len(calls), 3)
            for path in Path(folder).iterdir():
                path.write_bytes(b"damaged")
            search.document_vectors(["а", "б"])
            self.assertEqual(len(calls), 4)
            self.assertFalse(list(Path(folder).glob("*.tmp")))

    def test_project_embeddings_survive_restart_and_follow_project_changes(self):
        import tempfile
        from pathlib import Path
        import numpy as np
        from baseline.dense import DenseSearch
        from topic_search.database import add_cards, connect, create, remove_project

        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "projects.sqlite"
            create(db)
            pid = add_cards(db, [{"title": "Проект", "study_year": 2025}], "site")[0]["project_id"]
            calls = []

            def model():
                search = object.__new__(DenseSearch)
                search.archive_path, search.synthetic = db, False
                search.config = {"document_prefix": "passage: ", "max_length": 8, "pooling": "mean",
                                 "dimensions": 2, "model_id": "test", "revision": "1", "normalize": True}
                search.model_manifest = {"sha256": {"model": "1"}}
                search.encode = lambda texts, prefix: calls.extend(texts) or np.ones((len(texts), 2), dtype=np.float32)
                return search

            search = model()
            docs = [(pid, "Проект")]
            search.build_index(docs)
            search.build_index(docs, kind="title")
            search = model()
            search.build_index(docs)
            self.assertEqual(calls, ["Проект"])
            search.build_index([(pid, "Проект с целью")])
            search.build_index(docs, kind="title")
            self.assertEqual(calls, ["Проект", "Проект с целью"])
            search.synthetic = True
            search.build_index([(pid, "Проект с аннотацией")])
            search.synthetic = False
            search.build_index([(pid, "Проект с целью")])
            self.assertEqual(len(calls), 3)
            search.config["max_length"] = 16
            search.build_index(docs)
            search.config["revision"] = "2"
            search.build_index(docs)
            self.assertEqual(len(calls), 5)
            with connect(db) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM project_embedding").fetchone()[0], 3)
                con.execute("UPDATE project_embedding SET vector = zeroblob(8) WHERE kind = 'card'")
            search.build_index(docs)
            self.assertEqual(len(calls), 6)
            remove_project(db, pid)
            with connect(db) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM project_embedding").fetchone()[0], 0)

    def test_query_is_encoded_once_for_search_and_similarity(self):
        import numpy as np
        from baseline.dense import DenseSearch, VectorIndex
        search, calls = object.__new__(DenseSearch), []
        search.config, search.last_query = {"query_prefix": "query: "}, None
        search.query_encoding_ms = search.ranking_ms = search.query_count = 0
        search.index = VectorIndex(["a"], [[1, 0]])
        search.encode = lambda texts, prefix: calls.append(prefix + texts[0]) or np.ones((1, 2), dtype=np.float32)
        search.search("тема")
        search.query_vector("тема")
        self.assertEqual(calls, ["query: тема"])
        search.query_vector("другая тема")
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
