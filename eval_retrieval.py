"""
Chunk-level retrieval evaluation: an ablation across retrieval modes, a
per-difficulty breakdown, and a refusal-threshold sweep for the answer gate.

Labels (eval/labels.json) - a list of:
  {"query": "...", "type": "in_corpus", "difficulty": "easy|medium|hard",
   "must_contain": ["phrase", ...]}
  {"query": "...", "type": "out_of_corpus", "must_contain": []}

A retrieved chunk is RELEVANT if its text contains any `must_contain` phrase
(case-insensitive). The match is on text, not chunk IDs, so labels survive
re-chunking. Broad phrases (e.g. "qubit") match many chunks and make a query
easy; prefer distinctive phrases when you add labels.

Metrics (in_corpus): HitRate@k (any relevant chunk in top k), Precision@k,
MRR, nDCG@k (binary relevance, ideal ranking from the real number of relevant
chunks in the corpus).

Modes: dense | hybrid (BM25+dense, RRF) | hybrid+rerank | hybrid+rerank+rewrite
(the last one only runs when GROQ_API_KEY is set).

Run from the project root, with the backend stopped:
  python eval_retrieval.py
  python eval_retrieval.py --k 5 --min-hit 0.85 --min-mrr 0.70   # CI gate: exit 1 on regression
Results are also written to eval/results.json.
"""
import argparse
import json
import math
import sys
import time
from collections import defaultdict

from backend import config
from backend.search import dense_search, hybrid_search, embed_query, _get_bm25
from backend.rewrite import rewrite_query


def is_relevant(text, phrases):
    t = text.lower()
    return any(p.lower() in t for p in phrases)


def query_metrics(hits, phrases, k, total_relevant):
    rel = [is_relevant(h["text"], phrases) for h in hits[:k]]
    hit = 1.0 if any(rel) else 0.0
    prec = sum(rel) / k
    mrr = next((1.0 / (i + 1) for i, r in enumerate(rel) if r), 0.0)
    dcg = sum(1.0 / math.log2(i + 2) for i, r in enumerate(rel) if r)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(min(k, max(1, total_relevant))))
    return hit, prec, mrr, dcg / idcg


