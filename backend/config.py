# ===== UPDATED FILE  (replace the whole of backend/config.py) =====
# What changed: new CACHE_* settings at the bottom. Everything above is the same.
# ======================================================================

import os
from dotenv import load_dotenv

load_dotenv()

# Embedding / vector store
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
CHROMA_PATH = os.getenv("CHROMA_PATH", "data/chroma_db")
COLLECTION_NAME = os.getenv("COLLECTION_NAME", "documents")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

# Search defaults
DEFAULT_TOP_K = int(os.getenv("DEFAULT_TOP_K", "5"))
DEFAULT_SCORE_THRESHOLD = float(os.getenv("DEFAULT_SCORE_THRESHOLD", "0.0"))

# CORS - frontend origin(s) allowed to call this API
ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:3000").split(",")
    if o.strip()
]

# Groq API key, used for answer generation (/ask and /ask/stream)
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# Semantic answer cache
# The cache lives in its own folder so it never gets committed with the corpus.
CACHE_ENABLED = os.getenv("CACHE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
CACHE_PATH = os.getenv("CACHE_PATH", "data/cache_db")
CACHE_COLLECTION = os.getenv("CACHE_COLLECTION", "answer_cache")
# Minimum cosine similarity between two questions for a cached answer to be reused.
CACHE_THRESHOLD = float(os.getenv("CACHE_THRESHOLD", "0.93"))
# Oldest entries are evicted once the cache grows past this size.
CACHE_MAX_ENTRIES = int(os.getenv("CACHE_MAX_ENTRIES", "500"))

# Hybrid retrieval + reranking
# HYBRID_ENABLED: run BM25 alongside dense search and merge with RRF.
# RERANK_ENABLED: rescore the merged pool with a cross-encoder (needs HYBRID_ENABLED or dense pool).
def _flag(name, default):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")

HYBRID_ENABLED = _flag("HYBRID_ENABLED", "true")
RERANK_ENABLED = _flag("RERANK_ENABLED", "true")
RERANKER_MODEL = os.getenv("RERANKER_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")
# How many candidates each retriever contributes, and how many go to the reranker.
RETRIEVE_CANDIDATES = int(os.getenv("RETRIEVE_CANDIDATES", "30"))
RERANK_POOL = int(os.getenv("RERANK_POOL", "10"))
RRF_K = int(os.getenv("RRF_K", "60"))

# Query rewriting (one small LLM call before retrieval; the original question is
# still what the answer model sees and what the semantic cache is keyed on).
REWRITE_ENABLED = _flag("REWRITE_ENABLED", "false")
REWRITE_MODEL = os.getenv("REWRITE_MODEL", GROQ_MODEL)
REWRITE_MIN_WORDS = int(os.getenv("REWRITE_MIN_WORDS", "3"))   # shorter queries skip the rewrite
REWRITE_TIMEOUT_S = float(os.getenv("REWRITE_TIMEOUT_S", "8"))

# Answer gate: in Ask mode, refuse (no LLM call) when the best chunk scores below
# ANSWER_MIN_SCORE. The score is the reranker sigmoid, so the gate only makes
# sense with RERANK_ENABLED. Tune with: python eval_retrieval.py (refusal sweep).
GATE_ENABLED = _flag("GATE_ENABLED", "true")
ANSWER_MIN_SCORE = float(os.getenv("ANSWER_MIN_SCORE", "0.003"))

# Security
# If ADMIN_API_KEY is set, ingest and delete endpoints require an X-API-Key header.
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "")
RATE_LIMIT_ENABLED = _flag("RATE_LIMIT_ENABLED", "true")
RATE_ASK_PER_MIN = int(os.getenv("RATE_ASK_PER_MIN", "20"))
RATE_SEARCH_PER_MIN = int(os.getenv("RATE_SEARCH_PER_MIN", "60"))
RATE_INGEST_PER_MIN = int(os.getenv("RATE_INGEST_PER_MIN", "10"))

# Observability: one JSON line per request (ephemeral on free hosts).
EVENT_LOG_ENABLED = _flag("EVENT_LOG_ENABLED", "true")
EVENT_LOG_PATH = os.getenv("EVENT_LOG_PATH", "data/logs/events.jsonl")
