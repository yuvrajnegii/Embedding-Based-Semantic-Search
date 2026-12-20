import time
import json
import logging
from fastapi import FastAPI, HTTPException, UploadFile, File, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from backend import config
from backend import cache
from backend import telemetry
from backend.models import (
    SearchRequest, SearchResponse, HealthResponse, AskRequest, AskResponse,
    IngestTextRequest, IngestResponse, TopicsResponse, DeleteTopicResponse,
    CacheStatsResponse, FeedbackRequest, FeedbackResponse,
)
from backend.search import search, get_collection_stats, list_topics, delete_topic, embed_query
from backend.generate import generate_answer, generate_answer_stream
from backend.file_ingest import ingest_file_bytes
from backend.paste_ingest import ingest_paste
from backend.rewrite import rewrite_query
from backend.gate import should_refuse, REFUSAL_MESSAGE
from backend.security import rate_limit, require_admin
from backend.search import _get_model, _get_collection

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Semantic Search API",
    description="Hybrid search + reranking RAG over your document corpus",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_methods=["*"],
    allow_headers=["*"],
)

limit_ask = rate_limit("ask", lambda: config.RATE_ASK_PER_MIN)
limit_search = rate_limit("search", lambda: config.RATE_SEARCH_PER_MIN)
limit_ingest = rate_limit("ingest", lambda: config.RATE_INGEST_PER_MIN)


@app.on_event("startup")
def preload_resources():
    logger.info("Preloading embedding model, ChromaDB collection, BM25 index, reranker and cache...")
    _get_model()
    _get_collection()
    cache.warm()
    if config.HYBRID_ENABLED:
        from backend.search import _get_bm25
        _get_bm25()
        if config.RERANK_ENABLED:
            try:
                from backend.search import _get_reranker
                _get_reranker()
            except Exception as e:  # search falls back to RRF scores if this keeps failing
                logger.warning("Reranker failed to load at startup: %s", e)
    logger.info("Ready.")


@app.get("/health", response_model=HealthResponse)
def health():
    try:
        stats = get_collection_stats()
        return HealthResponse(status="ok", **stats)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Health check failed: {e}")


@app.get("/cache/stats", response_model=CacheStatsResponse)
def cache_stats_endpoint():
    try:
        return CacheStatsResponse(**cache.stats())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Cache stats failed: {e}")


@app.post("/search", response_model=SearchResponse, dependencies=[Depends(limit_search)])
def search_endpoint(request: SearchRequest):
    start = time.time()

    try:
        results = search(
            query=request.query,
            top_k=request.top_k,
            score_threshold=request.score_threshold,
        )
    except Exception as e:
        logger.exception("Search failed")
        raise HTTPException(status_code=500, detail=f"Search failed: {e}")

    took_ms = round((time.time() - start) * 1000, 1)
    telemetry.log_event(
        "search", query=request.query, top_k=request.top_k,
        score_threshold=request.score_threshold,
        chunks=telemetry.chunk_summary(results), took_ms=took_ms,
    )

    return SearchResponse(
        query=request.query,
        count=len(results),
        results=results,
        took_ms=took_ms,
    )


def _embed_and_lookup(request: AskRequest):
    """Embed the question once, then check the cache. Returns (embedding, hit)."""
    try:
        query_embedding = embed_query(request.query)
    except Exception as e:
        logger.exception("Embedding failed")
        raise HTTPException(status_code=500, detail=f"Embedding failed: {e}")

    # A cache problem must never break Ask, so fall back to a normal miss.
    try:
        hit = cache.lookup(query_embedding, request.top_k, request.score_threshold)
    except Exception as e:
        logger.warning("Cache lookup failed, continuing without it: %s", e)
        hit = None

    return query_embedding, hit


def _retrieve(request: AskRequest, query_embedding):
    """Rewrite the question, then retrieve. Returns (chunks, rewritten_query, timings_ms).

    The cache and the answer model use the ORIGINAL question; only the index
    sees the rewritten one.
    """
    t0 = time.time()
    rewritten = rewrite_query(request.query)
    t_rewrite = (time.time() - t0) * 1000

    changed = rewritten != request.query
    t1 = time.time()
    try:
        chunks = search(
            query=rewritten,
            top_k=request.top_k,
            score_threshold=request.score_threshold,
            # The cached embedding belongs to the original text; only reuse it if unchanged.
            query_embedding=None if changed else query_embedding,
        )
    except Exception as e:
        logger.exception("Retrieval failed")
        raise HTTPException(status_code=500, detail=f"Retrieval failed: {e}")
    t_retrieve = (time.time() - t1) * 1000

    return chunks, (rewritten if changed else None), {
        "rewrite_ms": round(t_rewrite, 1), "retrieve_ms": round(t_retrieve, 1),
    }


