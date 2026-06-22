"""
Distributed suggestion cache.

Layout (DECISIONS.md D4, D8, D9, D10):
  - Several LOGICAL cache nodes. Each is either a real Redis connection
    (production) or an in-process dict (local fallback) — same interface.
  - A ConsistentHashRing decides which node owns a given prefix key.
  - Cache-aside: callers do get() then, on miss, populate with set().
  - TTL on every entry; invalidate() is called by the batch writer at flush time.

The cache stores, per prefix, the JSON-serialized top-N suggestion list.
"""
from __future__ import annotations

import json
import time
from typing import Protocol

from . import config
from .consistent_hash import ConsistentHashRing

KEY_PREFIX = "suggest:"


def _key(prefix: str) -> str:
    return f"{KEY_PREFIX}{prefix}"


# --- Node backends -----------------------------------------------------------
class CacheNode(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl: int) -> None: ...
    def delete(self, key: str) -> None: ...
    def size(self) -> int: ...
    def clear(self) -> None: ...


class InMemoryNode:
    """In-process node used when no real Redis is configured. TTL enforced lazily."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    def get(self, key: str) -> str | None:
        item = self._store.get(key)
        if item is None:
            return None
        value, expires_at = item
        if expires_at is not None and time.time() > expires_at:
            self._store.pop(key, None)  # expired -> evict
            return None
        return value

    def set(self, key: str, value: str, ttl: int) -> None:
        expires_at = time.time() + ttl if ttl else None
        self._store[key] = (value, expires_at)

    def delete(self, key: str) -> None:
        self._store.pop(key, None)

    def size(self) -> int:
        return len(self._store)

    def clear(self) -> None:
        self._store.clear()


class RedisNode:
    """Real Redis-backed node. Redis enforces TTL natively via SET ... EX."""

    def __init__(self, url: str) -> None:
        import redis  # imported lazily so the app runs without redis configured

        # Short timeouts so a dead/slow node fails fast and we degrade to the DB,
        # instead of hanging the request. retry_on_timeout off — we handle failure.
        self._client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )

    def get(self, key: str) -> str | None:
        return self._client.get(key)

    def set(self, key: str, value: str, ttl: int) -> None:
        self._client.set(key, value, ex=ttl if ttl else None)

    def delete(self, key: str) -> None:
        self._client.delete(key)

    def size(self) -> int:
        try:
            return self._client.dbsize()
        except Exception:
            return -1

    def clear(self) -> None:
        self._client.flushdb()


# --- Manager -----------------------------------------------------------------
class CacheManager:
    def __init__(self) -> None:
        self.stats = {"hits": 0, "misses": 0, "sets": 0, "invalidations": 0, "errors": 0}

        if config.USING_REAL_REDIS:
            # One logical node per Redis URL. Label them node-0, node-1, ...
            self._node_ids = [f"node-{i}" for i in range(len(config.REDIS_NODES))]
            self._backends: dict[str, CacheNode] = {
                nid: RedisNode(url)
                for nid, url in zip(self._node_ids, config.REDIS_NODES)
            }
        else:
            self._node_ids = [f"node-{i}" for i in range(config.CACHE_NODE_COUNT)]
            self._backends = {nid: InMemoryNode() for nid in self._node_ids}

        self.ring = ConsistentHashRing(self._node_ids, vnodes=config.CACHE_VNODES)

        # Circuit breaker: node_id -> epoch time until which we skip the node.
        self._unhealthy_until: dict[str, float] = {nid: 0.0 for nid in self._node_ids}

    def _is_up(self, node_id: str) -> bool:
        """False while a node is in its cooldown window after a failure."""
        return time.time() >= self._unhealthy_until.get(node_id, 0.0)

    def _trip(self, node_id: str) -> None:
        """Mark a node down for the cooldown period and count the error."""
        self._unhealthy_until[node_id] = time.time() + config.CACHE_NODE_COOLDOWN_SECONDS
        self.stats["errors"] += 1

    # -- core cache-aside operations --
    # Every op is fail-safe: if the owning node is down (Redis error), we DEGRADE
    # gracefully — a failed read becomes a miss (caller falls back to the DB), a
    # failed write/invalidate is skipped. The request never 500s on a cache fault.
    def get(self, prefix: str) -> list[dict] | None:
        node_id = self.ring.get_node(prefix)
        if node_id is None:
            return None
        if not self._is_up(node_id):
            self.stats["misses"] += 1   # node in cooldown -> skip fast -> read DB
            return None
        try:
            raw = self._backends[node_id].get(_key(prefix))
        except Exception:
            self._trip(node_id)         # node unavailable -> trip breaker -> read DB
            return None
        if raw is None:
            self.stats["misses"] += 1
            return None
        try:
            result = json.loads(raw)
        except Exception:
            self.stats["errors"] += 1   # corrupt entry -> treat as miss
            return None
        self.stats["hits"] += 1
        return result

    def set(self, prefix: str, suggestions: list[dict], ttl: int | None = None) -> None:
        node_id = self.ring.get_node(prefix)
        if node_id is None or not self._is_up(node_id):
            return                      # node down/cooling -> skip caching this read
        try:
            self._backends[node_id].set(
                _key(prefix), json.dumps(suggestions), ttl or config.CACHE_TTL_SECONDS
            )
            self.stats["sets"] += 1
        except Exception:
            self._trip(node_id)         # cache write failed; the request still succeeds

    def invalidate(self, prefix: str) -> None:
        """Delete one prefix's cached entry (called at batch-flush time)."""
        node_id = self.ring.get_node(prefix)
        if node_id is None or not self._is_up(node_id):
            return                      # node down -> TTL is the backstop
        try:
            self._backends[node_id].delete(_key(prefix))
            self.stats["invalidations"] += 1
        except Exception:
            self._trip(node_id)         # invalidation failed; TTL is the backstop

    def invalidate_many(self, prefixes: set[str]) -> int:
        """Bulk invalidate (deduplicated) — used by the batch writer on flush."""
        for p in prefixes:
            self.invalidate(p)
        return len(prefixes)

    def clear(self) -> None:
        """Flush every node's keyspace (used to reset between benchmark phases)."""
        for nid in self._node_ids:
            try:
                self._backends[nid].clear()
            except Exception:
                self.stats["errors"] += 1

    # -- introspection for /cache/debug and /health --
    def owner_of(self, prefix: str) -> str | None:
        return self.ring.get_node(prefix)

    def peek(self, prefix: str) -> bool:
        """Is this prefix currently cached on its owning node? (no stats mutation)"""
        node_id = self.ring.get_node(prefix)
        if node_id is None or not self._is_up(node_id):
            return False
        try:
            return self._backends[node_id].get(_key(prefix)) is not None
        except Exception:
            self._trip(node_id)
            return False  # node down -> report not-cached rather than erroring

    def hit_rate(self) -> float:
        total = self.stats["hits"] + self.stats["misses"]
        return round(self.stats["hits"] / total, 4) if total else 0.0

    def node_sizes(self) -> dict[str, int]:
        sizes: dict[str, int] = {}
        for nid in self._node_ids:
            if not self._is_up(nid):
                sizes[nid] = -1  # in cooldown -> don't probe
                continue
            try:
                sizes[nid] = self._backends[nid].size()
            except Exception:
                self._trip(nid)
                sizes[nid] = -1  # node unreachable
        return sizes

    def describe(self) -> dict:
        return {
            "backend": "real-redis" if config.USING_REAL_REDIS else "in-process",
            "nodes": self._node_ids,
            "vnodes_per_node": config.CACHE_VNODES,
            "ttl_seconds": config.CACHE_TTL_SECONDS,
            "stats": dict(self.stats),
            "hit_rate": self.hit_rate(),
            "node_sizes": self.node_sizes(),
        }


# Single shared instance for the app.
cache = CacheManager()
