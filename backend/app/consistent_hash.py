"""
Consistent-hashing ring (with virtual nodes).

Problem it solves
-----------------
We have several cache nodes and need to decide which node owns a given prefix key.
The naive approach `hash(key) % N` remaps almost every key when N changes (a node
is added or fails), causing a cache stampede against the DB.

Consistent hashing places each physical node at many points ("virtual nodes")
around a fixed hash circle [0, 2^128). A key hashes to a point on the circle and
is owned by the FIRST node found walking clockwise. When a node is added/removed,
only the keys in the arcs it covers move — about 1/N of all keys.

Virtual nodes (replicas) matter because with only one point per node the arcs are
very uneven; spreading each node across ~150 points makes the load balanced.
"""
from __future__ import annotations

import bisect
import hashlib


class ConsistentHashRing:
    def __init__(self, nodes: list[str] | None = None, vnodes: int = 150) -> None:
        self._vnodes = vnodes
        self._ring: dict[int, str] = {}     # position on circle -> node id
        self._sorted_positions: list[int] = []  # sorted positions for binary search
        for node in nodes or []:
            self.add_node(node)

    @staticmethod
    def _hash(key: str) -> int:
        """Map a string to a 128-bit point on the circle. md5 = uniform, not security."""
        return int(hashlib.md5(key.encode("utf-8")).hexdigest(), 16)

    def add_node(self, node: str) -> None:
        """Place `vnodes` virtual points for this node around the circle."""
        for i in range(self._vnodes):
            pos = self._hash(f"{node}#{i}")
            self._ring[pos] = node
            bisect.insort(self._sorted_positions, pos)

    def remove_node(self, node: str) -> None:
        """Remove all virtual points for this node (simulates a node failing/leaving)."""
        for i in range(self._vnodes):
            pos = self._hash(f"{node}#{i}")
            if pos in self._ring:
                del self._ring[pos]
                idx = bisect.bisect_left(self._sorted_positions, pos)
                if idx < len(self._sorted_positions) and self._sorted_positions[idx] == pos:
                    self._sorted_positions.pop(idx)

    def get_node(self, key: str) -> str | None:
        """Owner of `key`: first node clockwise from the key's position."""
        if not self._sorted_positions:
            return None
        pos = self._hash(key)
        # First ring position >= pos; wrap around to the start if past the end.
        idx = bisect.bisect_right(self._sorted_positions, pos)
        if idx == len(self._sorted_positions):
            idx = 0
        return self._ring[self._sorted_positions[idx]]

    @property
    def nodes(self) -> list[str]:
        return sorted(set(self._ring.values()))
