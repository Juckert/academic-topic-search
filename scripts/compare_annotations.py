"""Compare the MVP search profile on two copies of the archive."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from openpyxl import load_workbook

from baseline.dense import DenseSearch
from baseline.metrics import metrics
from topic_search.corpus import load_corpus
from topic_search.pipeline import SearchPipeline

ROOT = Path(__file__).resolve().parents[1]


def read_config(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8-sig"))


def load_cases(path):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        project_by_card = {
            card_id: (project_id, year, basis)
            for card_id, _, project_id, year, _, _, _, basis
            in book["Карточки"].iter_rows(min_row=2, values_only=True)
        }
        cases = []
        for case_id, kind, query, year, ids in book["Кейсы"].iter_rows(
            min_row=6, min_col=2, max_col=6, values_only=True
        ):
            if case_id is None:
                continue
            targets = [project_by_card[card_id.strip()] for card_id in ids.split(",")]
            if year and any(target[1] != year for target in targets):
                raise ValueError(f"{case_id}: target outside the expected year")
            cases.append({
                "id": case_id, "query": query, "year": int(year.split("/")[0]) if year else None,
                "targets": {target[0] for target in targets}, "cutoff": 1 if kind == "Точное название" else 5,
                "paraphrase": kind == "Переформулировка", "basis": sorted({target[2] for target in targets}),
            })
        return cases
    finally:
        book.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("annotated", type=Path)
    parser.add_argument("cases", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    profile = read_config("configs/search.json")
    mapping = read_config(profile["corpus_config"])
    model = read_config(profile["dense_config"])
    model.update(model_dir=str(args.model.resolve()), cache_dir=None)
    cases = load_cases(args.cases)
    paths = {"original": args.original, "annotated": args.annotated}
    corpora = {name: load_corpus({**mapping, "path": str(path.resolve())}, ROOT) for name, path in paths.items()}
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected distinct nonempty cases")
    identity = {name: [(doc.id, doc.title, doc.metadata) for doc in corpus.topics] for name, corpus in corpora.items()}
    if identity["original"] != identity["annotated"]:
        raise ValueError("Archives must contain the same projects and metadata")
    topics = {doc.id: doc for doc in corpora["original"].topics}
    for case in cases:
        for target in case["targets"]:
            if case["year"] and case["year"] not in topics[target].metadata["year"]:
                raise ValueError(f'{case["id"]}: archive does not match the test filter')
    pipelines = {}
    dense = None
    for name, corpus in corpora.items():
        documents = [(doc.id, doc.text) for doc in corpus.topics]
        dense = DenseSearch(documents, model) if dense is None else dense.reindexed(documents)
        pipelines[name] = SearchPipeline._assemble(profile, corpus, dense, reranker=None)
    if not any(a.text != b.text for a, b in zip(corpora["original"].topics, corpora["annotated"].topics)):
        raise ValueError("Loaded search text is identical in both archives")

    measurements = {name: {case["id"]: [] for case in cases} for name in paths}
    results = {name: {} for name in paths}
    for pipeline in pipelines.values():
        pipeline.search(cases[-1]["query"], top_k=10)
    repeats = 6
    for repetition in range(repeats):
        order = list(paths) if repetition % 2 == 0 else list(reversed(paths))
        for case in cases:
            filters = {"year": case["year"]} if case["year"] else {}
            for name in order:
                started = perf_counter()
                hits = pipelines[name].search(case["query"], filters=filters, top_k=10)["hits"]
                measurements[name][case["id"]].append((perf_counter() - started) * 1000)
                hit_ids = [hit["id"] for hit in hits]
                rank = next((rank for rank, hit_id in enumerate(hit_ids, 1) if hit_id in case["targets"]), None)
                year_ok = not filters or all(case["year"] in topics[hit_id].metadata["year"] for hit_id in hit_ids)
                result = {"rank": rank, "passed": year_ok and rank is not None and rank <= case["cutoff"],
                          "year_ok": year_ok}
                if repetition and result != results[name][case["id"]]:
                    raise RuntimeError(f'{case["id"]}: unstable result for {name}')
                results[name][case["id"]] = result

    report = {
        "input_sha256": {name: sha256(path.read_bytes()).hexdigest() for name, path in {**paths, "cases": args.cases}.items()},
        "projects": len(topics), "profile": profile, "model": model["model_id"], "model_revision": model["revision"],
        "device": model["device"], "threads": model["threads"], "repetitions": repeats,
        "methods": {},
    }
    for name in paths:
        details = [
            {"id": case["id"], "annotation_basis": case["basis"], "paraphrase": case["paraphrase"],
             **results[name][case["id"]], "median_ms": round(median(measurements[name][case["id"]]), 3)}
            for case in cases
        ]
        summaries = {}
        for label, rows in (("all", details), ("paraphrases", [row for row in details if row["paraphrase"]])):
            summaries[label] = {"cases": len(rows), "passed": sum(row["passed"] for row in rows),
                                "median_ms": round(median(row["median_ms"] for row in rows), 3),
                                **metrics([row["rank"] for row in rows], [1, 5, 10])}
        report["methods"][name] = {"summary": summaries, "cases": details}
        print(name, summaries, flush=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
