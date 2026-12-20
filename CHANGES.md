# What changed (RAG prototype -> production RAG)

| Area | Change | Files |
|---|---|---|
| Retrieval | Hybrid search: dense + BM25, merged with RRF | backend/search.py |
| Retrieval | Cross-encoder reranking, sigmoid score in [0,1], falls back to RRF if the model fails | backend/search.py |
| Query | LLM query rewriting before the index (original question still used for cache + answer) | backend/rewrite.py, backend/main.py |
| Trust | Answer gate: refuse without an LLM call when the best score < ANSWER_MIN_SCORE | backend/gate.py, backend/main.py |
| Measurement | Chunk-level eval, ablation, per-difficulty table, refusal sweep + suggested threshold | eval_retrieval.py, eval/labels.json |
| Measurement | CI gate on HitRate@5 / MRR | .github/workflows/eval.yml |
| Security | Per-IP rate limits, optional X-API-Key for ingest/delete | backend/security.py |
| Observability | JSON event per request, /feedback endpoint | backend/telemetry.py |
| Config | New env vars (see env.example) | backend/config.py, env.example |
| Deps | fastembed>=0.4.0 (cross-encoder), rank-bm25 | requirements.txt |

| UI | Relevance slider removed; added a 3 / 5 / 10 results selector, a "Not found in your documents" state for refused answers, and a "searched as" line when the query was rewritten | frontend/src/App.jsx, SearchBar.jsx, AnswerCard.jsx, api.js |

The API still accepts `score_threshold` (default 0), but the UI no longer sends it. API responses gained optional fields (`refused`, `rewritten_query`).
Removed: references to eval_precision.py (it was not in the repo).
