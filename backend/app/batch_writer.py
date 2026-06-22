"""
Batch writer (Milestone 6).

Goal: avoid one DB write per search. Search submissions are collected in an
in-memory aggregation buffer; repeated queries are summed; the buffer is flushed
to the DB as a single transaction either when it reaches BATCH_SIZE distinct
queries OR every FLUSH_INTERVAL_SECONDS (whichever happens first).

On each flush we also invalidate the cache entries for the affected prefixes
(DECISIONS.md D9) — this is the ONE place we touch the cache for writes, which is
why per-search invalidation was rejected.

FAILURE TRADE-OFF (must be able to explain in the viva):
  The buffer lives in process memory. If the app crashes between flushes, the
  un-flushed increments are LOST. We accept this because:
    - the data is approximate popularity counts, not money/orders;
    - the window of loss is bounded by FLUSH_INTERVAL_SECONDS (seconds);
    - we flush on graceful shutdown to avoid loss in the normal case.
  Durable alternatives (documented, not chosen): a write-ahead log on disk, or a
  Redis list/stream the worker drains — both survive a crash at the cost of extra
  I/O and complexity.
"""
from __future__ import annotations

import threading

from . import config, db
from .cache import cache
from .recency import tracker


class BatchWriter:
    def __init__(self, batch_size: int, flush_interval: float) -> None:
        self._buffer: dict[str, int] = {}     # query -> pending increment (aggregated)
        self._lock = threading.Lock()
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = {
            "searches_submitted": 0,   # total /search calls buffered
            "flushes": 0,              # number of batch flushes
            "rows_upserted": 0,        # cumulative distinct queries written
            "prefixes_invalidated": 0, # cumulative cache invalidations from flushes
        }

    # -- producer side: called by the /search endpoint --
    def submit(self, query: str) -> None:
        """Buffer a search. Aggregates duplicates. Triggers a size-based flush."""
        with self._lock:
            self._buffer[query] = self._buffer.get(query, 0) + 1
            self.stats["searches_submitted"] += 1
            distinct = len(self._buffer)
        if distinct >= self._batch_size:
            self.flush()

    # -- the flush itself --
    def flush(self) -> int:
        """Write the buffered aggregate to the DB in ONE transaction; invalidate cache."""
        with self._lock:
            if not self._buffer:
                return 0
            pending = self._buffer
            self._buffer = {}          # swap out so producers keep buffering during flush

        items = list(pending.items())
        db.batch_upsert(items)         # single transaction for the whole batch

        # Feed the recency tracker the aggregated activity (recency-aware ranking).
        for q, inc in items:
            tracker.add(q, inc)

        # Invalidate every prefix of every flushed query (deduped across the batch),
        # because a query's new count can change the top-10 of any of its prefixes.
        affected: set[str] = set()
        for q in pending:
            for i in range(1, len(q) + 1):
                affected.add(q[:i])
        cache.invalidate_many(affected)

        self.stats["flushes"] += 1
        self.stats["rows_upserted"] += len(items)
        self.stats["prefixes_invalidated"] += len(affected)
        return len(items)

    # -- background timer thread --
    def _run(self) -> None:
        # _stop.wait returns True if stopped, False on timeout -> time to flush.
        while not self._stop.wait(self._flush_interval):
            try:
                self.flush()
            except Exception as exc:  # never let the timer thread die silently
                print(f"[batch_writer] flush error: {exc}")

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="batch-writer")
        self._thread.start()

    def stop(self) -> None:
        """Stop the timer and do a final flush so a graceful shutdown loses nothing."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.flush()

    # -- metrics for the performance report --
    def write_reduction(self) -> dict:
        submitted = self.stats["searches_submitted"]
        flushes = self.stats["flushes"] or 1
        return {
            "searches_submitted": submitted,
            "db_flush_operations": self.stats["flushes"],
            "writes_without_batching": submitted,   # 1 per search, naively
            "writes_with_batching": self.stats["flushes"],
            "reduction_factor": round(submitted / flushes, 2) if submitted else 0.0,
            "buffer_pending_now": len(self._buffer),
        }


batch_writer = BatchWriter(config.BATCH_SIZE, config.FLUSH_INTERVAL_SECONDS)