def suggest_threshold(in_scores, ooc_scores):
    """Pick the cutoff t (refuse when score < t) maximizing
    (share of out-of-corpus refused) - (share of in-corpus wrongly refused)."""
    cands = sorted(set(in_scores + ooc_scores))
    best = (-2.0, 0.0, 0.0, 0.0)
    for lo, hi in zip(cands, cands[1:] + [cands[-1] + 1e-6]):
        t = (lo + hi) / 2
        ooc = sum(s < t for s in ooc_scores) / len(ooc_scores)
        wrong = sum(s < t for s in in_scores) / len(in_scores)
        if ooc - wrong > best[0]:
            best = (ooc - wrong, t, ooc, wrong)
    return best[1:]  # threshold, ooc_refused, wrongly_refused


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default="eval/labels.json")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--min-hit", type=float, default=None, help="fail if hybrid+rerank HitRate@k is below this")
    ap.add_argument("--min-mrr", type=float, default=None, help="fail if hybrid+rerank MRR is below this")
    args = ap.parse_args()
    k = args.k

    labels = json.load(open(args.labels, encoding="utf-8"))
    in_q = [x for x in labels if x["type"] == "in_corpus"]
    out_q = [x for x in labels if x["type"] == "out_of_corpus"]
    print(f"{len(in_q)} in-corpus queries, {len(out_q)} out-of-corpus queries, k={k}\n")

    _, rows = _get_bm25()
    total_rel = {}
    for x in in_q:
        n = sum(is_relevant(r["text"], x["must_contain"]) for r in rows)
        total_rel[x["query"]] = n
        if n == 0:
            print(f"  [label warning] no chunk contains {x['must_contain']} for: {x['query']}")

    embs = {x["query"]: embed_query(x["query"]) for x in labels}
    rewritten = {}
    can_rewrite = bool(config.GROQ_API_KEY) and config.REWRITE_ENABLED
    if can_rewrite:
        print("Rewriting queries with Groq...")
        for x in labels:
            rewritten[x["query"]] = rewrite_query(x["query"])
            time.sleep(0.2)  # be gentle with rate limits

    modes = {
        "dense": lambda q, n: dense_search(q, top_k=n, query_embedding=embs[q]),
        "hybrid": lambda q, n: hybrid_search(q, top_k=n, query_embedding=embs[q], use_rerank=False),
        "hybrid+rerank": lambda q, n: hybrid_search(q, top_k=n, query_embedding=embs[q], use_rerank=True),
    }
    if can_rewrite:
        modes["hybrid+rerank+rewrite"] = lambda q, n: hybrid_search(
            rewritten[q], top_k=n, query_embedding=None, use_rerank=True
        )

    results = {}
    by_diff = defaultdict(lambda: defaultdict(list))
    header = f"{'mode':<24}{'Hit@k':>8}{'P@k':>8}{'MRR':>8}{'nDCG@k':>9}{'ms/query':>10}"
    print("\n" + header + "\n" + "-" * len(header))
    for name, fn in modes.items():
        agg = [0.0, 0.0, 0.0, 0.0]
        t0 = time.time()
        for x in in_q:
            m = query_metrics(fn(x["query"], k), x["must_contain"], k, total_rel[x["query"]])
            for i in range(4):
                agg[i] += m[i]
            by_diff[name][x.get("difficulty", "?")].append(m)
        ms = (time.time() - t0) * 1000 / max(1, len(in_q))
        n = max(1, len(in_q))
        results[name] = {"hit": agg[0] / n, "precision": agg[1] / n, "mrr": agg[2] / n,
                         "ndcg": agg[3] / n, "ms_per_query": ms}
        print(f"{name:<24}{agg[0]/n:>8.3f}{agg[1]/n:>8.3f}{agg[2]/n:>8.3f}{agg[3]/n:>9.3f}{ms:>10.1f}")

    print("\nBy difficulty (HitRate@k / MRR):")
    diffs = sorted({d for m in by_diff.values() for d in m})
    print(f"{'mode':<24}" + "".join(f"{d + ' (n=' + str(len(by_diff['dense'][d])) + ')':>20}" for d in diffs))
    for name in modes:
        cells = []
        for d in diffs:
            ms_ = by_diff[name][d]
            cells.append(f"{sum(m[0] for m in ms_)/len(ms_):.2f} / {sum(m[2] for m in ms_)/len(ms_):.2f}")
        print(f"{name:<24}" + "".join(f"{c:>20}" for c in cells))

    suggestion = None
    if out_q:
        gate_mode = "hybrid+rerank+rewrite" if can_rewrite else "hybrid+rerank"
        fn = modes[gate_mode]
        top1 = lambda q: (fn(q["query"], 1) or [{"score": 0.0}])[0]["score"]
        in_scores = [top1(x) for x in in_q]
        ooc_scores = [top1(x) for x in out_q]
        print(f"\nRefusal sweep for the answer gate ({gate_mode}; refuse when top-1 score < threshold)")
        print(f"{'threshold':>10}{'OOC refused':>14}{'in-corpus wrongly refused':>28}")
        for th in [0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5]:
            print(f"{th:>10}{sum(s < th for s in ooc_scores)/len(ooc_scores):>14.0%}"
                  f"{sum(s < th for s in in_scores)/len(in_scores):>28.0%}")
        t, ooc, wrong = suggest_threshold(in_scores, ooc_scores)
        suggestion = {"ANSWER_MIN_SCORE": round(t, 4), "ooc_refused": ooc, "wrongly_refused": wrong}
        print(f"\nSuggested ANSWER_MIN_SCORE={t:.4f}  (refuses {ooc:.0%} of out-of-corpus, "
              f"wrongly refuses {wrong:.0%} of in-corpus). Set it in your .env.")
        print(f"Your current setting: ANSWER_MIN_SCORE={config.ANSWER_MIN_SCORE}")

    json.dump({"k": k, "modes": results, "gate_suggestion": suggestion},
              open("eval/results.json", "w"), indent=2)

    ok = True
    final = results["hybrid+rerank"]
    if args.min_hit is not None and final["hit"] < args.min_hit:
        print(f"\nFAIL: hybrid+rerank HitRate@{k} {final['hit']:.3f} < {args.min_hit}")
        ok = False
    if args.min_mrr is not None and final["mrr"] < args.min_mrr:
        print(f"\nFAIL: hybrid+rerank MRR {final['mrr']:.3f} < {args.min_mrr}")
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
