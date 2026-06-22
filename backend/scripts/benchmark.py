"""
Performance benchmark + report generator.

Measures and writes ../PERFORMANCE.md with:
  - /suggest latency percentiles: COLD (cache miss) vs WARM (cache hit)
  - cache HIT RATE under a realistic Zipfian workload (popular prefixes repeat)
  - DB read/write counts (from /health deltas)
  - batch WRITE REDUCTION (searches submitted vs DB flush operations)

Run the backend first (against real Redis), then:
    python -m scripts.benchmark
"""
from __future__ import annotations

import json
import os
import random
import statistics
import sys
import time
import urllib.parse
import urllib.request

# Windows consoles default to cp1252 and choke on the "→" arrow; force UTF-8.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = os.getenv("BENCH_BASE", "http://127.0.0.1:8000")
RESULTS_MD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "PERFORMANCE.md")

WORDS = [
    "iphone", "cricket", "einstein", "london", "python", "tokyo", "paris",
    "berlin", "obama", "google", "india", "canada", "world", "united",
    "history", "music", "movie", "science", "george", "william", "john",
    "new york", "united states", "world war", "harry", "star", "football",
    "computer", "internet", "africa", "europe", "america", "russia", "china",
    "james", "david", "michael", "robert", "national", "international",
]


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read())


def post(path: str, body: dict) -> dict:
    data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def time_get(path: str) -> float:
    t0 = time.perf_counter()
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        r.read()
    return (time.perf_counter() - t0) * 1000.0  # ms


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def summarize(values: list[float]) -> dict:
    return {
        "n": len(values),
        "mean": round(statistics.fmean(values), 2),
        "p50": pct(values, 0.50),
        "p95": pct(values, 0.95),
        "p99": pct(values, 0.99),
        "max": round(max(values), 2),
    }


def build_prefixes() -> list[str]:
    """A spread of prefixes (length 2..5) from the vocabulary."""
    out = set()
    for w in WORDS:
        for n in (2, 3, 4, 5):
            if len(w) >= n:
                out.add(w[:n])
    return sorted(out)


