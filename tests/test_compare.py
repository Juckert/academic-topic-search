import math
import unittest

from baseline.compare import scores, unjudged
from baseline.metrics import mean_interval, paired_difference, topic_metrics


class TopicMetricsTests(unittest.TestCase):
    def test_hand_calculated_values(self):
        result = topic_metrics(["x", "a", "b"], {"a": 3, "b": 1, "c": 2, "x": 0}, k=2)
        self.assertAlmostEqual(result["recall"], 1 / 2)
        self.assertAlmostEqual(result["mrr"], 1 / 2)
        self.assertAlmostEqual(result["ndcg"], (7 / math.log2(3)) / (7 + 3 / math.log2(3)))

    def test_perfect_ranking_scores_one_even_with_many_analogs(self):
        grades = {str(n): 3 for n in range(9)}
        self.assertEqual(topic_metrics(list(grades), grades, k=5), {"recall": 1, "mrr": 1, "ndcg": 1})

    def test_topic_without_analogs_is_skipped_and_unjudged_counts_as_zero(self):
        self.assertIsNone(topic_metrics(["a"], {"a": 1}))
        self.assertEqual(topic_metrics(["new"], {"a": 2})["recall"], 0)

    def test_repeated_documents_rejected(self):
        with self.assertRaises(ValueError):
            topic_metrics(["a", "a"], {"a": 2})


class ComparisonTests(unittest.TestCase):
    RUNS = [{"id": "q1", "top": {"good": ["a", "b"], "bad": ["b", "z"]}}, {"id": "q2", "top": {"good": ["c"], "bad": ["d"]}},
            {"id": "none", "top": {"good": ["a"], "bad": ["b"]}}]
    JUDGEMENTS = {"q1": {"a": 3, "b": 0}, "q2": {"c": 2, "d": 1}, "none": {"a": 0, "b": 1}}

    def test_scores_use_only_topics_with_analogs(self):
        table = scores(self.RUNS, self.JUDGEMENTS, ["good", "bad"])
        self.assertEqual(table["good"]["recall"], {"q1": 1.0, "q2": 1.0})
        self.assertEqual(table["bad"]["recall"], {"q1": 0.0, "q2": 0.0})
        self.assertEqual((unjudged(self.RUNS, self.JUDGEMENTS, "good"), unjudged(self.RUNS, self.JUDGEMENTS, "bad")), (0, 1))

    def test_interval_contains_the_mean_and_is_reproducible(self):
        values = [0.0, 1.0, 1.0, 0.5] * 10
        mean, low, high = mean_interval(values, rounds=500)
        self.assertEqual(mean, 0.625)
        self.assertTrue(0.4 < low < mean < high < 0.85)
        self.assertEqual(mean_interval(values, rounds=500), (mean, low, high))

    def test_difference_is_significant_only_when_it_is_consistent(self):
        clear = paired_difference([1.0] * 20, [0.0] * 20, rounds=500)
        self.assertEqual((clear["difference"], clear["low"], clear["high"]), (1, 1, 1))
        self.assertLess(clear["p"], 0.01)
        noise = paired_difference([1.0, 0.0] * 10, [0.0, 1.0] * 10, rounds=500)
        self.assertTrue(noise["low"] < 0 < noise["high"])
        self.assertGreater(noise["p"], 0.5)
        with self.assertRaises(ValueError):
            paired_difference([1.0], [1.0, 0.0])


if __name__ == "__main__":
    unittest.main()
