"""
Central configuration, driven entirely by environment variables.

Design (DECISIONS.md D7): the app is "cloud-first with graceful local fallback".
 - If DATABASE_URL is set  -> use that (Supabase/Postgres in production).
 - If it is NOT set        -> fall back to a local SQLite file so the app always runs.
 - If REDIS_NODES is set   -> use those real Redis instances as logical cache nodes.
 - If it is NOT set        -> fall back to in-process in-memory cache nodes.

This means one codebase runs locally with zero setup AND in production by just
setting env vars. Nothing in the rest of the code needs to know which backend is active.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Load a .env file (if present) into os.environ. Safe no-op if the file is absent.
load_dotenv()

# --- Paths -------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent          # .../backend
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

# --- Primary data store ------------------------------------------------------
# Example Supabase value:
#   postgresql+psycopg2://postgres:<pw>@db.<ref>.supabase.co:5432/postgres
# When unset we build a local SQLite URL pointing at backend/data/typeahead.db
_DEFAULT_SQLITE = f"sqlite:///{(DATA_DIR / 'typeahead.db').as_posix()}"
DATABASE_URL = os.getenv("DATABASE_URL", _DEFAULT_SQLITE)
USING_SQLITE = DATABASE_URL.startswith("sqlite")

# --- Cache -------------------------------------------------------------------
# Comma-separated list of Redis URLs, one per logical node. Example:
#   REDIS_NODES=redis://default:pw@host-a:6379,redis://default:pw@host-b:6379
# When unset we simulate N in-process nodes (CACHE_NODE_COUNT of them).
_redis_nodes_raw = os.getenv("REDIS_NODES", "").strip()
REDIS_NODES = [u.strip() for u in _redis_nodes_raw.split(",") if u.strip()]
USING_REAL_REDIS = len(REDIS_NODES) > 0

# Number of simulated logical nodes when no real Redis is configured.
CACHE_NODE_COUNT = int(os.getenv("CACHE_NODE_COUNT", "3"))

# Virtual nodes (replicas) per physical node on the consistent-hash ring.
# More replicas => smoother key distribution. 150 is a common default.
CACHE_VNODES = int(os.getenv("CACHE_VNODES", "150"))

# How long a cached suggestion list stays valid, in seconds.
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "60"))

# Circuit breaker: after a node errors, skip it (serve from DB) for this many
# seconds before probing it again — avoids paying the socket timeout on every
# request to a down node.
CACHE_NODE_COOLDOWN_SECONDS = float(os.getenv("CACHE_NODE_COOLDOWN_SECONDS", "5"))

# --- Suggestion behaviour ----------------------------------------------------
MAX_SUGGESTIONS = int(os.getenv("MAX_SUGGESTIONS", "10"))

# --- Misc --------------------------------------------------------------------
# When a brand-new query is submitted, the count it starts at.
INITIAL_QUERY_COUNT = int(os.getenv("INITIAL_QUERY_COUNT", "1"))

# --- Batch writes ------------------------------------------------------------
# Flush when EITHER the buffer holds BATCH_SIZE distinct queries OR
# FLUSH_INTERVAL_SECONDS has elapsed since the last flush (whichever first).
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "100"))
FLUSH_INTERVAL_SECONDS = float(os.getenv("FLUSH_INTERVAL_SECONDS", "5"))

# --- Trending / recency-aware ranking (M5) -----------------------------------
# Recency score halves every RECENCY_HALF_LIFE_SECONDS. Smaller => more "live".
RECENCY_HALF_LIFE_SECONDS = float(os.getenv("RECENCY_HALF_LIFE_SECONDS", "600"))  # 10 min
# Blend weight W in: final_score = count + W * decayed_recency.
RECENCY_WEIGHT = float(os.getenv("RECENCY_WEIGHT", "50"))
# Max distinct queries kept in the in-memory recency tracker (bounded memory).
RECENCY_MAX_TRACKED = int(os.getenv("RECENCY_MAX_TRACKED", "5000"))
# How many top-by-count rows we pull as the candidate pool to re-rank per prefix.
SUGGEST_CANDIDATE_POOL = int(os.getenv("SUGGEST_CANDIDATE_POOL", "50"))


def describe() -> dict:
    """Human-readable snapshot of the active configuration (for /health & logs)."""
    return {
        "data_store": "sqlite (local fallback)" if USING_SQLITE else "postgres",
        "cache": "real-redis" if USING_REAL_REDIS else "in-process (fallback)",
        "cache_logical_nodes": len(REDIS_NODES) if USING_REAL_REDIS else CACHE_NODE_COUNT,
        "cache_vnodes_per_node": CACHE_VNODES,
        "cache_ttl_seconds": CACHE_TTL_SECONDS,
        "max_suggestions": MAX_SUGGESTIONS,
    }
