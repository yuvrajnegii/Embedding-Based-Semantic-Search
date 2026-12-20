"""
Query rewriting: turn a raw user question into a better search query BEFORE it
hits the index. One short LLM call. It never raises: on any problem the
original question is returned, so rewriting can only help, never break Ask.
"""
import logging

from backend import config

logger = logging.getLogger(__name__)

REWRITE_PROMPT = (
    "Rewrite the user's question as a standalone search query for a document "
    "search index. Fix typos, spell out abbreviations, and add the key technical "
    "terms a relevant passage would likely contain. Keep every named entity and "
    "technical term from the question. Do NOT answer the question. "
    "Output only the rewritten query on a single line, with no quotes or commentary."
)

_MAX_LEN = 300


def rewrite_query(query: str) -> str:
    """Return the rewritten query, or `query` unchanged if rewriting is off/failed."""
    if not config.REWRITE_ENABLED or not config.GROQ_API_KEY:
        return query
    if len(query.split()) < config.REWRITE_MIN_WORDS:
        return query

    try:
        from backend.generate import _get_client

        kwargs = {}
        if "gpt-oss" in config.REWRITE_MODEL:
            kwargs["reasoning_effort"] = "low"
        client = _get_client().with_options(timeout=config.REWRITE_TIMEOUT_S)
        response = client.chat.completions.create(
            model=config.REWRITE_MODEL,
            messages=[
                {"role": "system", "content": REWRITE_PROMPT},
                {"role": "user", "content": query},
            ],
            temperature=0.0,
            max_tokens=300,
            **kwargs,
        )
        text = (response.choices[0].message.content or "").strip()
        rewritten = text.splitlines()[0].strip().strip('"').strip() if text else ""
        if not rewritten or len(rewritten) > _MAX_LEN:
            return query
        return rewritten
    except Exception as e:
        logger.warning("Query rewrite failed, using original question: %s", e)
        return query
