# Embedding-Based Semantic Search

A full-stack RAG (Retrieval-Augmented Generation) application. Upload documents, then search or ask questions over them in natural language, with hybrid retrieval (dense + BM25), cross-encoder reranking, an answer gate that refuses when the documents don't cover the question, grounded and cited streamed answers, and a semantic cache for repeated questions. Retrieval quality is measured by a chunk-level evaluation with a CI check.

## Live Demo

**[Try it here → embedding-based-semantic-search.vercel.app](https://embedding-based-semantic-search.vercel.app/)**

The backend runs on Render's free tier, so if the app has been idle, the first request can take about a minute while the server wakes up. Documents you upload through the demo are not permanent and are cleared when the server restarts. The answer cache is also cleared on restart.

## Overview

Keyword search misses paraphrases, and embedding search misses exact terms. This project runs both (BM25 and sentence embeddings), merges the rankings with Reciprocal Rank Fusion, and reranks the top candidates with a cross-encoder. Retrieved chunks can be shown directly (Search) or passed to an LLM (Groq) to generate a grounded, cited answer (Ask). Before the LLM is called, an answer gate checks the best chunk's relevance and refuses to answer when the documents don't support it. A semantic cache sits in front of Ask: when a new question means the same thing as one already answered, the stored answer is returned without calling the LLM again.

**Core capabilities:**
- Ingest text via paste, `.txt`, `.pdf`, or `.docx` upload
- Automatic chunking (token-aware, with overlap) and embedding
- Hybrid search (dense + BM25) with cross-encoder reranking and a selectable result count (3 / 5 / 10)
- "Ask" mode: retrieval-augmented answers, including a streaming (SSE) variant
- Semantic answer cache: paraphrased questions are answered instantly, with a "Cached" badge in the UI
- Topic management (list / delete ingested documents)
- Answer gate that refuses questions the documents can't answer, plus optional LLM query rewriting (off by default)
- Per-IP rate limits, optional admin key for ingest/delete, and a JSON event log per request
- Evaluation: chunk-level retrieval ablation (HitRate, MRR, nDCG) with a refusal sweep and a CI check, plus a cache harness (hit rate / wrong-hit rate / latency)

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18 + Vite, Tailwind CSS, Framer Motion, React Markdown |
| Backend | FastAPI (Python), Pydantic v2 |
| Embeddings | `fastembed` (ONNX Runtime) running `all-MiniLM-L6-v2` |
| Vector store | ChromaDB (persistent, cosine similarity) |
| Keyword retrieval | `rank-bm25` (BM25Okapi), merged with dense results via Reciprocal Rank Fusion |
| Reranker | `fastembed` cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`, ONNX) |
| Query rewriting | One small Groq call before retrieval (optional, off by default) |
| Answer cache | A second ChromaDB collection holding past questions as embeddings |
| Chunking | `tiktoken` (`cl100k_base` token-aware splitting) |
| Answer generation | Groq API (`openai/gpt-oss-20b` by default, configurable via `GROQ_MODEL`) |
| File parsing | PyMuPDF (PDF), `python-docx` (DOCX) |

## Architecture

```
                    ┌─────────────────────┐
                    │   React Frontend     │
                    │  (search / ask / UI) │
                    └──────────┬───────────┘
                               │ REST + SSE
                    ┌──────────▼───────────┐
                    │   FastAPI Backend     │
                    │  (backend/main.py)    │
                    └───┬───────────┬───────┘
                        │           │
           ┌────────────▼───┐   ┌───▼──────────────────┐
           │ Ingestion       │   │ Search / RAG          │
           │ (chunk + embed) │   │ dense + BM25 -> RRF   │
           │                 │   │ -> rerank -> gate ->  │
           │                 │   │ generate, cache       │
           └────────┬────────┘   └───┬───────────────────┘
                    │                │
                    ▼                ▼
              ┌───────────────────────────┐
              │   ChromaDB (persistent)    │
              │   data/chroma_db/  (docs)  │
              │   data/cache_db/  (cache)  │
              └───────────────────────────┘
                               │
                    ┌──────────▼───────────┐
                    │  Groq API (LLM)       │
                    │  answer generation    │
                    └───────────────────────┘
```

## Project Structure

```
Embedding-Based-Semantic-Search/
├── .github/workflows/eval.yml  # CI: fails the build if retrieval quality regresses
├── CHANGES.md              # Summary of the prototype -> production changes
├── backend/
│   ├── main.py            # FastAPI app & routes
│   ├── config.py          # Env-driven configuration
│   ├── models.py          # Pydantic request/response schemas
│   ├── search.py          # Query embedding, dense + BM25 retrieval, RRF merge, reranking, topic list/delete
│   ├── generate.py        # Groq-based answer generation (sync + streaming)
│   ├── cache.py           # Semantic answer cache (lookup / store / clear / stats)
│   ├── rewrite.py         # Query rewriting (one small LLM call, falls back to the original)
│   ├── gate.py            # Answer gate: refuse when retrieval is weak
│   ├── security.py        # Per-IP rate limits + optional admin API key
│   ├── telemetry.py       # One JSON event per request
│   ├── file_ingest.py     # PDF/DOCX/TXT upload → text extraction → ingest
│   └── paste_ingest.py    # Pasted-text ingest
├── ingestion/
│   ├── chunker.py         # Token-aware overlapping chunking (tiktoken)
│   └── embedder.py        # Batch embedding (fastembed) + upsert into ChromaDB
├── frontend/
│   ├── src/
│   │   ├── components/    # SearchBar, ResultCard, AnswerCard, TopicList, UploadFile, etc.
│   │   ├── api.js         # Fetch wrappers for /search, /ask, /ask/stream, /ingest, /topics
│   │   ├── App.jsx
│   │   └── main.jsx
│   └── package.json
├── data/
│   ├── raw/                # Source corpus (AI, climate change, quantum computing .txt files)
│   ├── chroma_db/          # Persisted vector store (committed, ships the sample corpus)
│   └── cache_db/           # Answer cache (created at runtime, git-ignored)
├── eval/labels.json        # 61 in-corpus + 10 out-of-corpus labelled queries
├── eval_retrieval.py       # Ablation (dense / hybrid / rerank / rewrite) + refusal sweep
├── eval_cache.py           # Cache hit rate / wrong-hit rate / latency + threshold sweep
├── requirements.txt
├── env.example
└── .gitignore
```

## How It Works

### 1. Ingestion
Text (pasted, or extracted from an uploaded `.txt`/`.pdf`/`.docx`) is split into overlapping chunks using `tiktoken`'s `cl100k_base` encoding — by default **400 tokens per chunk with 80 tokens of overlap** — so context isn't lost at chunk boundaries. Each chunk is tagged with metadata (`doc_id`, `filename`, `source`, `chunk_index`).

### 2. Embedding & Storage
Each chunk is embedded with the `all-MiniLM-L6-v2` model via `fastembed` (ONNX Runtime, no PyTorch required) in batches of 16, and upserted into a persistent ChromaDB collection configured for cosine similarity. Ingestion reuses the embedding model and collection already loaded for search, which keeps memory low on small servers. It is also idempotent — re-running it overwrites existing chunk IDs rather than duplicating them.

### 3. Retrieval (hybrid search + reranking)

Dense-only retrieval misses exact terms (names, acronyms, rare jargon); keyword-only retrieval misses paraphrases. Retrieval therefore runs both and merges them:

```
query -> dense top 30 (Chroma, cosine)  --+
      -> BM25 top 30 (rank-bm25)        --+--> Reciprocal Rank Fusion --> top 30 pool
                                                     |
                                    cross-encoder rerank (ONNX, fastembed)
                                                     |
                                       top_k chunks, score in [0, 1]
```

- **RRF** scores each chunk `sum(1 / (60 + rank))` across the two lists, so a chunk ranked well by both retrievers wins and no score calibration between BM25 and cosine is needed.
- **Reranker:** a cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2` by default) reads query and chunk together. Its raw logit goes through a sigmoid so the result is a `[0, 1]` relevance score. That is the number behind the UI's score bars and the answer gate. The UI has no relevance slider: reranker scores cluster near 0 and 1, so a percentage dial would behave like a switch. Quality control is the gate (Ask) and the result-count selector (Search).
- **Graceful fallback:** if the reranker fails to load, search falls back to normalised RRF scores instead of erroring.
- The BM25 index is built in memory from the Chroma collection and rebuilt after every ingest or delete.
- Switches: `HYBRID_ENABLED=false` gives dense-only; `RERANK_ENABLED=false` skips the cross-encoder.

