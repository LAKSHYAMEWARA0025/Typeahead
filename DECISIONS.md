# Design & Architecture Decisions Log

> A running record of every architectural choice we make, **why** we made it, the alternatives we rejected, and the trade-offs. Use this to revise for the viva (Section 11 of the assignment requires explaining every major design choice).

---

## Project: Search Typeahead System

A system that suggests popular search queries as the user types, records searches, ranks by popularity (and later recency), and serves suggestions with low latency via a distributed cache.

---

## Decision Log

### D1 — Backend: Python + FastAPI
- **Choice:** Python with the FastAPI framework.
- **Why:** Highly readable (good for explaining logic in a viva), async-native (helps with non-blocking batch writes), and auto-generates interactive API docs at `/docs` (Swagger) — which doubles as our API documentation deliverable.
- **Alternatives rejected:** Node/Express (fine, but we wanted Python's readability), Spring Boot (verbose, heavy local setup), Go (great concurrency but more boilerplate for a quick UI-connected demo).
- **Trade-off:** Python is slower per-request than Go/Java, but the cache layer is what determines our latency, not raw language speed.

### D2 — Frontend: React
- **Choice:** React single-page app.
- **Why:** Clean component model for the search box + suggestion dropdown, good ergonomics for debouncing and keyboard navigation (the UI requirements).
- **Alternatives rejected:** Plain HTML/JS (simpler, but React makes debounce/keyboard state cleaner). 
- **Trade-off:** Adds a build toolchain, but UI is a small slice of the grade; the backend design is the focus.

### D3 — Primary data store: Supabase (managed PostgreSQL), with SQLite local fallback
- **Choice:** PostgreSQL hosted on Supabase as the source of truth for `query -> count`. Falls back to a local SQLite file when no cloud connection string is configured.
- **Why:** Postgres is a real, valid SQL database that runs identically locally and when deployed (just a connection string). It gives credible read/write metrics for the performance report and a clean "query-count table + index" story. Supabase has a free tier and works when hosted.
- **Alternatives rejected:** MongoDB Atlas (SQL gives a cleaner indexed-prefix story), pure in-memory+file (weak "real database" story).
- **Trade-off:** A network round-trip to the DB is slower than memory — which is exactly why we put a cache in front of it.

### D4 — Distributed cache: Real Redis, multiple logical nodes via consistent hashing
- **Choice:** Managed Redis (e.g. Upstash free tier). We model several **logical cache nodes** and a **consistent-hashing ring** decides which node owns each prefix key. Falls back to in-process in-memory nodes when no Redis is configured.
- **Why:** Satisfies the requirement that the cache be distributed across multiple nodes with consistent hashing deciding ownership. Real Redis survives deployment and gives an authentic caching story.
- **Alternatives rejected:** Purely simulated in-process nodes (lost on restart, not shared across app instances).
- **Trade-off:** More moving parts than a single in-memory cache, but far more realistic and a stronger viva story.

### D5 — Dataset: Wikipedia pageviews (revised from AOL)
- **Choice:** English Wikipedia **pageviews** hourly dump from `dumps.wikimedia.org`. Each line is `domain page_title views bytes`; we keep `en`/`en.m`, drop namespaced/special pages, normalize titles (underscores→spaces, lowercase, URL-decode) and SUM the view counts. Loaded **1,506,780 distinct real titles** from one hour (9.2M views) — far above the 100k minimum.
- **Why we switched from AOL:** Pageviews download in one step with **no account/login** (AOL needs Kaggle), the **counts are built-in** (no aggregation guesswork), and the titles are genuinely relevant search-like terms (people, places, products, concepts). The assignment explicitly allows "page titles".
- **Alternatives kept available:** The loader still supports AOL logs (`--aol-file/--aol-dir`) and a synthetic generator (`scripts/make_sample.py`) for a zero-download quick start.
- **Trade-off:** A single hour has a long tail of count=1 titles; popular titles still surface correctly because we rank by count. `--top N` can trim to the most popular N if desired.

### D6b — Prefix lookup implemented as a RANGE SCAN (index-friendly equivalent of LIKE)
- **Refinement of D6:** We query `WHERE query >= :prefix AND query < :upper ORDER BY count DESC LIMIT 10`, where `upper` increments the prefix's last character. This is logically identical to `LIKE 'prefix%'` but **uses the B-tree index on both SQLite and Postgres** — SQLite's default case-insensitive `LIKE` cannot use an index and would full-scan 1.5M rows. Rows and prefixes are both lowercased, so a binary range comparison is a correct case-insensitive prefix match.
- **Measured:** cold reads 5–7ms, warm (cache hit) ~3.5ms, broad prefix `the` ~36ms, on 1.5M rows in SQLite.

### D6 — Prefix lookup: SQL index + prefix match, ranked by count
- **Choice:** Store rows in a `queries` table with an index on the (normalized, lowercased) query column; serve suggestions with a prefix match `... ORDER BY count DESC LIMIT 10`.
- **Why:** Leverages the real database and its B-tree index, simple to explain, and the cache makes repeated reads fast. Normalizing to lowercase handles the mixed-case-input requirement.
- **Alternatives rejected:** In-memory Trie (textbook, O(prefix) lookups, but more code/memory and rebuilt on startup), hybrid Trie+SQL (most complex).
- **Trade-off:** A `LIKE 'prefix%'` scan is slower than a trie for cold reads, but the cache absorbs the hot path; the DB index keeps cold reads acceptable.
- **Note for viva:** `LIKE 'prefix%'` can use a B-tree index only for left-anchored patterns and (in Postgres) needs a `text_pattern_ops` index or C locale. The index-guaranteed equivalent is a **range scan** (`query >= 'iph' AND query < 'iph￿'`), which we keep in mind as the optimization.

### D7 — Local dev: env-var config, cloud-first with graceful local fallback
- **Choice:** App reads Supabase/Redis connection details from environment variables. If they're absent, it automatically falls back to local SQLite + in-process cache so the app always runs without any cloud setup.
- **Why:** One codebase runs both locally (zero setup) and in production (set the env vars). No Docker required.
- **Alternatives rejected:** Docker Compose (faithful but needs Docker running), cloud-only (can't run until accounts exist).
- **Trade-off:** Two possible backends means we must keep the SQL portable across Postgres and SQLite (we use SQLAlchemy + portable SQL to handle this).

---

### D8 — Cache strategy: cache-aside (lazy loading)
- **Choice:** On `/suggest`, check the cache first; on a miss, read the DB and then populate the cache. Writes do **not** go through the cache.
- **Why:** Simplest to reason about and explain; resilient (if the cache is down, suggestions still work, just slower); matches the requirement "use a cache before falling back to the primary store". Counts change slowly and are batched, so a write-through cache would add latency for little benefit.
- **Alternatives rejected:** Read-through (more cache-layer machinery), write-through (adds write latency; unnatural with batched writes).
- **Trade-off:** First read of a cold prefix pays the DB cost; every subsequent read within the TTL is memory-speed.

### D9 — Cache invalidation: TTL backstop + active invalidation at the BATCH-FLUSH boundary (not per-search)
- **Choice:** Every cache entry has a TTL (`CACHE_TTL_SECONDS`). We do **not** invalidate on each search. Instead, the batch writer invalidates the affected prefixes **once per flush** (deduplicated across the batch), because that's when the DB's truth actually changes.
- **Why (the key reasoning):** Per-search invalidation is (a) cache-write-heavy — one search touches ~`len(query)` prefix keys — and (b) ineffective under batched writes, because the count change isn't in the DB until the batch flushes; invalidating earlier just re-caches the same stale value. Flushing-time invalidation gives fresh data right after a flush, far fewer cache deletes, and ties M4 (cache) and M6 (batch writes) together cleanly.
- **Alternatives rejected:** Per-search active invalidation (write storm + premature), TTL-only (simple, but a popularity bump waits up to a full TTL even after the DB is updated).
- **Trade-off:** Freshness window = time-until-next-flush (then immediate). Between flushes, reads can be up to TTL stale — acceptable for popularity ranking, which is inherently approximate.

### D10 — Consistent hashing: hash ring with virtual nodes
- **Choice:** A consistent-hash ring (`md5`-based 128-bit positions) with `CACHE_VNODES` (default 150) virtual nodes per physical node. A prefix key hashes to a point; we walk clockwise (binary search) to the owning node.
- **Why:** Adding/removing a node only remaps ≈1/N of keys instead of nearly all (which `hash(key) % N` would). Virtual nodes smooth out the otherwise-lumpy key distribution so load is balanced across nodes.
- **Trade-off:** More vnodes = smoother balance but a larger ring (more memory, slightly slower lookups). 150 is a well-known sweet spot. `md5` is used only for uniform distribution, not security.

### D11 — Cache backend for local runs: real Redis (3 nodes via docker-compose)
- **Choice:** Run real Redis locally as 3 containers (ports 6379/6380/6381) = 3 logical cache nodes; the consistent-hash ring routes prefixes across them. Not hosted anywhere; README documents the setup.
- **Why:** Satisfies "distributed across multiple cache nodes" with genuinely separate Redis processes, and Redis enforces TTL natively. The in-process map remains as a zero-setup fallback.
- **Trade-off:** Requires Docker running locally; mitigated by the automatic in-process fallback when `REDIS_NODES` is unset.

### D12 — Batch writes: in-memory aggregation buffer, flush on size OR time
- **Choice:** Buffer search submissions in an in-process `{query -> pending_increment}` map. Flush as a single transaction when the buffer reaches `BATCH_SIZE` (default 100 distinct queries) **OR** every `FLUSH_INTERVAL_SECONDS` (default 5s), whichever first. On flush, invalidate the cache prefixes of the flushed queries (deduped).
- **Why:** Aggregating duplicates collapses many searches for the same query into one `+N` update; one transaction per flush instead of one per search massively cuts DB writes. Size+time bounds both memory and staleness.
- **Failure trade-off (rubric requires discussing):** The buffer is in memory, so an app crash between flushes loses un-flushed increments. Accepted because counts are approximate popularity (not transactional data), the loss window is only seconds, and we flush on graceful shutdown. Durable alternatives considered: write-ahead log on disk, or a Redis list/stream the worker drains — both survive crashes at the cost of extra I/O/complexity.
- **Write-reduction evidence:** exposed at `/health` and `/admin/flush` as `reduction_factor = searches_submitted / db_flush_operations`.
- **New-query initial count (note):** via the batched path a brand-new query is INSERTed at its aggregated buffered increment (e.g. searched 3× in one window → inserted at 3), which is ≥ `INITIAL_QUERY_COUNT` (default 1). The synchronous `record_search` path (unused by `/search`, kept for reference) uses `INITIAL_QUERY_COUNT` exactly. This is intentional — the batched count reflects the real number of submissions in the window — and for the common single-submit case both paths agree (count = 1).

### D13 — Frontend: Vite + React + TypeScript + Tailwind
- **Choice:** Vite build tool, React with TypeScript (`.tsx`), styled with Tailwind CSS.
- **Why:** Vite is the modern fast dev server; TS catches integration bugs against the typed API client; Tailwind makes a clean, usable dark layout quickly. Debouncing is implemented with a `useDebounce` hook (250ms) so each settled prefix triggers exactly one `/suggest` call; in-flight requests are aborted with `AbortController` when the user keeps typing.
- **Key UI mechanics:** live dropdown, full keyboard nav (↑/↓/Enter/Escape), submit on Enter/button/click, dummy-response display, trending section, loading + error + no-match states.
- **Trade-off:** TS+Tailwind add build config vs plain JS/CSS, but both are industry-standard and the typed client prevents frontend/backend drift.

### D14 — Trending / recency-aware ranking (M5)
- **Model:** Exponential time-decay with a half-life. Each query keeps `(score, last_ts)`; `decayed(now) = score * 0.5^((now-last_ts)/HALF_LIFE)`. A search decays the old score to now, then adds the increment.
- **(1) How recent searches are tracked:** an in-memory `RecencyTracker` (`{query -> (score, last_ts)}`, bounded to `RECENCY_MAX_TRACKED`, LRU-by-score pruning). It is updated by the **batch writer at flush time** — reusing the aggregation we already compute, so recency costs no extra writes.
- **(2) How recency affects ranking:** enhanced `/suggest` ranks a candidate pool by `final = count + W * decayed_recency` (`W = RECENCY_WEIGHT`). Trending ranks purely by `decayed_recency`. The candidate pool = top-`SUGGEST_CANDIDATE_POOL` by count for the prefix, unioned with recently-hot queries matching the prefix (so a hot-but-low-count query can surface).
- **(3) Avoiding permanent over-ranking:** decay. A query spiked-then-quiet loses score every second (half-life). **Measured:** top trending score fell 24.44→17.20 over 15s (≈0.5^(15/30)), so spikes fade automatically — a raw counter never would.
- **(4) Cache invalidation when rankings change:** the batch writer invalidates the affected prefixes on each flush (same hook as D9), so the next read recomputes the blended order. Between flushes, continuous decay makes cached lists slightly stale, bounded by `CACHE_TTL_SECONDS`.
- **(5) Trade-offs (freshness / latency / complexity):** in-memory tracker = lowest latency + simplest, but lost on crash and not shared across instances (same accepted trade-off as the batch buffer; Redis ZSET is the durable alternative). Freshness is bounded by flush interval + cache TTL. Complexity is one small module + one flush hook.
- **Same API, two modes:** `GET /suggest?q=..&ranking=basic|recency` (default `recency`) — lets us demonstrate the difference directly. Verified: `einstein cross` (count 15) is absent from the basic top-6 but ranks #2 under recency.
- **Tunables:** `RECENCY_HALF_LIFE_SECONDS` (default 600), `RECENCY_WEIGHT` (default 50), `RECENCY_MAX_TRACKED` (5000), `SUGGEST_CANDIDATE_POOL` (50). Demo above used half-life=30, W=100 for a fast, visible effect.

### D15 — UI visual identity: "Reading Room" (card-catalog aesthetic)
- **Choice:** Redesigned the UI around a single load-bearing metaphor — the app is a **card catalog of Wikipedia**. Warm paper (`#F4EFE6`) with a ruled-ledger background locked to a 32px baseline grid; suggestions are index cards with a sequential **filing number** (`No. 0001`), the article title, and a "times pulled" count (`⟲`). Selecting a card **physically protrudes** it (translate + hard library-blue offset shadow + filing bar).
- **Type system (defeats the #1 AI tell):** three faces, each with one job — **Fraunces** serif *only* for article/record titles, **Inter** for all body/UI text, **Spline Sans Mono** for every "administrative" datum (filing numbers, counts, labels, status strip, keyboard hints). Counts use tabular-nums so digits never reflow.
- **Palette:** paper/card/ink/muted-ink + library blue (`#2D4A6B`) for focus & selection + archive red (`#9E3B2E`) for the resting input rule. Deliberately avoids the three AI clichés (cream+serif+terracotta, neon-on-black, broadsheet hairlines).
- **Motion:** exactly two designed moments — the drawer-slide of cards opening (28ms stagger) and the single-card selection protrusion. Everything else is still. Respects `prefers-reduced-motion`.
- **How it was chosen:** a design workflow generated 4 distinct directions (card-catalog, command console, editorial, live board), each adversarially critiqued for templated-ness / relatability / executability; "Reading Room" scored highest (8/10, low templated-risk) and was synthesized into the implemented spec, with the critique's fixes applied (cut a gimmicky rotated stamp, made filing numbers honest/sequential, dialed motion back to two moments).
- **Why it fits the brief:** the metaphor is true to the data (a catalog *is* a search index; pageviews honestly reframe as "how often a card is pulled"), so it reads as intentional rather than decorative.
- **Accessibility:** full ARIA combobox/listbox/option semantics, `aria-live` status strip, focus-visible outlines, decorative glyphs `aria-hidden`, contrast ≥ AA.
- **Artifacts:** screenshots in `docs/screenshots/` (idle, dropdown, selection, card record, einstein).
- **Embellishment pass (D15b):** a second curation workflow added five *subtle* details that stay within the restraint budget (no third motion moment; only texture pushed, to a 3.5% whisper): (1) a masthead **colophon** line `EDITION · MMXXVI — 1,506,780 CARDS ON FILE — INDEXED HOURLY` using the **live** row count + roman-numeral year; (2) an **Oxford double-rule** (thick-over-thin) under the masthead, used once; (3) a `[ MOST PULLED ]` filing-drawer label capping the Trending divider; (4) a single **fleuron ❧** closing the page; (5) a fixed **fractal-noise paper grain** at 3.5% multiply for tooth. Deliberately rejected as gaudy: deckle edges, a ledger spine, a page vignette, expanding blue onto the active card, and a boxed count chip.

---

### D16 — Cache resilience: fail-safe operations + per-node circuit breaker
- **Choice:** every cache operation is wrapped so a Redis node failure **degrades gracefully** — a failed read becomes a miss (the caller reads the DB), a failed write/invalidate is skipped; the request never 500s. A per-node **circuit breaker** (`CACHE_NODE_COOLDOWN_SECONDS`, default 5s) skips a node that just errored so we don't pay the socket timeout on every request, then auto-probes and recovers after the cooldown. The Redis client uses 1s connect/read timeouts so a dead node fails fast.
- **Why:** makes the PACELC "favour availability on cache failure" stance *real* — the cache is a pure optimization, so losing a node costs only latency (extra DB reads), not correctness or uptime.
- **Verified live:** killed a running Redis node — `/suggest` for its prefixes returned HTTP 200 from the DB; the first request was ~1s (trips the breaker), subsequent ones ~4 ms; `/health` stayed instant; the node auto-recovered to cache hits after restart + cooldown.
- **Trade-off:** a tripped node serves uncached (DB) reads during its cooldown window; the cooldown bounds the repeated-timeout cost. Resolves the gap previously noted in QUESTIONS-ANSWERS §15/§20.

---

## Milestone Status
- [x] M1 — Dataset load + basic suggestion API
- [x] M2 — React frontend (search box, dropdown, keyboard nav, trending)
- [x] M3 — Search submission + query-count updates
- [x] M4 — Distributed cache + consistent hashing (+ /cache/debug)
- [x] M5 — Trending / recency-aware ranking
- [x] M6 — Batch writes (aggregation buffer, size/time flush, flush-time invalidation)

## Final Acceptance
- **Verdict: COMPLETE.** Adversarial audit (6 dimensions + README/setup accuracy, reading the real source) found **41/41 requirements met, 0 partial, 0 missing, 0 must-fix**. Live runtime battery passed all functional checks (edge cases, insert+increment, cache routing on real Redis, consistent-hashing balance/remap, batch reduction, recency divergence). Fresh-boot smoke test + production build both clean.
- The 4 flagged cosmetic polish items were all addressed: consistent-hashing evidence persisted to `docs/hashing.txt` (+ PERFORMANCE.md §5), README PowerShell equivalents added, row-count display reconciled to 1,506,780, and new-query initial-count behavior documented (D12). Unused Vite scaffold files removed; font type-shim added so `tsc -b` builds clean.

## Open / Upcoming
- [x] Bring up real Redis locally (docker-compose, 3 nodes) and re-run cache tests
      → verified: 12 prefixes spread 5/3/4 across redis-0/1/2; app node_sizes == container DBSIZE; TTL native in Redis.
- [x] README (setup, dataset, API docs, run instructions) → README.md
- [x] Architecture diagram → docs/architecture.html (published artifact)
- [x] Performance report (latency incl. p95, cache hit rate, DB read/write counts, write reduction) → PERFORMANCE.md
- [x] Screenshots → docs/screenshots/ (idle, dropdown, selection, card record, einstein)
