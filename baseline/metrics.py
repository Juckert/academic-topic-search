"""Metrics for externally supplied relevance judgments."""
import math
import random

def metrics(ranks, cutoffs):
    if not ranks:
        raise ValueError("Cannot evaluate an empty query set")
    return {f"{metric}@{k}": sum(
        (1.0 if metric == "hit" else 1.0 / rank) if rank is not None and rank <= k else 0.0
        for rank in ranks) / len(ranks)
        for k in cutoffs for metric in ("hit", "mrr")}

def graded_metrics(ranking, qrels, k=10):
    """Do not treat missing judgments as zero. Recall denominator is known qrels."""
    if k < 1 or len(set(ranking)) != len(ranking):
        raise ValueError("Positive cutoff and unique ranked document IDs required")
    retrieved = ranking[:k]
    unjudged = [doc_id for doc_id in retrieved if doc_id not in qrels]
    positive = {doc_id for doc_id, grade in qrels.items() if grade >= 2}
    result = {"retrieved_count": len(retrieved), "judged_count": len(retrieved) - len(unjudged),
              "unjudged_ids": unjudged, "known_positive_count": len(positive),
              f"ndcg@{k}_known_qrels": None, f"recall@{k}_known_qrels": None}
    if unjudged:
        return result
    gains = sorted((2**grade - 1 for grade in qrels.values()), reverse=True)[:k]
    ideal = sum(gain / math.log2(i + 2) for i, gain in enumerate(gains))
    if ideal:
        actual = sum((2**qrels[doc_id] - 1) / math.log2(i + 2) for i, doc_id in enumerate(retrieved))
        result[f"ndcg@{k}_known_qrels"] = actual / ideal
    if positive:
        result[f"recall@{k}_known_qrels"] = len(set(retrieved) & positive) / len(positive)
    return result


def topic_metrics(ranking, grades, k=5, relevant=2):
    """Recall, reciprocal rank and nDCG of one topic. grades: document ID -> 0..3; unjudged documents count as 0.

    Recall is divided by min(k, relevant documents), so a perfect ranking scores 1. None if nothing is relevant.
    """
    if k < 1 or len(set(ranking)) != len(ranking):
        raise ValueError("Positive cutoff and unique ranked document IDs required")
    total = sum(grade >= relevant for grade in grades.values())
    if not total:
        return None
    found = [grades.get(doc_id, 0) for doc_id in ranking[:k]]
    def gain(values):
        return sum((2**grade - 1) / math.log2(n + 1) for n, grade in enumerate(values, 1))
    return {"recall": sum(grade >= relevant for grade in found) / min(k, total),
            "mrr": next((1 / n for n, grade in enumerate(found, 1) if grade >= relevant), 0.0),
            "ndcg": gain(found) / gain(sorted(grades.values(), reverse=True)[:k])}


def mean_interval(values, rounds=10000, seed=42):
    """Mean over topics and its 95% bootstrap interval."""
    if not values:
        raise ValueError("No topics")
    rng, n = random.Random(seed), len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(rounds))
    return sum(values) / n, means[int(rounds * 0.025)], means[int(rounds * 0.975) - 1]


def paired_difference(better, worse, rounds=10000, seed=42):
    """Mean difference on the same topics, its 95% bootstrap interval and a two-sided sign-flip p-value."""
    if len(better) != len(worse):
        raise ValueError("Both methods need the same topics")
    differences = [a - b for a, b in zip(better, worse)]
    mean, low, high = mean_interval(differences, rounds, seed)
    rng = random.Random(seed)
    extreme = sum(abs(sum(d if rng.random() < 0.5 else -d for d in differences)) >= abs(sum(differences)) - 1e-12 for _ in range(rounds))
    return {"difference": mean, "low": low, "high": high, "p": (extreme + 1) / (rounds + 1)}