### 4. Ask (RAG)

```
question -> semantic cache lookup (original question)
         -> query rewrite (one small LLM call)
         -> hybrid retrieval + rerank
         -> answer gate: best score < ANSWER_MIN_SCORE ? refuse : continue
         -> grounded, cited answer from Groq (streamed over SSE)
```

- **Query rewriting** (`backend/rewrite.py`): a short Groq call fixes typos, spells out abbreviations and adds the technical terms a matching passage would contain. Only the index sees the rewritten query; the cache key and the answer model use the original question. Queries under `REWRITE_MIN_WORDS` words skip it, and any failure falls back to the original question. It is off by default because it did not improve retrieval in the eval below; set `REWRITE_ENABLED=true` to try it.
- **Answer gate** (`backend/gate.py`): if the strongest retrieved chunk scores below `ANSWER_MIN_SCORE`, Ask returns "not found in your documents" with `refused: true` and makes no LLM call. This is the per-answer quality check: the LLM only sees context that cleared a bar. Tune the threshold with `eval_retrieval.py` (see Evaluation).
- The LLM is instructed to answer only from the context and cite sources by filename. `/ask` returns the full answer; `/ask/stream` sends retrieved-chunk metadata first, then tokens.

### 5. Semantic Answer Cache
`/ask` and `/ask/stream` check a cache before retrieving chunks or calling the LLM. The question is embedded once; if an earlier question has cosine similarity of at least `CACHE_THRESHOLD` (default `0.93`), its stored answer and sources are returned immediately and the response is flagged `cached: true`. Otherwise the normal pipeline runs and the finished answer is stored.

