# ===== UPDATED FILE  (replace the whole of backend/search.py) =====
# What changed:
#   1. CHROMA_PATH and COLLECTION_NAME now come from config (were hardcoded)
#   2. New function embed_query()
#   3. search() accepts an optional query_embedding so the question is embedded once
# ======================================================================

import os
import re
import math
import logging
from typing import List, Dict, Optional
from fastembed import TextEmbedding
import chromadb
from chromadb.config import Settings

from backend import config

logger = logging.getLogger(__name__)

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
CHROMA_PATH = config.CHROMA_PATH
COLLECTION_NAME = config.COLLECTION_NAME

_model: Optional[TextEmbedding] = None
_collection = None


def _get_model() -> TextEmbedding:
    global _model
    if _model is None:
        logger.info("Loading embedding model: %s", MODEL_NAME)
        _model = TextEmbedding(MODEL_NAME)
    return _model


def _get_collection():
    global _collection
    if _collection is None:
        client = chromadb.PersistentClient(
            path=CHROMA_PATH,
            settings=Settings(anonymized_telemetry=False),
        )
        _collection = client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
    return _collection


def embed_query(query: str) -> List[float]:
    """Embed one query string. Reused by the cache lookup and by search()."""
    model = _get_model()
    return [v.tolist() for v in model.embed([query])][0]


def dense_search(
    query: str,
    top_k: int = 5,
    score_threshold: float = 0.0,
    query_embedding: Optional[List[float]] = None,
) -> List[Dict]:
    """
    Embed the query and return the top_k most similar chunks from ChromaDB.

    If query_embedding is given it is used directly, so a caller that already
    embedded the query (for the semantic cache) doesn't embed it twice.

    ChromaDB returns cosine *distance* (0 = identical, 2 = opposite).
    We convert to a similarity score in [0, 1] where 1 = perfect match,
    so it lines up with the score bars / threshold slider in the UI.
    """
    if not query or not query.strip():
        return []

    collection = _get_collection()

    if query_embedding is None:
        query_embedding = embed_query(query)

    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
    )

    if not results["ids"] or not results["ids"][0]:
        return []

    hits = []
    for i in range(len(results["ids"][0])):
        distance = results["distances"][0][i]
        similarity = 1 - (distance / 2)  # cosine distance -> similarity [0,1]

        if similarity < score_threshold:
            continue

        metadata = results["metadatas"][0][i]
        hits.append({
            "chunk_id": results["ids"][0][i],
            "text": results["documents"][0][i],
            "score": round(similarity, 4),
            "filename": metadata.get("filename"),
            "doc_id": metadata.get("doc_id"),
            "source": metadata.get("source"),
            "chunk_index": metadata.get("chunk_index"),
        })

    hits.sort(key=lambda h: h["score"], reverse=True)
    return hits


# ---------------------------------------------------------------------------
# Hybrid retrieval (dense + BM25 -> RRF) and cross-encoder reranking
# ---------------------------------------------------------------------------

_reranker = None
_bm25 = None            # rank_bm25.BM25Okapi over every chunk
_bm25_rows: List[Dict] = []   # row i here == document i in _bm25
_bm25_count = -1        # collection.count() when the index was built

_TOKEN_RE = re.compile(r"\w+")


def _tokenize(text: str) -> List[str]:
    return _TOKEN_RE.findall(text.lower())


def invalidate_index() -> None:
    """Call after the corpus changes (ingest / delete) so BM25 is rebuilt."""
    global _bm25, _bm25_rows, _bm25_count
    _bm25, _bm25_rows, _bm25_count = None, [], -1


def _get_bm25():
    """Build the BM25 index lazily; rebuild if the collection size changed."""
    global _bm25, _bm25_rows, _bm25_count
    collection = _get_collection()
    count = collection.count()
    if _bm25 is not None and count == _bm25_count:
        return _bm25, _bm25_rows
    if count == 0:
        return None, []

    from rank_bm25 import BM25Okapi

    data = collection.get(include=["documents", "metadatas"])
    rows = []
    for id_, text, meta in zip(data["ids"], data["documents"], data["metadatas"]):
        rows.append({
            "chunk_id": id_,
            "text": text,
            "filename": meta.get("filename"),
            "doc_id": meta.get("doc_id"),
            "source": meta.get("source"),
            "chunk_index": meta.get("chunk_index"),
        })
    _bm25 = BM25Okapi([_tokenize(r["text"]) for r in rows])
    _bm25_rows, _bm25_count = rows, count
    logger.info("Built BM25 index over %d chunks", count)
    return _bm25, _bm25_rows


def _get_reranker():
    global _reranker
    if _reranker is None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        logger.info("Loading reranker: %s", config.RERANKER_MODEL)
        _reranker = TextCrossEncoder(model_name=config.RERANKER_MODEL)
    return _reranker


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def bm25_search(query: str, n: int) -> List[Dict]:
    """Top-n chunks by BM25. Score is the raw BM25 score (not comparable to cosine)."""
    index, rows = _get_bm25()
    if index is None:
        return []
    scores = index.get_scores(_tokenize(query))
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:n]
    # A BM25 score of 0 means no query term matched at all; drop those.
    return [dict(rows[i], score=float(scores[i])) for i in order if scores[i] > 0]


