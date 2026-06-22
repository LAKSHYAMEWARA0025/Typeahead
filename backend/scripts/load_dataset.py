"""
Dataset loader.

Reads the AOL search-log files, aggregates duplicate queries into counts, and
bulk-loads them into the `queries` table (the primary data store).

AOL file format (tab-separated, one search per line):
    AnonID \t Query \t QueryTime \t ItemRank \t ClickURL
We only need the Query column; counting how often each query appears across all
rows IS the popularity count (this is the "derive counts by aggregation" the
assignment mentions).

Usage:
    # Load every .txt/.tsv file in a folder of AOL files:
    python -m scripts.load_dataset --aol-dir path/to/aol-data

    # Or a single file:
    python -m scripts.load_dataset --aol-file path/to/user-ct-test-collection-01.txt

    # Limit how many distinct queries are kept (top-N by count):
    python -m scripts.load_dataset --aol-dir path/to/aol-data --top 200000
"""
from __future__ import annotations

import argparse
import glob
import gzip
import os
import sys
from collections import Counter
from urllib.parse import unquote

# Make `app` importable when run as `python -m scripts.load_dataset` from backend/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from app import config, db  # noqa: E402

INSERT_BATCH = 5000


def iter_queries_from_file(path: str):
    """Yield the normalized Query field from each AOL log line."""
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        header_skipped = False
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2:
                continue
            # First line is usually a header: AnonID  Query  QueryTime ...
            if not header_skipped:
                header_skipped = True
                if parts[1].strip().lower() == "query":
                    continue
            q = parts[1].strip().lower()
            # AOL uses "-" for blank queries; skip junk/empty.
            if not q or q == "-":
                continue
            yield q


def aggregate(paths: list[str]) -> Counter:
    counter: Counter = Counter()
    for p in paths:
        print(f"  reading {p} ...")
        for q in iter_queries_from_file(p):
            counter[q] += 1
    return counter


# --- Wikipedia pageviews format ---------------------------------------------
# Each line:  <domain_code> <page_title> <view_count> <response_bytes>
#   e.g.      en Cleopatra 5 0
# Titles use underscores for spaces and may be percent-encoded. We keep only the
# English Wikipedia (desktop "en" + mobile "en.m"), drop namespaced/special pages,
# and SUM the view counts (the counts are already provided, unlike AOL).
_SKIP_PREFIXES = ("special:", "wikipedia:", "file:", "help:", "category:",
                  "template:", "portal:", "talk:", "user:", "draft:", "module:")


def iter_pageviews_from_file(path: str, domains: set[str]):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split(" ")
            if len(parts) < 3:
                continue
            domain, title, views = parts[0], parts[1], parts[2]
            if domain not in domains:
                continue
            try:
                views_n = int(views)
            except ValueError:
                continue
            title = unquote(title).replace("_", " ").strip().lower()
            if not title or title == "main page" or ":" in title:
                continue
            if title.startswith(_SKIP_PREFIXES):
                continue
            # Drop obvious noise: single chars, pure punctuation.
            if len(title) < 2:
                continue
            yield title, views_n


def aggregate_pageviews(paths: list[str], domains: set[str]) -> Counter:
    counter: Counter = Counter()
    for p in paths:
        print(f"  reading {p} ...")
        for title, views in iter_pageviews_from_file(p, domains):
            counter[title] += views
    return counter


def bulk_load(counter: Counter, top: int | None) -> int:
    items = counter.most_common(top) if top else list(counter.items())
    print(f"  inserting {len(items):,} distinct queries ...")

    eng = db.engine()
    # Fresh load: clear existing rows so counts aren't doubled on re-runs.
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM queries"))

    inserted = 0
    batch: list[dict] = []
    insert_sql = text(
        "INSERT INTO queries (query, count, last_searched_at) "
        "VALUES (:query, :count, NULL)"
    )
    with eng.begin() as conn:
        for q, c in items:
            batch.append({"query": q, "count": c})
            if len(batch) >= INSERT_BATCH:
                conn.execute(insert_sql, batch)
                inserted += len(batch)
                batch = []
                print(f"    {inserted:,} inserted ...", end="\r")
        if batch:
            conn.execute(insert_sql, batch)
            inserted += len(batch)
    print(f"\n  done: {inserted:,} rows.")
    return inserted


def main() -> None:
    ap = argparse.ArgumentParser(description="Load a dataset into the queries table.")
    ap.add_argument("--aol-dir", help="folder containing AOL .txt/.tsv files")
    ap.add_argument("--aol-file", help="a single AOL file")
    ap.add_argument("--pageviews-file", help="a Wikipedia pageviews file (.gz or text)")
    ap.add_argument("--pageviews-dir", help="folder of Wikipedia pageviews files")
    ap.add_argument("--domains", default="en,en.m",
                    help="comma list of pageviews domain codes to keep (default en,en.m)")
    ap.add_argument("--top", type=int, default=None, help="keep only top-N queries by count")
    args = ap.parse_args()

    print(f"Data store: {config.describe()['data_store']}")
    db.init_schema()

    # --- Wikipedia pageviews mode ---
    pv_paths: list[str] = []
    if args.pageviews_file:
        pv_paths.append(args.pageviews_file)
    if args.pageviews_dir:
        for ext in ("*.gz", "*.txt"):
            pv_paths.extend(glob.glob(os.path.join(args.pageviews_dir, ext)))
    if pv_paths:
        domains = {d.strip() for d in args.domains.split(",") if d.strip()}
        counter = aggregate_pageviews(pv_paths, domains)
        print(f"  aggregated {len(counter):,} distinct page titles "
              f"({sum(counter.values()):,} total views) from domains {sorted(domains)}.")
        bulk_load(counter, args.top)
        print(f"Total rows now in DB: {db.count_rows():,}")
        return

    # --- AOL mode ---
    paths: list[str] = []
    if args.aol_file:
        paths.append(args.aol_file)
    if args.aol_dir:
        for ext in ("*.txt", "*.tsv", "*.gz"):
            paths.extend(glob.glob(os.path.join(args.aol_dir, ext)))
    if not paths:
        ap.error("provide one of --pageviews-file/--pageviews-dir or --aol-dir/--aol-file")

    counter = aggregate(paths)
    print(f"  aggregated {len(counter):,} distinct queries "
          f"from {sum(counter.values()):,} total searches.")
    bulk_load(counter, args.top)
    print(f"Total rows now in DB: {db.count_rows():,}")


if __name__ == "__main__":
    main()