```
question -> embed once
   |
   +-> look up a similar past question (same top_k / score threshold / model)
   |
   +-- HIT  -> return stored answer + sources (no LLM call)
   +-- MISS -> retrieve chunks -> Groq -> answer -> store in cache
```

- **Separate store:** the cache lives in its own ChromaDB folder (`data/cache_db`), so it never mixes with the document corpus or gets committed with it.
- **Safe reuse:** an entry is only reused when `top_k`, `score_threshold`, and the Groq model all match.
- **Invalidation:** the cache is cleared whenever a document is ingested or a topic is deleted, so answers never go stale.
- **Failure-tolerant:** a cache error never breaks Ask; it falls back to the normal pipeline.
- **Bounded:** the oldest entries are evicted once `CACHE_MAX_ENTRIES` is exceeded.
- **Switch:** set `CACHE_ENABLED=false` to turn it off without a code change.

On a cache hit the streaming endpoint replays the stored answer in one piece, so it appears at once instead of token by token.

### 6. Topic Management
Ingested documents are tracked by filename stem. `/topics` lists every distinct document currently in the collection; deleting a topic removes all of its chunks from ChromaDB.

## Evaluation

### Retrieval quality

`eval_retrieval.py` scores retrieval at the **chunk level** against `eval/labels.json`: 61 in-corpus queries (easy keyword, medium paraphrased, hard cross-topic) and 10 out-of-corpus queries. A chunk counts as relevant if it contains one of the query's `must_contain` phrases, so labels match on text and survive re-chunking. It reports HitRate@k, Precision@k, MRR and nDCG@k for each stage, so every piece of the pipeline is justified by a measurement:

| Mode | What it adds |
| --- | --- |
| `dense` | baseline: embeddings + cosine |
| `hybrid` | + BM25, merged with RRF |
| `hybrid+rerank` | + cross-encoder reranking |
| `hybrid+rerank+rewrite` | + LLM query rewriting (runs when `GROQ_API_KEY` is set) |

```
python eval_retrieval.py          # stop the backend first; two processes shouldn't share a Chroma folder
```

**Results** (61 in-corpus queries, k=5, reranking pool of 10, CPU laptop):

| Mode | Hit@5 | MRR | nDCG@5 | ms/query |
| --- | --- | --- | --- | --- |
| dense | 0.803 | 0.690 | 0.521 | 3 |
| hybrid (BM25 + RRF) | 0.967 | 0.824 | 0.713 | 9 |
| hybrid + rerank | 0.984 | 0.940 | 0.823 | 662 |
| hybrid + rerank + rewrite | 0.984 | 0.943 | 0.829 | 688 (+ one LLM call) |

