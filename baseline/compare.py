"""Compare saved rankings of several methods on judged topics.

python -m baseline.compare --runs data/evaluation/runs.json --judgements data/evaluation/judgements.json --split test

runs: list of {"id", "split", "type", "top": {method: [document IDs, best first]}}.
judgements: {topic ID: {document ID: grade 0..3}}; grades 2 and 3 mean an analog.
"""
import argparse
import json
from pathlib import Path

from baseline.metrics import mean_interval, paired_difference, topic_metrics

MEASURES = ("recall", "mrr", "ndcg")


def scores(runs, judgements, methods, k=5):
    """method -> measure -> {topic ID: value}, over the topics with at least one analog."""
    result = {m: {measure: {} for measure in MEASURES} for m in methods}
    for run in runs:
        for method in methods:
            values = topic_metrics(run["top"][method], judgements[run["id"]], k)
            if values is None:
                break
            for measure in MEASURES:
                result[method][measure][run["id"]] = values[measure]
    return result


def unjudged(runs, judgements, method, k=5):
    return sum(doc_id not in judgements[run["id"]] for run in runs for doc_id in run["top"][method][:k])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--judgements", type=Path, required=True)
    parser.add_argument("--split", choices=("tune", "test"), required=True)
    parser.add_argument("--methods", nargs="+", help="default: all methods of the first topic")
    parser.add_argument("--against", help="also test this method against every other one by Recall@k")
    parser.add_argument("--cutoff", type=int, default=5)
    args = parser.parse_args(argv)
    runs = [r for r in json.loads(args.runs.read_text(encoding="utf-8")) if r["split"] == args.split]
    judgements = json.loads(args.judgements.read_text(encoding="utf-8"))
    methods = args.methods or list(runs[0]["top"])
    table = scores(runs, judgements, methods, args.cutoff)
    report = {"split": args.split, "cutoff": args.cutoff, "topics": len(runs), "topics_with_analogs": len(table[methods[0]]["recall"]), "methods": {}}
    for method in methods:
        row = {measure: dict(zip(("mean", "low", "high"), mean_interval(list(table[method][measure].values())))) for measure in MEASURES}
        if args.against and method != args.against:
            row["against"] = paired_difference(list(table[args.against]["recall"].values()), list(table[method]["recall"].values()))
        report["methods"][method] = {**row, "unjudged": unjudged(runs, judgements, method, args.cutoff)}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
