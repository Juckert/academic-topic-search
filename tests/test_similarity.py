import importlib.util
import unittest

from topic_search.corpus import from_records
from topic_search.pipeline import SearchPipeline

MAPPING = {"id_field": "id", "title_field": "title", "metadata_fields": {}}
CORPUS = from_records([{"id": "a", "title": "Робот-уборщик"}, {"id": "b", "title": "Мобильный робот"},
                       {"id": "c", "title": "Сайт поликлиники"}], MAPPING)


class FakeDense:
    def search(self, query, limit):
        return [("b", 0.9), ("a", 0.8), ("c", 0.1)][:limit]


class FakeSimilarity:
    score_type = "similarity"

    def score(self, query, ids):
        return [{"a": 0.5, "b": 0.95, "c": 0.2}[i] for i in ids]

    def level(self, score):
        return "high" if score >= 0.9 else "review" if score >= 0.4 else "low"


class SimilarityPipelineTests(unittest.TestCase):
    def pipeline(self, **extra):
        return SearchPipeline(CORPUS, method="dense", dense=FakeDense(), candidate_limit=3, top_k=3, **extra)

    def test_similarity_orders_and_labels_hits(self):
        result = self.pipeline(similarity=FakeSimilarity()).search("шагающая машина")
        self.assertEqual([(h["id"], h["similarity"], h["score"]) for h in result["hits"]],
                         [("b", "high", 0.95), ("a", "review", 0.5), ("c", "low", 0.2)])
        self.assertEqual((result["score_type"], result["hits"][0]["retrieval_score_type"]), ("similarity", "cosine"))

    def test_same_title_comes_first_and_scores_stay_ordered(self):
        for query in ("робот, уборщик!", "Робот-уборщик\n\nОписание новой темы"):
            hits = self.pipeline(similarity=FakeSimilarity()).search(query)["hits"]
            self.assertEqual([(h["id"], h["similarity"]) for h in hits], [("a", "exact"), ("b", "high"), ("c", "low")])
            self.assertEqual([h["score"] for h in hits], sorted((h["score"] for h in hits), reverse=True))

    def test_same_title_comes_first_without_similarity(self):
        hits = self.pipeline().search("Сайт поликлиники")["hits"]
        self.assertEqual([(h["id"], h["similarity"]) for h in hits], [("c", None), ("b", None), ("a", None)])

    def test_capitals_do_not_change_the_query_meaning(self):
        seen = []
        pipeline = self.pipeline(similarity=FakeSimilarity())
        pipeline.dense.search = lambda query, limit: seen.append(query) or [("a", 0.9)]
        result = pipeline.search("РАЗРАБОТКА ERP для завода, БПЛА")
        self.assertEqual((seen, result["query"]), (["разработка ERP для завода, БПЛА"], "РАЗРАБОТКА ERP для завода, БПЛА"))

    def test_reranker_and_similarity_exclude_each_other(self):
        with self.assertRaises(ValueError):
            self.pipeline(similarity=FakeSimilarity(), reranker=FakeSimilarity())


@unittest.skipUnless(importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"), "Install requirements-dense.txt")
class SimilarityScorerTests(unittest.TestCase):
    def scorer(self, **config):
        import numpy as np
        from baseline.dense import VectorIndex
        from topic_search.similarity import SimilarityScorer

        class Dense:
            config = {"query_prefix": "query: "}
            index = VectorIndex(["a", "b", "c"], [[1, 0], [0, 1], [1, 1]])

            def document_vectors(self, texts):
                return np.array([[0, 1], [0, 1], [0, 1]], dtype=np.float32)

            def encode(self, texts, prefix):
                return np.array([[1, 0]], dtype=np.float32)

        return SimilarityScorer(Dense(), CORPUS.topics, {"high": 0.9, "review": 0.6, **config})

    def test_best_of_title_and_text(self):
        for actual, expected in zip(self.scorer().score("тема", ["c", "a", "b"]), (0.7071, 1.0, 0.0)):
            self.assertAlmostEqual(actual, expected, places=3)

    def test_levels_include_their_thresholds(self):
        scorer = self.scorer()
        self.assertEqual([scorer.level(v) for v in (0.9, 0.89, 0.6, 0.59)], ["high", "review", "review", "low"])

    def test_invalid_thresholds_rejected(self):
        for config in ({"high": 0.5}, {"high": float("nan")}, {"review": "0.6"}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.scorer(**config)


if __name__ == "__main__":
    unittest.main()