def _safe_store(request, query_embedding, answer, sources_used, chunks):
    try:
        cache.store(
            query=request.query,
            query_embedding=query_embedding,
            top_k=request.top_k,
            score_threshold=request.score_threshold,
            answer=answer,
            sources_used=sources_used,
            chunks=chunks,
        )
    except Exception as e:
        logger.warning("Cache store failed, continuing without it: %s", e)


def _safe_clear_cache():
    try:
        cache.clear()
    except Exception as e:
        logger.warning("Cache clear failed: %s", e)


@app.post("/ask", response_model=AskResponse, dependencies=[Depends(limit_ask)])
def ask_endpoint(request: AskRequest):
    start = time.time()
    logger.info("POST /ask query_len=%d top_k=%d", len(request.query), request.top_k)

    query_embedding, hit = _embed_and_lookup(request)

    if hit:
        took_ms = round((time.time() - start) * 1000, 1)
        logger.info("/ask served from cache in %.1f ms", took_ms)
        telemetry.log_event("ask", query=request.query, cached=True,
                            cache_similarity=hit["similarity"], took_ms=took_ms)
        return AskResponse(
            query=request.query,
            answer=hit["answer"],
            model=hit["model"],
            sources_used=hit["sources_used"],
            retrieved_chunks=hit["retrieved_chunks"],
            took_ms=took_ms,
            cached=True,
            cache_similarity=hit["similarity"],
        )

    chunks, rewritten, timings = _retrieve(request, query_embedding)

    if should_refuse(chunks):
        took_ms = round((time.time() - start) * 1000, 1)
        telemetry.log_event(
            "ask", query=request.query, rewritten=rewritten, refused=True,
            top_score=chunks[0]["score"] if chunks else None,
            chunks=telemetry.chunk_summary(chunks), took_ms=took_ms, **timings,
        )
        return AskResponse(
            query=request.query, answer=REFUSAL_MESSAGE, model=config.GROQ_MODEL,
            sources_used=[], retrieved_chunks=[], took_ms=took_ms,
            refused=True, rewritten_query=rewritten,
        )

    t_gen = time.time()
    try:
        result = generate_answer(query=request.query, chunks=chunks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Answer generation failed")
        raise HTTPException(status_code=500, detail=f"Answer generation failed: {e}")
    generate_ms = round((time.time() - t_gen) * 1000, 1)

    _safe_store(request, query_embedding, result["answer"], result["sources_used"], chunks)

    took_ms = round((time.time() - start) * 1000, 1)
    logger.info("/ask answered in %.1f ms, chunks=%d", took_ms, len(chunks))
    telemetry.log_event(
        "ask", query=request.query, rewritten=rewritten, refused=False, cached=False,
        top_score=chunks[0]["score"] if chunks else None,
        chunks=telemetry.chunk_summary(chunks), generate_ms=generate_ms,
        took_ms=took_ms, **timings,
    )

    return AskResponse(
        query=request.query,
        answer=result["answer"],
        model=result["model"],
        sources_used=result["sources_used"],
        retrieved_chunks=chunks,
        took_ms=took_ms,
        rewritten_query=rewritten,
    )


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@app.post("/ask/stream", dependencies=[Depends(limit_ask)])
def ask_stream_endpoint(request: AskRequest):
    start = time.time()
    logger.info("POST /ask/stream query_len=%d top_k=%d", len(request.query), request.top_k)
    query_embedding, hit = _embed_and_lookup(request)

    # Cache hit: replay the stored answer using the same SSE event shapes,
    # so the frontend needs no special handling beyond the "cached" flag.
    if hit:
        def cached_events():
            yield _sse({
                "type": "metadata",
                "sources_used": hit["sources_used"],
                "retrieved_chunks": hit["retrieved_chunks"],
                "cached": True,
                "cache_similarity": hit["similarity"],
            })
            yield _sse({"type": "token", "text": hit["answer"]})
            yield _sse({"type": "done"})

        telemetry.log_event("ask_stream", query=request.query, cached=True,
                            cache_similarity=hit["similarity"],
                            took_ms=round((time.time() - start) * 1000, 1))
        return StreamingResponse(cached_events(), media_type="text/event-stream")

    chunks, rewritten, timings = _retrieve(request, query_embedding)

    if should_refuse(chunks):
        telemetry.log_event(
            "ask_stream", query=request.query, rewritten=rewritten, refused=True,
            top_score=chunks[0]["score"] if chunks else None,
            chunks=telemetry.chunk_summary(chunks),
            took_ms=round((time.time() - start) * 1000, 1), **timings,
        )

        def refused_events():
            yield _sse({
                "type": "metadata", "sources_used": [], "retrieved_chunks": [],
                "cached": False, "refused": True, "rewritten_query": rewritten,
            })
            yield _sse({"type": "token", "text": REFUSAL_MESSAGE})
            yield _sse({"type": "done"})

        return StreamingResponse(refused_events(), media_type="text/event-stream")

    def event_generator():
        # First event: metadata (sources + retrieved chunks), so the UI can
        # render result cards immediately, before any answer text arrives.
        sources_used = list({c.get("filename") for c in chunks if c.get("filename")})
        yield _sse({
            "type": "metadata",
            "sources_used": sources_used,
            "retrieved_chunks": chunks,
            "cached": False,
            "refused": False,
            "rewritten_query": rewritten,
        })

        parts = []
        t_gen = time.time()
        try:
            for token in generate_answer_stream(request.query, chunks):
                parts.append(token)
                yield _sse({"type": "token", "text": token})
        except Exception as e:
            logger.exception("Streaming answer failed")
            yield _sse({"type": "error", "message": str(e)})
            return

        # Only a fully generated answer is cached; errors and partial answers are not.
        _safe_store(request, query_embedding, "".join(parts), sources_used, chunks)
        telemetry.log_event(
            "ask_stream", query=request.query, rewritten=rewritten, refused=False, cached=False,
            top_score=chunks[0]["score"] if chunks else None,
            chunks=telemetry.chunk_summary(chunks),
            generate_ms=round((time.time() - t_gen) * 1000, 1),
            took_ms=round((time.time() - start) * 1000, 1), **timings,
        )

        yield _sse({"type": "done"})

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/ingest/text", response_model=IngestResponse,
          dependencies=[Depends(limit_ingest), Depends(require_admin)])
