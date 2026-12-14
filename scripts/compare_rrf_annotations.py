"""Measure the effect of annotations while keeping BM25, E5 and RRF fixed."""
import argparse
from copy import copy
from math import comb
from pathlib import Path
from statistics import median
from time import perf_counter
import json

from baseline.dense import DenseSearch
from baseline.metrics import metrics
from scripts.compare_content_methods import digest, read
from topic_search.corpus import load_corpus
from topic_search.pipeline import ROOT, SearchPipeline


def compare_hits(original, annotated, cutoff):
    improved = sum((a is None or a > cutoff) and b is not None and b <= cutoff for a, b in zip(original, annotated))
    worsened = sum((b is None or b > cutoff) and a is not None and a <= cutoff for a, b in zip(original, annotated))
    changed = improved + worsened
    tail = sum(comb(changed, k) for k in range(min(improved, worsened) + 1))
    return {"improved": improved, "worsened": worsened,
            "exact_mcnemar_two_sided_p": min(1.0, 2 * tail / 2**changed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("annotated", type=Path)
    parser.add_argument("cases", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    paths = {"original": args.original, "annotated": args.annotated}
    profile = read(ROOT / "configs/search.json")
    mapping = read(ROOT / profile["corpus_config"])
    config = read(ROOT / profile["dense_config"])
    config["model_dir"] = str(args.model.resolve())
    bm25, rrf = (read(ROOT / profile[key]) for key in ("bm25_config", "rrf_config"))
    corpora = {name: load_corpus({**mapping, "path": str(path.resolve())}, ROOT) for name, path in paths.items()}
    original, annotated = corpora["original"].topics, corpora["annotated"].topics
    if [(d.id, d.title, d.metadata) for d in original] != [(d.id, d.title, d.metadata) for d in annotated]:
        raise ValueError("Both archives must contain the same project IDs, titles and metadata")
    if not any(a.text != b.text for a, b in zip(original, annotated)):
        raise ValueError("Both archives produce the same search text")
    for a, b in zip(original, annotated):
        if a.text != b.text and (b.annotation_origin != "generated" or
                                  (a.annotation and not b.annotation.endswith("\n" + a.annotation))):
            raise ValueError(f"{a.id}: expected a synthetic annotation alongside the original text")
    cases = read(args.cases)
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected distinct nonempty cases")
    ids = {doc.id for doc in original}
    for case in cases:
        if not set(case["positive"] + case["negative"]) <= ids:
            raise ValueError(f'{case["id"]}: unknown labelled project')

    dense = DenseSearch([(d.id, d.text) for d in annotated], config)
    engines = {"original": dense.reindexed([(d.id, d.text) for d in original]), "annotated": copy(dense)}
    pipelines = {
        name: SearchPipeline(corpus, method="hybrid", dense=engines[name], bm25_config=bm25, rrf_config=rrf,
                             candidate_limit=profile["candidate_limit"], top_k=profile["top_k"])
        for name, corpus in corpora.items()
    }
    timing = {name: {c["id"]: [] for c in cases} for name in paths}
    records = {name: {} for name in paths}
    for pipe in pipelines.values():
        pipe.search(cases[-1]["query"], top_k=10)
    repeats = 3
    for sweep in range(repeats):
        order = list(paths) if sweep % 2 == 0 else list(reversed(paths))
        for case in cases:
            key = case["id"]
            for name in order:
                started = perf_counter()
                hits = pipelines[name].search(case["query"], top_k=10)["hits"]
                timing[name][key].append((perf_counter() - started) * 1000)
                ranks = {hit["id"]: i for i, hit in enumerate(hits, 1)}
                row = {"rank": min((ranks[p] for p in case["positive"] if p in ranks), default=None),
                       "distractor_ranks": [ranks.get(p) for p in case["negative"]]}
                if records[name].setdefault(key, row) != row:
                    raise RuntimeError(f"Unstable ranking for {name} on {key}")

    summary, positive_ranks = {}, {}
    for name, rows in records.items():
        expected = [rows[c["id"]]["rank"] for c in cases if c["positive"]]
        contrasts = [rows[c["id"]] for c in cases if c["positive"] and c["negative"]]
        negatives = [rows[c["id"]] for c in cases if not c["positive"]]
        positive_ranks[name] = expected
        summary[name] = {
            "positive_cases": len(expected), "top1": sum(r == 1 for r in expected),
            "top5": sum(r is not None and r <= 5 for r in expected),
            "mrr_at_10": metrics(expected, [10])["mrr@10"],
            "target_above_distractor_in_top10": sum(r["rank"] is not None and all(
                v is None or r["rank"] < v for v in r["distractor_ranks"]) for r in contrasts),
            "marked_distractor_top5_without_confirmed_analog": sum(
                any(v is not None and v <= 5 for v in r["distractor_ranks"]) for r in negatives),
            "median_ms": round(median(median(times) for times in timing[name].values()), 3),
        }
        print(name, summary[name], flush=True)

    paired = {f"top{k}": compare_hits(positive_ranks["original"], positive_ranks["annotated"], k) for k in (1, 5)}
    report = {
        "inputs": {name: digest(path) for name, path in {**paths, "cases": args.cases}.items()},
        "projects": len(original), "repetitions": repeats,
        "profile": {**profile, "similarity_config": None, "reranker_config": None},
        "model": {key: config[key] for key in ("model_id", "revision", "device", "threads", "max_length")},
        "bm25": bm25, "rrf": rrf, "summary": summary, "paired": paired, "cases": records,
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
