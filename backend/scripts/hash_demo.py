"""
Consistent-hashing demonstration / evidence generator.

Proves the two properties that justify consistent hashing over naive `hash % N`:
  1. BALANCE      - keys spread roughly evenly across nodes (thanks to vnodes).
  2. MINIMAL MOVE - adding a node remaps only ~1/N of keys, vs ~all keys for modulo.

Run:  python -m scripts.hash_demo
"""
from __future__ import annotations

import hashlib
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.consistent_hash import ConsistentHashRing  # noqa: E402

NUM_KEYS = 100_000
KEYS = [f"prefix-{i}" for i in range(NUM_KEYS)]


def modulo_owner(key: str, nodes: list[str]) -> str:
    h = int(hashlib.md5(key.encode()).hexdigest(), 16)
    return nodes[h % len(nodes)]


def pct(n: int) -> str:
    return f"{100*n/NUM_KEYS:5.2f}%"


def main() -> None:
    print(f"Hashing {NUM_KEYS:,} keys.\n")

    # --- 1. BALANCE across 3 nodes -------------------------------------------
    nodes3 = ["node-0", "node-1", "node-2"]
    ring = ConsistentHashRing(nodes3, vnodes=150)
    dist = Counter(ring.get_node(k) for k in KEYS)
    print("Distribution across 3 nodes (consistent hashing, 150 vnodes):")
    for n in nodes3:
        print(f"  {n}: {dist[n]:>7,}  ({pct(dist[n])})")
    print(f"  ideal per node = {pct(NUM_KEYS // 3)}\n")

    # --- 2a. MINIMAL MOVEMENT: consistent hashing, add a 4th node ------------
    before = {k: ring.get_node(k) for k in KEYS}
    ring.add_node("node-3")
    after = {k: ring.get_node(k) for k in KEYS}
    moved = sum(1 for k in KEYS if before[k] != after[k])
    print("Add node-3 (3 -> 4 nodes):")
    print(f"  consistent hashing remapped: {moved:,} keys ({pct(moved)})")
    print(f"  theoretical ideal ~1/4    : {pct(NUM_KEYS // 4)}")

    # --- 2b. Compare with naive modulo --------------------------------------
    nodes4 = nodes3 + ["node-3"]
    mod_before = {k: modulo_owner(k, nodes3) for k in KEYS}
    mod_after = {k: modulo_owner(k, nodes4) for k in KEYS}
    mod_moved = sum(1 for k in KEYS if mod_before[k] != mod_after[k])
    print(f"  naive hash % N remapped   : {mod_moved:,} keys ({pct(mod_moved)})  <-- almost everything\n")

    # --- 3. Node failure: remove a node -------------------------------------
    ring.remove_node("node-3")
    restored = {k: ring.get_node(k) for k in KEYS}
    moved_back = sum(1 for k in KEYS if after[k] != restored[k])
    print("Remove node-3 (4 -> 3 nodes, simulates a node failing):")
    print(f"  consistent hashing remapped: {moved_back:,} keys ({pct(moved_back)})")
    print("  (only keys that had landed on node-3 move; the rest are untouched)")


if __name__ == "__main__":
    main()