def main() -> None:
    print(f"Benchmarking {BASE} ...")
    health0 = get("/health")
    prefixes = build_prefixes()

    # --- COLD: clear cache, then first request per prefix (cache miss -> DB) ---
    post("/admin/cache/clear", {})
    cold = [time_get("/suggest?q=" + urllib.parse.quote(p)) for p in prefixes]

    # --- WARM: immediate re-request per prefix (cache hit) ---
    warm = [time_get("/suggest?q=" + urllib.parse.quote(p)) for p in prefixes]

    # --- Realistic Zipfian workload from a COLD cache (honest hit rate) ---
    # Clear the cache first so the hit rate reflects a cache warming up under
    # real traffic: popular prefixes repeat (hits), rare ones are first-seen (misses).
    post("/admin/cache/clear", {})
    ranks = list(range(1, len(prefixes) + 1))
    weights = [1.0 / (r ** 1.1) for r in ranks]
    # Assign Zipf weights to prefixes in a fixed (shuffled-once) order.
    shuffled = prefixes[:]
    random.shuffle(shuffled)
    health_pre = get("/health")
    N = 3000
    workload = [time_get("/suggest?q=" + urllib.parse.quote(random.choices(shuffled, weights)[0]))
                for _ in range(N)]
    health_post = get("/health")

    # Hit-rate delta for just the workload.
    h0, m0 = health_pre["cache"]["stats"]["hits"], health_pre["cache"]["stats"]["misses"]
    h1, m1 = health_post["cache"]["stats"]["hits"], health_post["cache"]["stats"]["misses"]
    wl_hits, wl_misses = h1 - h0, m1 - m0
    wl_hit_rate = round(wl_hits / (wl_hits + wl_misses), 4) if (wl_hits + wl_misses) else 0.0

    # DB reads during the whole benchmark so far.
    db_reads = health_post["db_stats"]["db_reads"] - health0["db_stats"]["db_reads"]

    # --- Batch write reduction ---
    distinct = [f"benchmark query {i}" for i in range(40)]
    SUBMITS = 2000
    batch_pre = get("/health")["batch"]
    db_writes_pre = get("/health")["db_stats"]["db_writes"]
    for _ in range(SUBMITS):
        post("/search", {"query": random.choice(distinct)})
    post("/admin/flush", {})
    time.sleep(0.5)
    batch_post = get("/health")["batch"]
    db_writes_post = get("/health")["db_stats"]["db_writes"]
    db_writes = db_writes_post - db_writes_pre

    cold_s, warm_s, wl_s = summarize(cold), summarize(warm), summarize(workload)

    # --- Write the report ---
    cache_desc = health_post["cache"]
    lines = [
        "# Performance Report",
        "",
        f"Generated by `scripts/benchmark.py` against `{BASE}`.",
        f"Cache backend: **{cache_desc['backend']}** with {len(cache_desc['nodes'])} "
        f"logical nodes ({cache_desc['vnodes_per_node']} vnodes each), TTL "
        f"{cache_desc['ttl_seconds']}s. Dataset rows: **{health_post['rows']:,}**.",
        "",
        "## 1. Suggestion latency (`GET /suggest`)",
        "",
        "| Scenario | n | mean | p50 | p95 | p99 | max |",
        "|---|---|---|---|---|---|---|",
        f"| **Cold** (cache miss → DB) | {cold_s['n']} | {cold_s['mean']} | {cold_s['p50']} | {cold_s['p95']} | {cold_s['p99']} | {cold_s['max']} |",
        f"| **Warm** (cache hit) | {warm_s['n']} | {warm_s['mean']} | {warm_s['p50']} | {warm_s['p95']} | {warm_s['p99']} | {warm_s['max']} |",
        f"| **Mixed workload** (Zipfian, {wl_s['n']} reqs) | {wl_s['n']} | {wl_s['mean']} | {wl_s['p50']} | {wl_s['p95']} | {wl_s['p99']} | {wl_s['max']} |",
        "",
        "_All latencies in milliseconds, end-to-end over HTTP (localhost)._",
        "",
        "## 2. Cache hit rate",
        "",
        f"- Realistic Zipfian workload of **{N:,}** requests over {len(prefixes)} prefixes.",
        f"- Workload hit rate: **{wl_hit_rate:.1%}** ({wl_hits:,} hits / {wl_hits + wl_misses:,} reads).",
        f"- The warm p95 ({warm_s['p95']} ms) vs cold p95 ({cold_s['p95']} ms) shows the cache speedup.",
        "",
        "## 3. Database read reduction",
        "",
        f"- During the {N:,}-request workload the cache absorbed most reads; only "
        f"**{wl_misses:,}** reached the DB (the misses).",
        f"- Total DB reads across the latency+workload phase: **{db_reads:,}** for "
        f"**{2*len(prefixes) + N:,}** suggestion requests.",
        "",
        "## 4. Batch write reduction",
        "",
        f"- Submitted **{SUBMITS:,}** searches across {len(distinct)} distinct queries.",
        f"- DB flush operations (batched writes): **{batch_post['db_flush_operations'] - batch_pre['db_flush_operations']:,}**.",
        f"- DB write operations recorded during the batch phase: **{db_writes:,}**.",
        f"- Effective write reduction: **{SUBMITS} submissions → {db_writes} DB writes "
        f"(~{round(SUBMITS / max(db_writes,1),1)}× fewer)**.",
        "",
        "## 5. Consistent hashing",
        "",
        "From `python -m scripts.hash_demo` (deterministic; full log in `docs/hashing.txt`):",
        "",
        "| Property | Consistent hashing | Naive `hash % N` |",
        "|---|---|---|",
        "| Key balance across 3 nodes | 33.1% / 34.5% / 32.4% (ideal 33.3%) | — |",
        "| Keys remapped when adding a 4th node | **24.9%** (≈ ideal 1/4) | **75.1%** |",
        "| Keys remapped when a node fails | 24.9% (only that node's keys) | — |",
        "",
        "150 virtual nodes per physical node keep load within ~1.5% of ideal, and a "
        "topology change moves only ~1/N of keys instead of nearly all — so the DB isn't "
        "stampeded when a cache node is added or lost.",
        "",
        "## Key takeaways",
        "",
        f"- **Cache cuts DB reads ~{round(N / max(wl_misses,1))}x**: {N:,} requests caused only "
        f"{wl_misses:,} DB reads ({wl_hit_rate:.1%} served from cache). This is the cache's biggest"
        " win — it shields the primary store from read load.",
        f"- **Latency**: warm p50 {warm_s['p50']} ms vs cold p50 {cold_s['p50']} ms "
        f"(~{round(cold_s['p50'] / max(warm_s['p50'], 0.01), 1)}x faster on the median).",
        "- These are **localhost** numbers, so DB round-trips are ~0ms and the indexed range-scan"
        " is already fast; the latency gap looks modest. Against a **remote** managed Postgres"
        " (e.g. Supabase) each cold read pays network RTT, so the cache's latency advantage would be"
        " far larger — while the read-reduction stays the same.",
        f"- **Batch writes cut DB writes ~{round(SUBMITS / max(db_writes,1))}x** "
        f"({SUBMITS:,} submissions → {db_writes} flushed writes) via in-memory aggregation.",
        "",
        "## How these were measured",
        "",
        "- Latency: `time.perf_counter()` around each HTTP call; percentiles by linear interpolation.",
        "- Hit rate / DB counts: deltas of the counters exposed at `GET /health`.",
        "- Cold vs warm: first request per prefix (miss) then an immediate repeat (hit), within the TTL window.",
        "- Workload: prefixes sampled with Zipf weights (`1/rank^1.1`) so popular prefixes repeat, mimicking real traffic.",
        "",
    ]
    with open(RESULTS_MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    print("\n".join(lines))
    print(f"\nWrote {os.path.abspath(RESULTS_MD)}")


if __name__ == "__main__":
    main()