- Hybrid search lifts Hit@5 from 0.80 to 0.97 because BM25 catches exact terms that embeddings miss; reranking then puts the right chunk first (MRR 0.82 to 0.94).
- **Rerank pool size** is the speed/quality dial. A pool of 30 scored Hit@5 1.000 / MRR 0.963 at about 2.7 s per query; a pool of 10 scored 0.984 / 0.940 at about 0.66 s, so the default is 10. The gap is one query out of 61.
- Query rewriting was a wash (MRR 0.927 to 0.943 across two runs, against 0.940 to 0.963 without it) and adds an LLM call, so it ships **off by default** (`REWRITE_ENABLED=false`). It may still help on vague or multi-turn queries, which this set does not cover.
- Answer gate: with `ANSWER_MIN_SCORE=0.003`, all 10 out-of-corpus queries were refused and none of the in-corpus ones. The out-of-corpus set is unrelated trivia, so near-topic questions are a harder test.

The script also runs a **refusal sweep**: for a range of thresholds it shows how many out-of-corpus questions the gate would refuse against how many in-corpus questions it would wrongly refuse, and prints a suggested `ANSWER_MIN_SCORE`.

**CI:** `.github/workflows/eval.yml` runs the eval on every push and fails the build if hybrid+rerank `HitRate@5` or `MRR` fall below the thresholds in the workflow (`--min-hit`, `--min-mrr`). Tighten them to just under your first real numbers.

Labels are phrase-level and written by hand, so treat the scores as a regression guard and an ablation tool rather than a benchmark.

### Cache behaviour
`eval_cache.py` stores 20 original questions in a temporary cache, then probes it with 20 paraphrases (which should hit) and 16 different-but-similar questions (which should not). It prints a threshold sweep showing paraphrase hit rate against wrong hits at each cutoff, the closest near-misses, and the latency of a cache hit. With `--groq N` it also times N real cache misses for comparison.

```bash
python eval_cache.py            # stop the backend first; two processes shouldn't share a Chroma folder
python eval_cache.py --groq 5
```

The probe set is small and hand-written, so treat the results as a guide for choosing `CACHE_THRESHOLD`, not as a benchmark.

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Service message, active Groq model, and which pipeline stages are on |
| `GET` | `/health` | Collection stats + readiness check |
| `GET` | `/cache/stats` | Cache entries, hits, misses, hit rate, threshold |
| `POST` | `/search` | Semantic search — returns scored chunks |
| `POST` | `/ask` | RAG answer generation (blocking); response includes `cached`, `cache_similarity`, `refused` and `rewritten_query` |
| `POST` | `/ask/stream` | RAG answer generation (SSE streaming); the metadata event includes `cached`, `refused` and `rewritten_query` |
| `POST` | `/ingest/text` | Ingest pasted text under a title (clears the cache) |
| `POST` | `/ingest/file` | Ingest an uploaded `.pdf` / `.txt` / `.docx` (max 20 MB; clears the cache) |
| `POST` | `/feedback` | Thumbs up/down on an answer, written to the event log |
| `GET` | `/topics` | List all ingested topics/documents |
| `DELETE` | `/topics/{topic_name}` | Delete a topic and all its chunks (clears the cache) |

Interactive docs are available at `/docs` (Swagger UI) once the backend is running.

## Setup

