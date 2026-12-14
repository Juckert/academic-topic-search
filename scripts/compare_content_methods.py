"""Evaluate the search profiles on the same labelled content cases."""
import argparse
from copy import copy
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from baseline.dense import DenseSearch
from baseline.metrics import metrics
from topic_search.corpus import load_corpus
from topic_search.pipeline import ROOT, SearchPipeline
from topic_search.rerank import CrossEncoderReranker


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def build_pipelines(original, annotated, model, reranker_config, profile):
    mapping = read(ROOT / profile["corpus_config"])
    corpora = [load_corpus({**mapping, "path": str(path.resolve())}, ROOT) for path in (original, annotated)]
    identity = [[(doc.id, doc.title, doc.metadata) for doc in corpus.topics] for corpus in corpora]
    if identity[0] != identity[1]:
        raise ValueError("Both archives must contain the same project IDs, titles and metadata")
    raw, enriched = corpora
    titles = load_corpus({**mapping, "path": str(original.resolve()), "include_annotation": False}, ROOT)
    dense = DenseSearch([(doc.id, doc.text) for doc in enriched.topics], model)
    original_dense = dense.reindexed([(doc.id, doc.text) for doc in raw.topics])
    reranker = CrossEncoderReranker(reranker_config, ROOT)
    bm25_plain = read(ROOT / "configs/bm25.json")
    bm25_russian = read(ROOT / profile["bm25_config"])
    rrf = read(ROOT / profile["rrf_config"])
    depth = profile["candidate_limit"]
    common = {"candidate_limit": depth, "top_k": profile["top_k"]}
    return {
        "bm25_titles": SearchPipeline(titles, method="bm25", bm25_config=bm25_plain, **common),
        "bm25_russian": SearchPipeline(enriched, method="bm25", bm25_config=bm25_russian, **common),
        "e5": SearchPipeline(enriched, method="dense", dense=copy(dense), **common),
        "hybrid_rrf": SearchPipeline(enriched, method="hybrid", dense=copy(dense), bm25_config=bm25_russian,
                                     rrf_config=rrf, **common),
        "mvp_original": SearchPipeline._assemble(profile, raw, original_dense, None),
        "mvp_annotated": SearchPipeline._assemble(profile, enriched, copy(dense), None),
        "reranker_20": SearchPipeline(enriched, method="hybrid", dense=copy(dense), bm25_config=bm25_russian,
                                      rrf_config=rrf, reranker=reranker, **common),
        "reranker_10": SearchPipeline(enriched, method="hybrid", dense=copy(dense), bm25_config=bm25_russian,
                                      rrf_config=rrf, reranker=reranker, candidate_limit=10, top_k=profile["top_k"]),
    }


def evaluate(pipelines, cases, repeats):
    elapsed = {name: {case["id"]: [] for case in cases} for name in pipelines}
    rankings = {name: {} for name in pipelines}
    for pipeline in pipelines.values():
        pipeline.search(cases[-1]["query"], top_k=pipeline.candidate_limit)
    for repeat in range(repeats):
        order = list(pipelines) if repeat % 2 == 0 else list(reversed(pipelines))
        for case in cases:
            key = case["id"]
            candidates = {}
            for name in order:
                pipeline = pipelines[name]
                started = perf_counter()
                hits = pipeline.search(case["query"], top_k=pipeline.candidate_limit)["hits"]
                elapsed[name][key].append((perf_counter() - started) * 1000)
                hit_ids = [hit["id"] for hit in hits]
                if rankings[name].setdefault(key, hit_ids) != hit_ids:
                    raise RuntimeError(f"Unstable ranking for {name} on {key}")
                candidates[name] = {hit["id"]: hit["retrieval_score"] for hit in hits}
            if candidates["mvp_annotated"] != candidates["reranker_20"] or any(
                candidates["reranker_20"].get(doc_id) != score
                for doc_id, score in candidates["reranker_10"].items()
            ):
                raise RuntimeError(f"Candidate sets differ unexpectedly on {key}")
        print(f"Completed sweep {repeat + 1}/{repeats}", flush=True)

    results = {}
    for name in pipelines:
        rows = []
        for case in cases:
            key = case["id"]
            positions = {doc_id: rank for rank, doc_id in enumerate(rankings[name][key], 1)}
            positive_rank = min((positions[p] for p in case["positive"] if p in positions), default=None)
            rows.append({"id": key, "positive_rank": positive_rank,
                         "distractor_ranks": [positions.get(p) for p in case["negative"]],
                         "has_expected_project": bool(case["positive"]),
                         "median_ms": round(median(elapsed[name][key]), 3)})
        positive = [row["positive_rank"] for row in rows if row["has_expected_project"]]
        contrasts = [row for row in rows if row["has_expected_project"] and row["distractor_ranks"]]
        absent = [row for row in rows if not row["has_expected_project"]]
        summary = {
            "positive_cases": len(positive), "top1": sum(rank == 1 for rank in positive),
            "top5": sum(rank is not None and rank <= 5 for rank in positive),
            "mrr_at_10": metrics(positive, [10])["mrr@10"],
            "contrast_cases": len(contrasts),
            "target_above_distractor_in_top10": sum(
                row["positive_rank"] is not None and row["positive_rank"] <= 10
                and all(rank is None or row["positive_rank"] < rank for rank in row["distractor_ranks"])
                for row in contrasts),
            "cases_without_confirmed_analog": len(absent),
            "marked_distractor_top5_without_confirmed_analog": sum(
                any(rank is not None and rank <= 5 for rank in row["distractor_ranks"]) for row in absent),
            "median_ms": round(median(median(times) for times in elapsed[name].values()), 3),
        }
        results[name] = {"summary": summary, "cases": rows}
        print(name, summary, flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("annotated", type=Path)
    parser.add_argument("cases", type=Path)
    parser.add_argument("models", type=Path, help="Parent directory of both downloaded model directories")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    profile = read(ROOT / "configs/search.json")
    model = read(ROOT / profile["dense_config"])
    reranker = read(ROOT / "configs/reranker.json")
    for config in (model, reranker):
        config["model_dir"] = str(args.models.resolve() / Path(config["model_dir"]).name)
    cases = read(args.cases)
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected distinct nonempty cases")
    pipelines = build_pipelines(args.original, args.annotated, model, reranker, profile)
    docs = pipelines["mvp_annotated"].docs
    for case in cases:
        positive, negative = set(case["positive"]), set(case["negative"])
        if positive & negative or not (positive | negative) <= docs.keys():
            raise ValueError(f'Invalid project labels in {case["id"]}')
    repeats = 3
    report = {
        "input_sha256": {name: digest(getattr(args, name)) for name in ("original", "annotated", "cases")},
        "projects": len(docs), "profile": profile, "device": model["device"], "threads": model["threads"],
        "models": {name: {key: config[key] for key in ("model_id", "revision", "max_length", "batch_size")}
                   for name, config in (("embedding", model), ("reranker", reranker))},
        "repetitions": repeats,
        "methods": evaluate(pipelines, cases, repeats),
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
