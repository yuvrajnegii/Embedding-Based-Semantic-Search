"""One JSON line per request: what was asked, what was retrieved, how long it took.
This is what lets you debug a bad answer after the fact."""
import json
import logging
import os
import time
from typing import Any, Dict

from backend import config

logger = logging.getLogger("rag.events")


def log_event(kind: str, **fields: Any) -> None:
    if not config.EVENT_LOG_ENABLED:
        return
    event: Dict[str, Any] = {"ts": round(time.time(), 3), "event": kind, **fields}
    try:
        line = json.dumps(event, ensure_ascii=False, default=str)
        logger.info(line)
        path = config.EVENT_LOG_PATH
        if path:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:  # logging must never break a request
        logger.warning("Could not write event: %s", e)


def chunk_summary(chunks) -> list:
    """Compact view of retrieved chunks for logs: id + score only."""
    return [{"id": c["chunk_id"], "score": c["score"]} for c in chunks]
