// Thin typed client for the FastAPI backend.
// Base URL is configurable via Vite env (VITE_API_BASE); defaults to local backend.
const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000";

export interface Suggestion {
  query: string;
  count: number;
}

export interface SearchResult {
  message: string;
  query: string;
  buffered: boolean;
}

// GET /suggest?q=<prefix> — up to 10 prefix matches sorted by count desc.
// `signal` lets the caller abort an in-flight request when the user keeps typing.
export async function fetchSuggestions(
  prefix: string,
  signal?: AbortSignal
): Promise<Suggestion[]> {
  const url = `${API_BASE}/suggest?q=${encodeURIComponent(prefix)}`;
  const res = await fetch(url, { signal });
  if (!res.ok) throw new Error(`suggest failed: ${res.status}`);
  const data = await res.json();
  return data.suggestions as Suggestion[];
}

// POST /search — submit a search; backend buffers it for a batched write.
export async function submitSearch(query: string): Promise<SearchResult> {
  const res = await fetch(`${API_BASE}/search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query }),
  });
  if (!res.ok) throw new Error(`search failed: ${res.status}`);
  return (await res.json()) as SearchResult;
}

// GET /health — used for the masthead colophon's real "cards on file" count.
export async function fetchCatalogSize(): Promise<number> {
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (!res.ok) return 0;
    const data = await res.json();
    return (data.rows as number) ?? 0;
  } catch {
    return 0;
  }
}

// GET /trending — top trending queries (recency-aware once M5 lands).
export async function fetchTrending(limit = 10): Promise<Suggestion[]> {
  const res = await fetch(`${API_BASE}/trending?limit=${limit}`);
  if (!res.ok) throw new Error(`trending failed: ${res.status}`);
  const data = await res.json();
  return data.trending as Suggestion[];
}
