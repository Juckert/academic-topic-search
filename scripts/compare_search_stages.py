"""Measure each search stage on titles, source fields and synthetic annotations."""
import argparse
from collections import defaultdict
from copy import copy
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from baseline.dense import DenseSearch
from baseline.metrics import metrics
from topic_search.corpus import load_corpus
from topic_search.pipeline import ROOT, SearchPipeline, calm_capitals, tokenize
from topic_search.rerank import CrossEncoderReranker

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("archive", type=Path, help="Archive with synthetic annotations")
    parser.add_argument("content_cases", type=Path)
    parser.add_argument("challenge_cases", type=Path)
    parser.add_argument("models", type=Path, help="Parent directory of both downloaded model directories")
    parser.add_argument("output", type=Path)
    parser.add_argument("--repetitions", type=int, default=2)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("--repetitions must be positive")
    paths = {name: getattr(args, name).resolve() for name in ("archive", "original", "content_cases", "challenge_cases")}
    inputs = {name: digest(path) for name, path in paths.items()}
    cases = [{**c, "suite": suite} for suite in ("content", "challenge") for c in read(paths[suite+"_cases"])]
    if not cases or len(cases) != len({c["id"] for c in cases}):
        raise ValueError("Expected distinct nonempty cases")
    positive = [c for c in cases if c["positive"]]
    negative = [c for c in cases if not c["positive"]]
    contrasts = [c for c in positive if c["negative"]]
    if not positive:
        raise ValueError("Expected at least one query with a labelled expected project")

    profile = read(ROOT/"configs/search.json")
    mapping = read(ROOT/profile["corpus_config"])
    model = read(ROOT/profile["dense_config"])
    cross_config = read(ROOT/"configs/reranker.json")
    for config in (model, cross_config):
        config["model_dir"] = str(args.models.resolve() / Path(config["model_dir"]).name)
    bm25_plain = read(ROOT/"configs/bm25.json")
    bm25_stems = read(ROOT/profile["bm25_config"])
    rrf_config = read(ROOT/profile["rrf_config"])
    original_mapping = {**mapping, "path": str(paths["original"]), "include_synthetic_annotations": False}
    annotated_mapping = {**mapping, "path": str(paths["archive"]), "include_synthetic_annotations": True}
    corpora = {
        "titles": load_corpus({**original_mapping, "include_annotation": False}, ROOT),
        "original": load_corpus(original_mapping, ROOT),
        "annotated": load_corpus(annotated_mapping, ROOT),
    }
    def identity(corpus):
        return [(d.id,d.title,d.metadata) for d in corpus.topics]

    assert identity(corpora["titles"])==identity(corpora["original"])==identity(corpora["annotated"])
    assert all(o.annotation is None or a.annotation.endswith("\n"+o.annotation)
               for o,a in zip(corpora["original"].topics,corpora["annotated"].topics))
    ids = {doc.id for doc in corpora["original"].topics}
    for case in cases:
        if not set(case["positive"] + case["negative"]) <= ids:
            raise ValueError(f'{case["id"]}: unknown labelled project')

    def docs(corpus):
        return [(d.id,d.text) for d in corpus.topics]

    dense=DenseSearch(docs(corpora["annotated"]),model)
    models = {key:dense.reindexed(docs(corpus)) if key!="annotated" else dense for key,corpus in corpora.items()}
    cross = CrossEncoderReranker(cross_config,ROOT)

    limit=10
    methods=("bm25","bm25_stems","e5","rrf","mvp","reranker")
    pipelines = {}
    for key,corpus in corpora.items():
        engine=models[key]
        common={"candidate_limit":limit,"top_k":limit}
        pipelines[key]={
            "bm25":SearchPipeline(corpus,method="bm25",bm25_config=bm25_plain,**common),
            "bm25_stems":SearchPipeline(corpus,method="bm25",bm25_config=bm25_stems,**common),
            "e5":SearchPipeline(corpus,method="dense",dense=copy(engine),**common),
            "rrf":SearchPipeline(corpus,method="hybrid",dense=copy(engine),bm25_config=bm25_stems,rrf_config=rrf_config,**common),
            "mvp":SearchPipeline._assemble({**profile,**common},corpus,copy(engine),reranker=None),
        }

    def compare(key,query):
        pipe=pipelines[key]
        rankings, elapsed = {}, {}
        for name,pipeline in pipe.items():
            started=perf_counter()
            rankings[name]=[hit["id"] for hit in pipeline.search(query,top_k=limit)["hits"]]
            elapsed[name]=(perf_counter()-started)*1000
        before=rankings["rrf"]
        assert len(set(before))==limit and set(before)==set(rankings["mvp"])
        normalized=calm_capitals(query.strip())
        exact={p for p in before if tokenize(pipe["rrf"].docs[p].title)==tokenize(normalized.split("\n",1)[0])}
        start=perf_counter()
        scores=cross.score(normalized,[pipe["rrf"].docs[p].text for p in before])
        best=max(scores)
        rankings["reranker"]=[p for p,_ in sorted(zip(before,scores),
            key=lambda item:(-(best if item[0] in exact else item[1]),item[0] not in exact,item[0]))]
        elapsed["reranker"]=elapsed["rrf"]+(perf_counter()-start)*1000
        assert set(before)==set(rankings["reranker"])
        return rankings,elapsed

    for key in corpora:
        compare(key,cases[-1]["query"])
    print("Models ready; three corpora and six variants per corpus.",flush=True)
    rows={scope:{name:{} for name in methods} for scope in corpora}
    times=defaultdict(list)
    repetitions=args.repetitions
    for sweep in range(repetitions):
        order=cases if sweep%2==0 else list(reversed(cases))
        for index,c in enumerate(order,1):
            key=c["id"]
            scopes=list(corpora) if (index+sweep)%2 else list(reversed(corpora))
            for scope in scopes:
                rankings,t=compare(scope,c["query"])
                for name in methods:
                    times[scope,name,key].append(t[name])
                    ids=rankings[name]
                    pos={p:i for i,p in enumerate(ids,1)}
                    row={"rank":min((pos[p] for p in c["positive"] if p in pos),default=None),
                         "positive_ranks":{p:pos.get(p) for p in c["positive"]},
                         "marked_ranks":{p:pos.get(p) for p in c["negative"]},
                         "order":ids}
                    if rows[scope][name].setdefault(key,row)!=row:
                        raise RuntimeError(f"Unstable ranking for {scope} {name} {key}")
            if index%10==0:
                print(f"Sweep {sweep+1}/{repetitions}: {index}/{len(cases)}",flush=True)

    summary={}
    for scope,variants in rows.items():
        summary[scope]={}
        for name,results in variants.items():
            expected=[results[c["id"]]["rank"] for c in positive]
            for c in cases:
                results[c["id"]]["median_ms"]=round(median(times[scope,name,c["id"]]),3)
            summary[scope][name]={
                "top1":sum(r==1 for r in expected),"top5":sum(r is not None and r<=5 for r in expected),
                "top10":sum(r is not None for r in expected),"mrr_at_10":metrics(expected,[10])["mrr@10"],
                "target_above_marked_alternatives":sum(
                    results[c["id"]]["rank"] is not None and all(
                        v is None or results[c["id"]]["rank"]<v for v in results[c["id"]]["marked_ranks"].values())
                    for c in contrasts),
                "marked_top5_without_confirmed_analog":sum(any(v is not None and v<=5
                        for v in results[c["id"]]["marked_ranks"].values()) for c in negative),
                "median_ms":round(median(median(times[scope,name,c["id"]]) for c in cases),3),
            }
            print(scope,name,summary[scope][name],flush=True)

    effects=[]
    def effect(kind,before,after):
        a=summary[before[0]][before[1]]
        b=summary[after[0]][after[1]]
        records_a=rows[before[0]][before[1]]
        records_b=rows[after[0]][after[1]]
        pairs=[(records_a[c["id"]]["rank"],records_b[c["id"]]["rank"]) for c in positive]
        better=sum((x or 11)>(y or 11) for x,y in pairs)
        worse=sum((x or 11)<(y or 11) for x,y in pairs)
        gain1=sum(x!=1 and y==1 for x,y in pairs)
        loss1=sum(x==1 and y!=1 for x,y in pairs)
        assert b["top1"]-a["top1"]==gain1-loss1
        return {"kind":kind,"before":before,"after":after,"top1_gain":gain1,"top1_loss":loss1,
                "rank_improved":better,"rank_worsened":worse,
                "delta":{field:round(b[field]-a[field],6) for field in
                         ("top1","top5","top10","mrr_at_10","marked_top5_without_confirmed_analog","median_ms")}}

    for scope in corpora:
        for old,new in (("bm25","bm25_stems"),("bm25_stems","e5"),("bm25_stems","rrf"),("e5","rrf"),
                        ("rrf","mvp"),("rrf","reranker")):
            effects.append(effect("method",(scope,old),(scope,new)))
    for name in methods:
        effects.append(effect("original_fields",("titles",name),("original",name)))
        effects.append(effect("annotations",("original",name),("annotated",name)))

    report={"inputs":inputs,"projects":len(corpora["annotated"].topics),
            "query_count":len(cases),"positive_count":len(positive),"negative_count":len(negative),
            "contrast_count":len(contrasts),"candidate_limit":limit,"repetitions":repetitions,
            "embedding_model":{key:model[key] for key in ("model_id","revision","device","threads","max_length")},
            "reranker_model":{key:cross_config[key] for key in ("model_id","revision","device","threads","max_length")},
            "bm25":bm25_plain,"bm25_stems":bm25_stems,"rrf":rrf_config,
             "cases":[{key:c[key] for key in ("id","suite","type")} | {"has_expected_project":bool(c["positive"])} for c in cases],
            "summary":summary,"effects":effects,
            "results":{scope:{name:{case_id:{"rank":r["rank"],"marked_top5":any(v is not None and v<=5
                        for v in r["marked_ranks"].values()),"median_ms":r["median_ms"]}
                     for case_id,r in by_case.items()} for name,by_case in variants.items()} for scope,variants in rows.items()}}
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