def rrf_merge(ranked_lists: List[List[Dict]], k: int = 60) -> List[Dict]:
    """
    Reciprocal Rank Fusion. Each chunk scores sum(1 / (k + rank)) over the lists
    it appears in (rank starts at 1). Chunks ranked well by both retrievers win.
    """
    fused: Dict[str, Dict] = {}
    for results in ranked_lists:
        for rank, hit in enumerate(results, start=1):
            entry = fused.setdefault(hit["chunk_id"], dict(hit, rrf=0.0))
            entry["rrf"] += 1.0 / (k + rank)
    return sorted(fused.values(), key=lambda h: h["rrf"], reverse=True)


def rerank(query: str, pool: List[Dict]) -> List[Dict]:
    """
    Rescore the pool with a cross-encoder. The raw logit is squashed with a
    sigmoid so it lands in [0, 1], which keeps the UI relevance slider meaningful.
    """
    if not pool:
        return []
    raw = list(_get_reranker().rerank(query, [h["text"] for h in pool]))
    out = [dict(h, score=round(_sigmoid(float(r)), 4)) for h, r in zip(pool, raw)]
    out.sort(key=lambda h: h["score"], reverse=True)
    return out


def hybrid_search(
    query: str,
    top_k: int = 5,
    score_threshold: float = 0.0,
    query_embedding: Optional[List[float]] = None,
    use_rerank: Optional[bool] = None,
) -> List[Dict]:
    """dense top-N + BM25 top-N -> RRF -> (cross-encoder rerank) -> top_k."""
    if not query or not query.strip():
        return []
    use_rerank = config.RERANK_ENABLED if use_rerank is None else use_rerank
    n = config.RETRIEVE_CANDIDATES

    dense = dense_search(query, top_k=n, query_embedding=query_embedding)
    sparse = bm25_search(query, n)
    pool = rrf_merge([dense, sparse], k=config.RRF_K)[: config.RERANK_POOL]

    ranked = None
    if use_rerank:
        try:
            ranked = rerank(query, pool)
        except Exception as e:  # a reranker problem must never take search down
            logger.warning("Reranker failed (%s); falling back to RRF scores", e)
    if ranked is None:
        # Normalise RRF to [0, 1]: the best possible score is rank 1 in both lists.
        best = 2.0 / (config.RRF_K + 1)
        ranked = [dict(h, score=round(h["rrf"] / best, 4)) for h in pool]

    ranked = [h for h in ranked if h["score"] >= score_threshold][:top_k]
    for h in ranked:
        h.pop("rrf", None)
    return ranked


def search(
    query: str,
    top_k: int = 5,
    score_threshold: float = 0.0,
    query_embedding: Optional[List[float]] = None,
) -> List[Dict]:
    """Single entry point used by /search and /ask. Strategy is set in config."""
    if config.HYBRID_ENABLED:
        return hybrid_search(query, top_k, score_threshold, query_embedding)
    return dense_search(query, top_k, score_threshold, query_embedding)


def list_topics() -> List[str]:
    """
    Return the distinct list of filenames currently stored in ChromaDB,
    i.e. every topic the corpus can currently answer questions about.
    """
    collection = _get_collection()
    all_metadata = collection.get(include=["metadatas"])["metadatas"]

    filenames = set()
    for meta in all_metadata:
        filename = meta.get("filename")
        if filename:
            stem = os.path.splitext(filename)[0]
            filenames.add(stem.replace("_", " ").title())

    return sorted(filenames)


def delete_topic(topic_display_name: str) -> Dict:
    """
    Delete every chunk belonging to a topic from ChromaDB.
    topic_display_name matches the human-readable name shown in the UI
    (e.g. "Artificial Intelligence" -> filename "artificial_intelligence.txt").
    """
    collection = _get_collection()

    target_stem = topic_display_name.lower().replace(" ", "_")

    all_data = collection.get(include=["metadatas"])
    ids_to_delete = [
        id_
        for id_, meta in zip(all_data["ids"], all_data["metadatas"])
        if meta.get("filename") and os.path.splitext(meta["filename"])[0] == target_stem
    ]

    if not ids_to_delete:
        return {"success": False, "error": f"No chunks found for topic '{topic_display_name}'."}

    collection.delete(ids=ids_to_delete)
    invalidate_index()

    return {"success": True, "topic": topic_display_name, "chunks_removed": len(ids_to_delete)}


def get_collection_stats() -> Dict:
    """Quick health-check helper for the /health endpoint."""
    collection = _get_collection()
    return {
        "collection_name": COLLECTION_NAME,
        "total_chunks": collection.count(),
        "embedding_model": MODEL_NAME,
    }