### Prerequisites
- Python 3.10+
- Node.js 18+
- A [Groq API key](https://console.groq.com/) (only required for `/ask` and `/ask/stream`)

### Backend

```bash
# from the project root
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp env.example .env             # Windows: copy env.example .env  -- then fill in GROQ_API_KEY

uvicorn backend.main:app --reload --port 8000
# or: python -m uvicorn backend.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

By default the frontend expects the API at `http://localhost:8000` (override with `VITE_API_URL`).

### Environment Variables (`.env`)

| Variable | Default | Description |
|---|---|---|
| `GROQ_API_KEY` | — | Required for `/ask` and `/ask/stream` |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Groq model used for answer generation |
| `ALLOWED_ORIGINS` | `http://localhost:5173,http://localhost:3000` | CORS allow-list (comma-separated, no trailing slashes) |
| `CHROMA_PATH` | `data/chroma_db` | ChromaDB persistence directory |
| `COLLECTION_NAME` | `documents` | ChromaDB collection name |
| `DEFAULT_TOP_K` | `5` | Default number of chunks retrieved |
| `DEFAULT_SCORE_THRESHOLD` | `0.0` | Default minimum similarity score |
| `CACHE_ENABLED` | `true` | Turn the semantic cache on or off |
| `CACHE_PATH` | `data/cache_db` | Cache persistence directory |
| `CACHE_COLLECTION` | `answer_cache` | Cache collection name |
| `CACHE_THRESHOLD` | `0.93` | Minimum cosine similarity between questions for a cache hit |
| `CACHE_MAX_ENTRIES` | `500` | Oldest cache entries are evicted beyond this |
| `HYBRID_ENABLED` | `true` | BM25 + dense with RRF (false = dense only) |
| `RERANK_ENABLED` | `true` | Cross-encoder reranking of the merged pool |
| `RERANKER_MODEL` | `Xenova/ms-marco-MiniLM-L-6-v2` | fastembed cross-encoder |
| `RETRIEVE_CANDIDATES` | `30` | Candidates per retriever |
| `RERANK_POOL` | `10` | Merged candidates passed to the reranker (smaller = faster) |
| `REWRITE_ENABLED` | `false` | LLM query rewriting before retrieval (did not help in the eval) |
| `REWRITE_MIN_WORDS` | `3` | Shorter queries skip rewriting |
| `GATE_ENABLED` | `true` | Refuse to answer when retrieval is weak |
| `ANSWER_MIN_SCORE` | `0.003` | Gate threshold on the reranker score; tune with `eval_retrieval.py` |
| `ADMIN_API_KEY` | unset | If set, ingest/delete require an `X-API-Key` header |
| `RATE_LIMIT_ENABLED` | `true` | Per-IP rate limits (`RATE_ASK_PER_MIN`, `RATE_SEARCH_PER_MIN`, `RATE_INGEST_PER_MIN`) |
| `EVENT_LOG_ENABLED` | `true` | One JSON line per request to `EVENT_LOG_PATH` |

### Loading the Sample Corpus

`data/raw/` ships with three sample topic documents (AI, climate change, quantum computing). Ingest them via the `/ingest/file` endpoint or the frontend's upload UI to populate the vector store before searching.

## Deployment (Free Tier)

The embedder uses `fastembed` instead of PyTorch so the backend fits in the 512 MB of RAM that free hosts provide.

**Backend (Render free web service)**
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
- Environment variables: `GROQ_API_KEY`, `GROQ_MODEL`, `ALLOWED_ORIGINS` (set to your frontend URL), `PYTHON_VERSION=3.11.9`. The `CACHE_*` variables are optional.
- Commit `data/chroma_db/` so the sample corpus is available on every deploy. Do not commit `data/cache_db/`.
- CORS also accepts any `*.vercel.app` origin through a regex in `backend/main.py`; tighten it to your project name if you want a stricter policy.

**Frontend (Netlify, Cloudflare Pages, or Vercel)**
- Root directory: `frontend`
- Build command: `npm run build`
- Output directory: `dist`
- Environment variable: `VITE_API_URL` set to your backend URL (no trailing slash)

**Free-tier limitations**
- Free web services sleep after 15 minutes of inactivity, so the first request afterward takes about a minute.
- Disk storage is ephemeral: documents ingested through the UI, and cached answers, are lost on restart. Only what is committed in `data/chroma_db/` persists. To keep uploads, attach a persistent disk and point `CHROMA_PATH` at it.
- The API has per-IP rate limits (in memory, single worker). Set `ADMIN_API_KEY` to require a key for ingest and delete; note the bundled frontend does not send one, so enable it only if you also update `frontend/src/api.js`.
- Two ONNX models (embedder + reranker) plus Chroma are loaded in the 512 MB free tier. If it runs out of memory, set `RERANK_ENABLED=false` or use a smaller reranker.

## Notes

- Re-ingesting a document with the same title/filename overwrites its existing chunks rather than duplicating them.
- Scanned/image-only PDFs aren't supported — text extraction requires a text layer (no OCR).
- Groq retires models periodically. If `/ask` returns a `model_not_found` error, set `GROQ_MODEL` to a current model from [Groq's supported models list](https://console.groq.com/docs/models).
- If an answer ever looks wrong or stale, set `CACHE_ENABLED=false` to rule out the cache.
- Never commit `.env`; it holds your API key. It is listed in `.gitignore`.
