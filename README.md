# Search Typeahead System

A search typeahead (autocomplete) system like the suggestion feature in search
engines and e-commerce sites. As you type a prefix it suggests popular queries
ranked by search count (and, in the enhanced mode, by recent activity). Searches
are recorded, popularity is updated via **batched writes**, and suggestions are
served with low latency through a **distributed cache** whose nodes are chosen by
**consistent hashing**.

- **Design rationale for every choice:** [`DECISIONS.md`](DECISIONS.md)
- **Measured performance:** [`PERFORMANCE.md`](PERFORMANCE.md)

---

## 1. Features (mapped to the rubric)

| Area | What it does |
|---|---|
| Typeahead `GET /suggest` | ≤10 prefix matches, sorted by count desc; handles empty/missing/mixed-case/no-match |
| Search `POST /search` | Returns `{"message":"Searched"}` and records the query (buffered for batching) |
| Distributed cache | Cache-aside over multiple logical Redis nodes; **consistent hashing** picks the owner node; TTL + flush-time invalidation |
| Trending / recency | Recency-aware ranking: `score = count + W × decayed_recency` (exponential decay); same `/suggest` API via `?ranking=` |
| Batch writes | In-memory aggregation buffer; flush on size **or** time; ~500× fewer DB writes |
| UI (React) | Debounced search box, live dropdown, keyboard nav, dummy-response display, trending section, loading/error states |

---

## 2. Architecture

```
                  ┌─────────────────────────────────────────────────────────┐
   React UI       │                    FastAPI backend                       │
 (Vite + TS) ───► │  /suggest  ── cache-aside ──► [Consistent-hash ring] ──► Redis node 0/1/2
   debounced      │      │  miss ▼                                            (TTL cache)
   dropdown       │      │   PostgreSQL / SQLite  (primary store: query→count)
                  │  /search ──► [Batch buffer] ──(size or time)──► batch upsert ─► DB
                  │                    │                    └─► invalidate prefixes (cache)
                  │                    └─► RecencyTracker (decayed scores) ──► /trending & ranking
                  └─────────────────────────────────────────────────────────┘
```

See [`DECISIONS.md`](DECISIONS.md) for why each component is built this way.
A full **[Project Report (PDF)](docs/Typeahead-HLD-Project-Report.pdf)** bundles the architecture, dataset, API, design trade-offs, and performance numbers in one document.

---

## Screenshots

| Idle (masthead + trending) | Live suggestions (prefix “new y”) |
|---|---|
| ![Idle](docs/screenshots/01-idle.png) | ![Suggestions](docs/screenshots/02-dropdown.png) |

| Keyboard selection ("pulled" card) | Search submitted (card record) |
|---|---|
| ![Selection](docs/screenshots/03-selection.png) | ![Record](docs/screenshots/04-record.png) |

---

## 3. Tech stack

- **Backend:** Python 3.10+ / FastAPI / SQLAlchemy
- **Primary store:** PostgreSQL (Supabase) in production; **SQLite** local fallback (automatic)
- **Cache:** Redis (3 logical nodes via Docker) with a consistent-hash ring; in-process fallback if no Redis
- **Frontend:** React + TypeScript + Vite + Tailwind CSS

---

## 4. Prerequisites

- Python 3.10+ and `pip`
- Node.js 18+ and `npm`
- Docker Desktop (for the 3 Redis nodes) — optional; without it the app uses an in-process cache

---

## 5. Setup & run

### 5.1 Start the cache (3 Redis nodes)

```bash
# from the repo root
docker compose up -d        # starts redis on ports 6379, 6380, 6381
docker ps                   # verify 3 containers are up
```

### 5.2 Backend

```bash
cd backend
python -m venv .venv
# Windows PowerShell:  .venv\Scripts\Activate.ps1
# Git Bash:            source .venv/Scripts/activate
# macOS/Linux:         source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env        # then edit if needed (see Configuration below)
# PowerShell equivalent:  Copy-Item .env.example .env
```

`.env` for local dev with the Docker Redis nodes (DB left as SQLite fallback):

```
REDIS_NODES=redis://127.0.0.1:6379,redis://127.0.0.1:6380,redis://127.0.0.1:6381
```

To use Supabase/Postgres instead of SQLite, also set:

```
DATABASE_URL=postgresql+psycopg2://postgres:<password>@db.<ref>.supabase.co:5432/postgres
```

### 5.3 Load the dataset

We use **English Wikipedia pageviews** (real page titles + view counts).

```bash
# from backend/ with the venv active (bash / git-bash / macOS / Linux)
mkdir -p data/raw
curl -L -o data/raw/pageviews.gz \
  "https://dumps.wikimedia.org/other/pageviews/2024/2024-01/pageviews-20240115-120000.gz"
python -m scripts.load_dataset --pageviews-file data/raw/pageviews.gz
# optional: --top 300000   keep only the most-viewed 300k titles
```

On **Windows PowerShell**, use these equivalents for the first two lines
(`curl.exe` forces the real curl, since `curl` is an alias for `Invoke-WebRequest`):

```powershell
New-Item -ItemType Directory -Force data/raw
curl.exe -L -o data/raw/pageviews.gz "https://dumps.wikimedia.org/other/pageviews/2024/2024-01/pageviews-20240115-120000.gz"
python -m scripts.load_dataset --pageviews-file data/raw/pageviews.gz
```

