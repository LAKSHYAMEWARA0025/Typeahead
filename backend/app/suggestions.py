"""
Suggestion service: input normalization + read orchestration + ranking.

Two ranking modes (the SAME /suggest API supports both, per the spec):
  - "basic"   : sort prefix matches purely by all-time count (the 60% version).
  - "recency" : re-rank by a blend  score = count + W * decayed_recency  (the
                enhanced 20% version). This is the default.

Recency-aware read path (cache-aside, only the recency mode is cached):
  1. normalize the prefix
  2. cache lookup (consistent-hashing picks the node)
  3. on miss: pull a candidate pool from the DB (top-N by count for the prefix),
     union in any recently-hot queries matching the prefix, blend the scores,
     sort, keep top `limit`, then populate the cache with a TTL.
"""
from __future__ import annotations

from . import config, db
from .cache import cache
from .recency import tracker


def normalize(text_in: str | None) -> str:
    """None -> ""; strip; lowercase. Handles missing/mixed-case input."""
    if not text_in:
        return ""
    return text_in.strip().lower()


def _blend(prefix: str, limit: int) -> list[dict]:
    """Compute the recency-aware top-`limit` for `prefix` (the cache-miss path)."""
    # Candidate pool: the top-by-count rows for this prefix (a generous window so
    # a recently-hot query that also has decent count is in scope to be re-ranked).
    candidates = db.get_suggestions(prefix, config.SUGGEST_CANDIDATE_POOL)
    counts = {c["query"]: c["count"] for c in candidates}

    # Also pull recently-hot queries matching this prefix that the pool missed
    # (a query can be trending before its all-time count is high) and fetch their
    # counts in one lookup so they can compete fairly.
    recent_scores = tracker.match_prefix(prefix)
    missing = set(recent_scores) - set(counts)
    if missing:
        counts.update(db.get_counts(missing))

    # Blend: final = count + W * decayed_recency.
    W = config.RECENCY_WEIGHT
    ranked = []
    for q, cnt in counts.items():
        rec = recent_scores.get(q, 0.0)
        ranked.append(
            {"query": q, "count": cnt, "score": round(cnt + W * rec, 3), "recency": round(rec, 3)}
        )
    ranked.sort(key=lambda r: (-r["score"], -r["count"], r["query"]))
    return ranked[:limit]


def get_suggestions(
    prefix: str | None, limit: int | None = None, ranking: str = "recency"
) -> list[dict]:
    """Return up to `limit` suggestions. ranking="basic" | "recency" (default)."""
    limit = limit or config.MAX_SUGGESTIONS
    norm = normalize(prefix)
    if norm == "":
        return []

    # Basic mode: pure count ordering, computed fresh (used to demo the difference).
    if ranking == "basic":
        return db.get_suggestions(norm, limit)

    # Recency mode: cache-aside over the blended ranking.
    cached = cache.get(norm)
    if cached is not None:
        return cached
    results = _blend(norm, limit)
    cache.set(norm, results)
    return results


def get_trending(limit: int) -> list[dict]:
    """
    Trending = top queries by current decayed recency score. If nothing has been
    searched yet (tracker empty), fall back to all-time top-by-count so the
    section is never empty on a fresh start.
    """
    top = tracker.top(limit)
    if not top:
        return db.get_trending(limit)
    counts = db.get_counts({q for q, _ in top})
    return [
        {"query": q, "count": counts.get(q, 0), "score": round(score, 3)}
        for q, score in top
    ]
