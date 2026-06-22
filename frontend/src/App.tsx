import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchCatalogSize,
  fetchTrending,
  submitSearch,
  type SearchResult,
  type Suggestion,
} from "./api";
import { SearchBox } from "./SearchBox";
import { Trending } from "./Trending";

// Roman numerals for the colophon's edition year (a real-data detail, tastefully set).
function toRoman(n: number): string {
  const map: [number, string][] = [
    [1000, "M"], [900, "CM"], [500, "D"], [400, "CD"], [100, "C"],
    [90, "XC"], [50, "L"], [40, "XL"], [10, "X"], [9, "IX"], [5, "V"], [4, "IV"], [1, "I"],
  ];
  let r = "";
  for (const [v, s] of map) while (n >= v) { r += s; n -= v; }
  return r;
}

export default function App() {
  const [lastResult, setLastResult] = useState<SearchResult | null>(null);
  const [lastTime, setLastTime] = useState("");
  const [trending, setTrending] = useState<Suggestion[]>([]);
  const [catalogSize, setCatalogSize] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const loadTrending = useCallback(() => {
    fetchTrending(10)
      .then(setTrending)
      .catch(() => setTrending([]));
  }, []);

  useEffect(() => {
    loadTrending();
    fetchCatalogSize().then(setCatalogSize).catch(() => setCatalogSize(0));
  }, [loadTrending]);

  const editionYear = toRoman(new Date().getFullYear());
  const cardsOnFile = catalogSize ? catalogSize.toLocaleString() : "—";

  // ⌘K / Ctrl+K focuses the catalog input from anywhere on the page.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Submit a search: POST /search, show the card record, refresh trending.
  const handleSubmit = useCallback(
    async (query: string) => {
      setSubmitting(true);
      try {
        const result = await submitSearch(query);
        setLastResult(result);
        setLastTime(new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
      } catch {
        setLastResult({ message: "Error: search failed", query, buffered: false });
        setLastTime(new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
      } finally {
        setSubmitting(false);
        // Trending reflects the new search after the backend's next batch flush.
        setTimeout(loadTrending, 300);
      }
    },
    [loadTrending]
  );

  return (
    <div className="relative z-10 mx-auto flex min-h-full max-w-2xl flex-col gap-6 px-4 pt-[14vh] pb-16">
      {/* Masthead */}
      <header>
        <div className="flex items-baseline justify-between gap-4">
          <span
            className="title-serif text-2xl text-ink"
            style={{ fontVariationSettings: '"opsz" 40, "wght" 500' }}
          >
            Typeahead-HLD
          </span>
          <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-muted-ink">
            ⌘K to focus
          </span>
        </div>
        <p className="mt-1 text-sm text-muted-ink">
          A catalog of Wikipedia, indexed by how often each card is pulled.
        </p>
        {/* Colophon: real edition year (roman) + live catalog size */}
        <p className="mt-1 font-mono text-[11px] uppercase tracking-[0.12em] text-muted-ink nums">
          {`Edition · ${editionYear} — ${cardsOnFile} cards on file — indexed hourly`}
        </p>
        {/* Oxford rule (thick over thin), used only here */}
        <span aria-hidden className="mt-4 block h-px bg-rule-strong" />
        <span aria-hidden className="mt-[3px] block h-px bg-rule" />
      </header>

      <SearchBox onSubmit={handleSubmit} inputRef={inputRef} />

      {/* Card record (dummy search response) */}
      {lastResult && (
        <div className="relative overflow-hidden bg-card py-4 pl-5 pr-5">
          <span
            aria-hidden
            className="absolute left-0 top-0 h-full w-[2px] origin-top bg-blue [animation:border-draw_200ms_ease-out_both]"
          />
          <div className="font-mono text-[11px] uppercase tracking-[0.12em] text-muted-ink">
            Card record · Retrieved {lastTime}
          </div>
          <div className="title-serif mt-1 text-lg text-ink">{lastResult.query || "—"}</div>
          <div className="mt-2 font-mono text-xs text-muted-ink">
            {JSON.stringify({
              message: lastResult.message,
              query: lastResult.query,
              buffered: lastResult.buffered,
            })}
          </div>
          {lastResult.buffered && (
            <p className="mt-1 text-xs text-muted-ink">
              Queued for a batched write — count updates on the next flush.
            </p>
          )}
        </div>
      )}
      {submitting && (
        <p className="font-mono text-[11px] uppercase tracking-[0.12em] text-muted-ink">
          Retrieving…
        </p>
      )}

      <Trending items={trending} onPick={handleSubmit} />

      <footer className="mt-auto pt-6 text-center">
        <div aria-hidden className="mb-3 select-none text-[16px] leading-none text-rule-strong">
          ❧
        </div>
        <p className="font-mono text-xs text-muted-ink">
          Cache-aside · consistent hashing · batched writes — see DECISIONS.md
        </p>
      </footer>
    </div>
  );
}