No download? Generate a synthetic 120k-row dataset to start immediately:

```bash
python -m scripts.make_sample --n 120000
```

(The loader also supports AOL search logs: `--aol-file <file>` or `--aol-dir <dir>`.)

### 5.4 Run the backend

```bash
# from backend/ with the venv active
uvicorn app.main:app --reload --port 8000
```

- API root / health: <http://127.0.0.1:8000/health>
- Interactive API docs (Swagger): <http://127.0.0.1:8000/docs>

### 5.5 Frontend

```bash
cd frontend
npm install
npm run dev                 # http://127.0.0.1:5173
```

Open <http://127.0.0.1:5173> and start typing.

---

## 6. API documentation

| Method & path | Purpose | Notes |
|---|---|---|
| `GET /suggest?q=<prefix>&ranking=recency\|basic` | Fetch suggestions | ≤10 prefix matches; `recency` (default) blends count + recency, `basic` = count only |
| `POST /search` body `{"query":"..."}` | Submit a search | Returns `{"message":"Searched","query":"...","buffered":true}`; buffered for batched write |
| `GET /trending?limit=10` | Trending queries | Ranked by decayed recency score (falls back to count if idle) |
| `GET /cache/debug?prefix=<x>` | Debug cache routing | Shows the owning node and hit/miss for the prefix |
| `GET /health` | Health + live metrics | Rows, cache stats/hit-rate/node sizes, batch reduction, recency stats |
| `POST /admin/flush` | Force a batch flush | For demos/tests |
| `POST /admin/cache/clear` | Clear all cache nodes | For benchmarks |

Examples:

```bash
curl "http://127.0.0.1:8000/suggest?q=new%20y"
curl "http://127.0.0.1:8000/suggest?q=einstein&ranking=basic"
curl -X POST http://127.0.0.1:8000/search -H "Content-Type: application/json" -d '{"query":"iphone 15"}'
curl "http://127.0.0.1:8000/cache/debug?prefix=iph"
curl "http://127.0.0.1:8000/trending?limit=10"
```

---

## 7. Configuration (environment variables)

| Var | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | SQLite file | Primary store; set to a Postgres URL for Supabase |
| `REDIS_NODES` | _(unset → in-process)_ | Comma-separated Redis URLs, one per logical node |
| `CACHE_NODE_COUNT` | `3` | Simulated nodes when `REDIS_NODES` is unset |
| `CACHE_VNODES` | `150` | Virtual nodes per physical node on the ring |
| `CACHE_TTL_SECONDS` | `60` | Cache entry TTL |
| `CACHE_NODE_COOLDOWN_SECONDS` | `5` | Circuit breaker: skip a failed cache node for this long before re-probing |
| `MAX_SUGGESTIONS` | `10` | Suggestions returned |
| `BATCH_SIZE` | `100` | Flush when buffer reaches this many distinct queries |
| `FLUSH_INTERVAL_SECONDS` | `5` | Flush at least this often |
| `RECENCY_HALF_LIFE_SECONDS` | `600` | Recency score half-life |
| `RECENCY_WEIGHT` | `50` | Weight `W` in `count + W × recency` |
| `RECENCY_MAX_TRACKED` | `5000` | Max queries kept in the recency tracker |
| `SUGGEST_CANDIDATE_POOL` | `50` | Top-by-count rows pulled per prefix before re-ranking |

---

## 8. Tooling scripts (in `backend/scripts/`)

| Script | What it does |
|---|---|
| `load_dataset.py` | Load Wikipedia pageviews or AOL logs into the DB |
| `make_sample.py` | Generate a synthetic 100k+ dataset (no download) |
| `hash_demo.py` | Prove consistent-hashing balance & minimal-remap properties |
| `benchmark.py` | Measure latency/p95, hit rate, DB counts, write reduction → `PERFORMANCE.md` |

```bash
python -m scripts.hash_demo     # consistent-hashing evidence
python -m scripts.benchmark     # regenerate the performance report
```

---

## 9. Project structure

```
HLD/
├── DECISIONS.md            # every design decision + rationale (viva prep)
├── PERFORMANCE.md          # measured performance report
├── docker-compose.yml      # 3 Redis nodes
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI routes
│   │   ├── config.py           # env-driven config + local fallback
│   │   ├── db.py               # primary store (Postgres/SQLite), range-scan lookup
│   │   ├── cache.py            # distributed cache manager (Redis / in-process nodes)
│   │   ├── consistent_hash.py  # consistent-hash ring with virtual nodes
│   │   ├── suggestions.py      # normalization + cache-aside + blended ranking
│   │   ├── recency.py          # exponential-decay recency tracker
│   │   └── batch_writer.py     # aggregation buffer + size/time flush + invalidation
│   ├── scripts/                # load/benchmark/demo tools
│   └── requirements.txt
└── frontend/
    └── src/ (App, SearchBox, Trending, api, useDebounce)
```

---

## 10. Notes on failure trade-offs

- **Batch buffer & recency tracker are in-memory.** An ungraceful crash loses
  un-flushed increments (bounded by `FLUSH_INTERVAL_SECONDS`). Accepted because the
  data is approximate popularity, not transactional; we flush on graceful shutdown.
  Durable alternatives (WAL / Redis stream) are discussed in `DECISIONS.md` (D12).
- **In-process cache fallback** is per-instance and lost on restart; the real-Redis
  setup is shared and persistent within the TTL.