def ingest_text_endpoint(request: IngestTextRequest):
    try:
        result = ingest_paste(title=request.title, text=request.text)
    except Exception as e:
        logger.exception("Text ingestion failed")
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {e}")

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["error"])

    logger.info("Ingestion succeeded")
    _safe_clear_cache()  # corpus changed, so cached answers may be stale
    telemetry.log_event("ingest", kind="text", topic=result.get("topic"),
                        chunks_added=result.get("chunks_added"))
    return IngestResponse(**result)


@app.post("/ingest/file", response_model=IngestResponse,
          dependencies=[Depends(limit_ingest), Depends(require_admin)])
async def ingest_file_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file selected.")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    try:
        result = ingest_file_bytes(file.filename, file_bytes)
    except Exception as e:
        logger.exception("File ingestion failed")
        raise HTTPException(status_code=500, detail=f"File ingestion failed: {e}")

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["error"])

    logger.info("Ingestion succeeded")
    _safe_clear_cache()  # corpus changed, so cached answers may be stale
    telemetry.log_event("ingest", kind="file", filename=file.filename,
                        topic=result.get("topic"), chunks_added=result.get("chunks_added"))
    return IngestResponse(**result)


@app.get("/topics", response_model=TopicsResponse)
def topics_endpoint():
    try:
        topics = list_topics()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list topics: {e}")

    return TopicsResponse(topics=topics, count=len(topics))


@app.delete("/topics/{topic_name}", response_model=DeleteTopicResponse,
            dependencies=[Depends(limit_ingest), Depends(require_admin)])
def delete_topic_endpoint(topic_name: str):
    try:
        result = delete_topic(topic_name)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Delete failed: {e}")

    if result.get("success"):
        _safe_clear_cache()  # corpus changed, so cached answers may be stale
        telemetry.log_event("delete_topic", topic=topic_name,
                            chunks_removed=result.get("chunks_removed"))

    return DeleteTopicResponse(**result)


@app.post("/feedback", response_model=FeedbackResponse, dependencies=[Depends(limit_search)])
def feedback_endpoint(request: FeedbackRequest):
    """Thumbs up/down on an answer. Stored in the event log for later analysis."""
    telemetry.log_event("feedback", query=request.query, helpful=request.helpful,
                        comment=request.comment)
    return FeedbackResponse(success=True)


@app.get("/")
def root():
    return {
        "message": "Semantic Search API is running",
        "docs": "/docs",
        "health": "/health",
        "groq_model": config.GROQ_MODEL,
        "cache": config.CACHE_ENABLED,
        "hybrid": config.HYBRID_ENABLED,
        "rerank": config.RERANK_ENABLED,
        "rewrite": config.REWRITE_ENABLED,
        "gate": config.GATE_ENABLED,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)
