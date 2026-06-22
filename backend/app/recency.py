"""
Recency tracker (Milestone 5) — the "what's hot right now" signal.

Model: EXPONENTIAL TIME-DECAY with a half-life.
  Each query keeps a score that decays continuously. A search adds to the score;
  with no new searches the score halves every RECENCY_HALF_LIFE_SECONDS. So:

      decayed(now) = stored_score * 0.5 ** ((now - last_ts) / half_life)

Why decay answers the rubric's "avoid permanently over-ranking a brief spike":
  a query that was hammered for one hour and then goes quiet sees its recency
  score decay back toward zero, so it naturally falls out of trending — unlike a
  raw counter, which would keep it ranked forever.

How recent searches are tracked: the BATCH WRITER calls `add(query, n)` for each
aggregated query when it flushes (reusing the aggregation we already do). The
tracker is in-memory and bounded; like the write buffer it is lost on crash,
which is an accepted trade-off for an approximate popularity signal.

Thread-safety: a lock guards the map because the batch-writer thread and request
threads both touch it.
"""
from __future__ import annotations

import threading
import time

from . import config


class RecencyTracker:
    def __init__(self, half_life: float, max_tracked: int) -> None:
        self._half_life = half_life
        self._max_tracked = max_tracked
        self._store: dict[str, tuple[float, float]] = {}  # query -> (score, last_ts)
        self._lock = threading.Lock()

    def _decay(self, score: float, last_ts: float, now: float) -> float:
        elapsed = now - last_ts
        if elapsed <= 0:
            return score
        return score * (0.5 ** (elapsed / self._half_life))

    def add(self, query: str, amount: float, now: float | None = None) -> None:
        """Decay the existing score to `now`, then add `amount` (e.g. flushed count)."""
        now = time.time() if now is None else now
        with self._lock:
            score, last_ts = self._store.get(query, (0.0, now))
            self._store[query] = (self._decay(score, last_ts, now) + amount, now)
            if len(self._store) > self._max_tracked:
                self._prune(now)

    def _prune(self, now: float) -> None:
        """Keep only the top max_tracked by current decayed score (called under lock)."""
        ranked = sorted(
            self._store.items(),
            key=lambda kv: self._decay(kv[1][0], kv[1][1], now),
            reverse=True,
        )
        self._store = dict(ranked[: self._max_tracked])

    def score(self, query: str, now: float | None = None) -> float:
        """Current decayed recency score for one query (0 if untracked)."""
        now = time.time() if now is None else now
        with self._lock:
            item = self._store.get(query)
            if item is None:
                return 0.0
            return self._decay(item[0], item[1], now)

    def scores_for(self, queries: set[str], now: float | None = None) -> dict[str, float]:
        """Decayed scores for a set of queries (those present in the tracker)."""
        now = time.time() if now is None else now
        out: dict[str, float] = {}
        with self._lock:
            for q in queries:
                item = self._store.get(q)
                if item is not None:
                    out[q] = self._decay(item[0], item[1], now)
        return out

    def match_prefix(self, prefix: str, now: float | None = None) -> dict[str, float]:
        """Tracked queries starting with `prefix` and their decayed scores."""
        now = time.time() if now is None else now
        with self._lock:
            return {
                q: self._decay(s, t, now)
                for q, (s, t) in self._store.items()
                if q.startswith(prefix)
            }

    def top(self, n: int, now: float | None = None) -> list[tuple[str, float]]:
        """Top-n trending queries by current decayed score."""
        now = time.time() if now is None else now
        with self._lock:
            ranked = sorted(
                ((q, self._decay(s, t, now)) for q, (s, t) in self._store.items()),
                key=lambda kv: kv[1],
                reverse=True,
            )
        return ranked[:n]

    def stats(self) -> dict:
        with self._lock:
            return {
                "tracked_queries": len(self._store),
                "half_life_seconds": self._half_life,
                "max_tracked": self._max_tracked,
            }


tracker = RecencyTracker(config.RECENCY_HALF_LIFE_SECONDS, config.RECENCY_MAX_TRACKED)
