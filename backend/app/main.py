"""
FastAPI application — wires the HTTP API to the services.

Milestone 1 endpoints:
  GET  /health            -> active config + row count (sanity check)
  GET  /suggest?q=<prefix>-> up to 10 prefix matches, sorted by count desc
  POST /search            -> dummy {"message": "Searched"} + records the query

Cache, trending, and batch writes are layered on in later milestones.
"""
from __future__ import annotations

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import config, db, suggestions
from .batch_writer import batch_writer
from .cache import cache
from .recency import tracker

app = FastAPI(title="Search Typeahead System", version="0.1.0")

# Allow the React dev server (and a deployed frontend) to call us from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # tighten to the real frontend origin in production
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    db.init_schema()
    batch_writer.start()


@app.on_event("shutdown")
def _shutdown() -> None:
    # Final flush so a graceful stop never loses buffered increments.
    batch_writer.stop()


# --- Schemas -----------------------------------------------------------------
class SearchRequest(BaseModel):
    query: str


class SearchResponse(BaseModel):
    message: str
    query: str
    buffered: bool  # true => queued for a batched write (count updates on flush)


# --- Endpoints ---------------------------------------------------------------
@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "rows": db.count_rows(),
        "config": config.describe(),
        "db_stats": dict(db.STATS),
        "cache": cache.describe(),
        "batch": batch_writer.write_reduction(),
        "recency": tracker.stats(),
    }


@app.get("/cache/debug")
def cache_debug(prefix: str = Query(..., description="prefix key to inspect")) -> dict:
    """
    Show consistent-hashing routing for a prefix: which logical node owns it and
    whether it is currently a cache hit or miss. (Debug endpoint from the spec.)
    """
    norm = suggestions.normalize(prefix)
    owner = cache.owner_of(norm)
    is_cached = cache.peek(norm)
    return {
        "prefix": norm,
        "owner_node": owner,
        "status": "hit" if is_cached else "miss",
        "all_nodes": cache.ring.nodes,
    }


@app.get("/suggest")
def suggest(
    q: str | None = Query(default=None, description="prefix the user typed"),
    ranking: str = Query(default="recency", pattern="^(basic|recency)$",
                         description="basic = count only; recency = count + recency blend"),
) -> dict:
    """Up to MAX_SUGGESTIONS prefix matches. ranking=recency (default) | basic."""
    results = suggestions.get_suggestions(q, config.MAX_SUGGESTIONS, ranking=ranking)
    return {"query": q or "", "ranking": ranking, "suggestions": results}


@app.get("/trending")
def trending(limit: int = Query(default=10, ge=1, le=50)) -> dict:
    """Top trending queries by decayed recency score (falls back to count if idle)."""
    return {"trending": suggestions.get_trending(limit)}


@app.post("/search", response_model=SearchResponse)
def search(req: SearchRequest) -> SearchResponse:
    """
    Dummy search endpoint. Returns "Searched" and BUFFERS the query for a batched
    write (no synchronous DB write). The count is updated on the next flush.
    """
    norm = suggestions.normalize(req.query)
    if norm == "":
        return SearchResponse(message="Searched", query="", buffered=False)
    batch_writer.submit(norm)
    return SearchResponse(message="Searched", query=norm, buffered=True)


@app.post("/admin/cache/clear")
def admin_cache_clear() -> dict:
    """Flush all cache nodes (used to reset between benchmark phases)."""
    cache.clear()
    return {"cleared": True, "node_sizes": cache.node_sizes()}


@app.post("/admin/flush")
def admin_flush() -> dict:
    """Force an immediate batch flush (handy for demos and tests)."""
    rows = batch_writer.flush()
    return {"flushed_rows": rows, "batch": batch_writer.write_reduction()}
