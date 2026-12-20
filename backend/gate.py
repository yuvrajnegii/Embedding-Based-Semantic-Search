"""Answer gate: decide, from retrieval quality alone, whether to call the LLM."""
from typing import Dict, List

from backend import config

REFUSAL_MESSAGE = (
    "I couldn't find this in your documents, so I won't guess. "
    "Try rephrasing the question, or add a document that covers it."
)


def should_refuse(chunks: List[Dict]) -> bool:
    """
    True when Ask should answer with REFUSAL_MESSAGE and skip the LLM.
    Chunks are sorted best-first, so chunks[0] is the strongest evidence.
    """
    if not config.GATE_ENABLED:
        return False
    if not chunks:
        return True
    return chunks[0]["score"] < config.ANSWER_MIN_SCORE
