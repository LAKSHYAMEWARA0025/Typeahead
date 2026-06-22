"""
Database layer = the PRIMARY data store (source of truth) for query -> count.

We use SQLAlchemy Core with raw, portable SQL so the SAME code runs against
both Postgres (Supabase, production) and SQLite (local fallback). The SQL is
written to avoid engine-specific syntax; where we can't, we branch on the engine.

Schema (single table):
    queries(
        query             TEXT     PRIMARY KEY,   -- normalized, lowercased
        count             BIGINT   NOT NULL,       -- all-time search count
        last_searched_at  TIMESTAMP NULL           -- used later for trending/recency
    )

Why one normalized lowercase column:
  - Mixed-case input requirement: we lowercase on both write and read, so
    "IPhone" and "iphone" collapse to the same row and prefix matching is
    case-insensitive without extra indexes.
"""
from __future__ import annotations

import time
from typing import Iterable

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from . import config

# `future=True` gives us SQLAlchemy 2.0 behaviour. pool_pre_ping avoids stale
# connections (important for managed Postgres that closes idle connections).
# For SQLite we must allow connections to be used across threads, because the
# batch-writer flushes from a background thread (Postgres has no such limit).
_connect_args = {"check_same_thread": False} if config.USING_SQLITE else {}
_engine: Engine = create_engine(
    config.DATABASE_URL,
    future=True,
    pool_pre_ping=True,
    connect_args=_connect_args,
)

# Simple counters so the performance report can show real DB read/write counts.
STATS = {"db_reads": 0, "db_writes": 0}


def engine() -> Engine:
    return _engine


def init_schema() -> None:
    """Create the table + prefix index if they don't exist. Safe to call repeatedly."""
    with _engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS queries (
                    query             TEXT      PRIMARY KEY,
                    count             BIGINT    NOT NULL DEFAULT 0,
                    last_searched_at  TIMESTAMP NULL
                )
                """
            )
        )
        # Prefix index. In Postgres, `LIKE 'abc%'` only uses a B-tree index when
        # the index is built with text_pattern_ops (or the DB is in C locale).
        # In SQLite the PRIMARY KEY already provides a usable index for left-
        # anchored LIKE on a BINARY-collated column.
        if not config.USING_SQLITE:
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_queries_query_prefix "
                    "ON queries (query text_pattern_ops)"
                )
            )
        # Index to support trending/recency ordering later.
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_queries_last_searched "
                "ON queries (last_searched_at)"
            )
        )


def _prefix_upper_bound(prefix: str) -> str:
    """
    Smallest string strictly greater than every string starting with `prefix`.
    Increment the last character's code point: 'iph' -> 'ipi'. Then all prefix
    matches satisfy  prefix <= query < upper_bound.
    """
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def get_suggestions(prefix: str, limit: int) -> list[dict]:
    """
    Core read path: up to `limit` queries starting with `prefix`, ranked by
    all-time count desc. This is what the cache sits in front of.

    We express "starts with prefix" as a RANGE SCAN (prefix <= query < upper),
    which is the index-friendly equivalent of `LIKE 'prefix%'`: it uses the
    B-tree index on the `query` column on BOTH SQLite and Postgres (plain
    case-insensitive LIKE cannot use the index in SQLite). The prefix is already
    normalized (lowercased, stripped) by the caller, and rows are stored lowercased,
    so a binary range comparison performs a correct case-insensitive prefix match.
    """
    STATS["db_reads"] += 1
    lo = prefix
    hi = _prefix_upper_bound(prefix)
    with _engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT query, count
                FROM queries
                WHERE query >= :lo AND query < :hi
                ORDER BY count DESC, query ASC
                LIMIT :limit
                """
            ),
            {"lo": lo, "hi": hi, "limit": limit},
        ).all()
    return [{"query": r.query, "count": r.count} for r in rows]


def record_search(query: str, increment: int = 1) -> int:
    """
    Synchronous upsert of a single search (used as the simple/direct path before
    we add batch writes). Returns the new count.

    "Upsert" = insert if absent, otherwise increment. We implement it portably:
    try an UPDATE first; if nothing was updated, INSERT.
    """
    STATS["db_writes"] += 1
    now = int(time.time())
    with _engine.begin() as conn:
        updated = conn.execute(
            text(
                """
                UPDATE queries
                SET count = count + :inc,
                    last_searched_at = :now
                WHERE query = :q
                """
            ),
            {"inc": increment, "now": now, "q": query},
        ).rowcount
        if not updated:
            conn.execute(
                text(
                    """
                    INSERT INTO queries (query, count, last_searched_at)
                    VALUES (:q, :init, :now)
                    """
                ),
                {"q": query, "init": config.INITIAL_QUERY_COUNT, "now": now},
            )
            return config.INITIAL_QUERY_COUNT
        row = conn.execute(
            text("SELECT count FROM queries WHERE query = :q"), {"q": query}
        ).first()
        return int(row.count) if row else increment


def batch_upsert(items: Iterable[tuple[str, int]]) -> int:
    """
    Apply many aggregated (query, increment) pairs in ONE transaction.
    This is the foundation the batch-writer (Milestone 6) will call.
    Returns the number of distinct queries written.

    One transaction for the whole batch is the key write-reduction lever:
    N searches for the same query become a single +N update.
    """
    items = list(items)
    if not items:
        return 0
    STATS["db_writes"] += 1  # the whole batch counts as one write "flush"
    now = int(time.time())
    with _engine.begin() as conn:
        for q, inc in items:
            updated = conn.execute(
                text(
                    """
                    UPDATE queries
                    SET count = count + :inc, last_searched_at = :now
                    WHERE query = :q
                    """
                ),
                {"inc": inc, "now": now, "q": q},
            ).rowcount
            if not updated:
                conn.execute(
                    text(
                        """
                        INSERT INTO queries (query, count, last_searched_at)
                        VALUES (:q, :init, :now)
                        """
                    ),
                    {"q": q, "init": inc, "now": now},
                )
    return len(items)


def get_counts(queries: set[str]) -> dict[str, int]:
    """Fetch all-time counts for a specific set of queries (one indexed IN lookup)."""
    if not queries:
        return {}
    STATS["db_reads"] += 1
    qlist = list(queries)
    # Build named params :q0, :q1, ... for portability across SQLite/Postgres.
    placeholders = ", ".join(f":q{i}" for i in range(len(qlist)))
    params = {f"q{i}": q for i, q in enumerate(qlist)}
    with _engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT query, count FROM queries WHERE query IN ({placeholders})"),
            params,
        ).all()
    return {r.query: r.count for r in rows}


def get_trending(limit: int) -> list[dict]:
    """
    Basic trending = top queries by all-time count. (Milestone 5 makes this
    recency-aware so recently-popular queries rank higher.)
    """
    STATS["db_reads"] += 1
    with _engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT query, count
                FROM queries
                ORDER BY count DESC, query ASC
                LIMIT :limit
                """
            ),
            {"limit": limit},
        ).all()
    return [{"query": r.query, "count": r.count} for r in rows]


def count_rows() -> int:
    with _engine.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM queries")).scalar() or 0)
