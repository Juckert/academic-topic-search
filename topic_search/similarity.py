"""Similarity of a checked topic to a found project, with levels a person can act on."""

import math


class SimilarityScorer:
    """E5 cosine to the project title or to its full text, whichever is higher.

    Retrieval scores cannot tell a real analog from the nearest stranger: RRF depends on ranks only.
    The levels come from thresholds chosen on labelled topics.
    """

    score_type = "similarity"

    def __init__(self, dense, topics, config):
        from baseline.dense import VectorIndex
        high, review = config["high"], config["review"]
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (high, review)) or not review < high:
            raise ValueError("Similarity thresholds must be finite numbers, review < high")
        self.high, self.review = high, review
        self.dense, self.size = dense, len(topics)
        self.titles = VectorIndex([t.id for t in topics], dense.document_vectors([t.title for t in topics]))

    def score(self, query, ids):
        vector = self.dense.encode([query], self.dense.config["query_prefix"])[0]
        by_text = dict(self.dense.index.search_vector(vector, self.size))
        by_title = dict(self.titles.search_vector(vector, self.size))
        return [max(by_text[i], by_title[i]) for i in ids]

    def level(self, score):
        return "high" if score >= self.high else "review" if score >= self.review else "low"
