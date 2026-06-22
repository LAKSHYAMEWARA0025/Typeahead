"""
Synthetic dataset generator — lets you run and test the app IMMEDIATELY,
before downloading the full AOL dataset.

It generates >100k distinct, realistic-looking queries with a long-tail count
distribution (a few very popular queries, many rare ones), mirroring real
search traffic. Replace it later by running scripts/load_dataset.py on AOL data.

Usage:
    python -m scripts.make_sample            # ~120k distinct queries
    python -m scripts.make_sample --n 200000
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from app import db  # noqa: E402

# Building blocks to assemble plausible multi-word queries. The 4 dimensions
# multiply out to well over 120k distinct combinations (36*14*12*30 = 181,440),
# so we can satisfy the 100k+ requirement without ever looping forever.
HEADS = [
    "iphone", "samsung galaxy", "google", "facebook", "youtube", "amazon",
    "weather", "news", "java", "python", "javascript", "best", "cheap",
    "how to", "what is", "buy", "download", "free", "online", "movie",
    "nike", "adidas", "laptop", "headphones", "coffee", "pizza", "hotel",
    "flight", "car", "insurance", "recipe", "workout", "song", "lyrics", "gaming",
]
CATEGORY = [
    "", "phone", "shoes", "deal", "store", "guide", "review", "service",
    "ticket", "course", "tool", "plan", "subscription", "bundle",
]
MIDS = ["", "black", "white", "blue", "red", "wireless", "bluetooth", "usb", "hd", "4k", "mini", "ultra"]
TAILS = [
    "", "15", "pro", "max", "charger", "case", "review", "price", "near me",
    "2024", "tutorial", "for beginners", "vs", "deals", "store", "login",
    "app", "online", "free shipping", "best", "cheap", "specs", "battery",
    "screen", "camera", "release date", "update", "download", "guide", "coupon",
]


def generate(n: int) -> list[tuple[str, int]]:
    """
    Deterministically enumerate distinct queries (reproducible: no RNG), assigning
    a long-tail count distribution — a few very popular queries, many rare ones,
    mirroring real search traffic. Stops at `n` or when combinations are exhausted.
    """
    seen: dict[str, int] = {}
    rank = 0
    for h in HEADS:
        for c in CATEGORY:
            for m in MIDS:
                for t in TAILS:
                    q = " ".join(p for p in (h, c, m, t) if p).strip().lower()
                    if q in seen:
                        continue
                    rank += 1
                    # Long tail: popular queries (low rank) get high counts.
                    seen[q] = max(1, 1_000_000 // (rank + 50))
                    if len(seen) >= n:
                        return list(seen.items())
    return list(seen.items())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=120_000, help="distinct queries to generate")
    args = ap.parse_args()

    db.init_schema()
    items = generate(args.n)
    print(f"Generated {len(items):,} distinct queries. Loading ...")

    eng = db.engine()
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM queries"))
    insert_sql = text(
        "INSERT INTO queries (query, count, last_searched_at) VALUES (:query, :count, NULL)"
    )
    batch, inserted = [], 0
    with eng.begin() as conn:
        for q, c in items:
            batch.append({"query": q, "count": c})
            if len(batch) >= 5000:
                conn.execute(insert_sql, batch)
                inserted += len(batch)
                batch = []
        if batch:
            conn.execute(insert_sql, batch)
            inserted += len(batch)
    print(f"Loaded {inserted:,} rows. Total in DB: {db.count_rows():,}")


if __name__ == "__main__":
    main()
