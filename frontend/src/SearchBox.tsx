import { useEffect, useRef, useState } from "react";
import { fetchSuggestions, type Suggestion } from "./api";
import { useDebounce } from "./useDebounce";

interface Props {
  // Called when the user submits a search (Enter / button / picking a card).
  onSubmit: (query: string) => void;
  // App passes a ref so ⌘K can focus the input from the page level.
  inputRef?: React.RefObject<HTMLInputElement | null>;
}

export function SearchBox({ onSubmit, inputRef }: Props) {
  const [input, setInput] = useState("");
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1); // which card is keyboard-"pulled"

  // Only the settled value (250ms after the last keystroke) hits the backend.
  const debounced = useDebounce(input, 250);

  // Fetch suggestions whenever the debounced prefix changes.
  useEffect(() => {
    const prefix = debounced.trim();
    if (prefix === "") {
      setSuggestions([]);
      setOpen(false);
      setError(false);
      return;
    }
    const controller = new AbortController(); // cancel if a newer request supersedes us
    setLoading(true);
    setError(false);
    fetchSuggestions(prefix, controller.signal)
      .then((s) => {
        setSuggestions(s);
        setOpen(true);
        setActiveIndex(-1);
      })
      .catch((e) => {
        if (e.name !== "AbortError") setError(true);
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, [debounced]);

  function choose(query: string) {
    setInput(query);
    setOpen(false);
    onSubmit(query);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (!open || suggestions.length === 0) {
      if (e.key === "Enter" && input.trim()) choose(input.trim());
      return;
    }
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setActiveIndex((i) => (i + 1) % suggestions.length);
        break;
      case "ArrowUp":
        e.preventDefault();
        setActiveIndex((i) => (i - 1 + suggestions.length) % suggestions.length);
        break;
      case "Enter":
        e.preventDefault();
        choose(activeIndex >= 0 ? suggestions[activeIndex].query : input.trim());
        break;
      case "Escape":
        setOpen(false);
        break;
    }
  }

  // Close the catalog drawer when focus leaves the component.
  const boxRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    function onClickOutside(e: MouseEvent) {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onClickOutside);
    return () => document.removeEventListener("mousedown", onClickOutside);
  }, []);

  const prefix = debounced.trim();
  const showList = open && !loading && suggestions.length > 0;
  const showNoMatch = open && !loading && prefix !== "" && suggestions.length === 0;

  // Status strip text (mono, catalog voice).
  let status = "";
  if (loading) status = "CATALOG · FILING…";
  else if (error) status = "CATALOG · UNAVAILABLE";
  else if (showList) status = `CATALOG · ${suggestions.length} ${suggestions.length === 1 ? "CARD" : "CARDS"}`;

  return (
    <div ref={boxRef} className="relative w-full">
      {/* Input on a rule */}
      <div className="flex items-end gap-3">
        <span aria-hidden className="select-none pb-3 text-lg text-muted-ink">
          ⌕
        </span>
        <input
          ref={inputRef}
          className="flex-1 border-0 border-b-2 border-stamp bg-transparent px-0 py-3 text-base text-ink caret-blue outline-none transition-colors duration-200 placeholder:text-muted-ink/70 focus:border-blue"
          placeholder="Look something up…"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          onFocus={() => suggestions.length > 0 && setOpen(true)}
          aria-label="Search the catalog"
          role="combobox"
          aria-expanded={open}
          aria-controls="catalog-listbox"
          aria-autocomplete="list"
          aria-activedescendant={activeIndex >= 0 ? `card-${activeIndex}` : undefined}
          autoFocus
        />
        <button
          className="pb-3 font-mono text-[11px] uppercase tracking-[0.12em] text-blue transition-colors hover:text-ink disabled:text-muted-ink/50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue"
          onClick={() => input.trim() && choose(input.trim())}
          disabled={!input.trim()}
        >
          PULL ↵
        </button>
      </div>

      {/* Status strip (mono catalog voice), announced politely */}
      <div
        aria-live="polite"
        className={`mt-2 flex h-5 items-center font-mono text-[11px] uppercase tracking-[0.12em] ${
          error ? "text-stamp" : "text-muted-ink"
        }`}
      >
        {status}
      </div>

      {/* Loading skeleton: 3 index cards matching real geometry */}
      {loading && (
        <ul className="mt-2 w-full space-y-px" aria-hidden>
          {[0, 1, 2].map((i) => (
            <li key={i} className="grid h-16 grid-cols-[72px_1fr_auto] items-center bg-card px-4">
              <span className="font-mono text-xs text-muted-ink/50 nums">
                No. {String(i + 1).padStart(4, "0")}
              </span>
              <span className="h-4 w-2/3 animate-pulse rounded-sm bg-rule" />
              <span className="h-3 w-12 animate-pulse rounded-sm bg-rule" />
            </li>
          ))}
        </ul>
      )}

      {/* The catalog drawer */}
      {showList && (
        <ul id="catalog-listbox" role="listbox" className="mt-2 w-full space-y-px">
          {suggestions.map((s, i) => {
            const active = i === activeIndex;
            return (
              <li
                key={s.query}
                id={`card-${i}`}
                role="option"
                aria-selected={active}
                onMouseEnter={() => setActiveIndex(i)}
                onMouseDown={(e) => {
                  e.preventDefault(); // keep input focus; fire before blur
                  choose(s.query);
                }}
                style={{ animationDelay: `${i * 28}ms` }}
                className={`relative grid h-16 cursor-pointer grid-cols-[72px_1fr_auto] items-center bg-card px-4 transition-[transform,box-shadow] duration-150 ease-out [animation:drawer-slide_120ms_ease-out_both] ${
                  active ? "translate-x-1.5 shadow-[3px_3px_0_0_rgba(45,74,107,0.22)]" : ""
                }`}
              >
                {/* left filing bar (selection signal) */}
                <span
                  aria-hidden
                  className={`absolute left-0 top-0 h-full w-[3px] bg-blue transition-opacity duration-150 ${
                    active ? "opacity-100" : "opacity-0"
                  }`}
                />
                {/* filing number gutter */}
                <span className="font-mono text-xs tracking-wider text-muted-ink nums">
                  No. {String(i + 1).padStart(4, "0")}
                </span>
                {/* article title (the one serif moment) */}
                <span className="title-serif truncate pr-4 text-lg leading-snug text-ink" title={s.query}>
                  {s.query}
                </span>
                {/* times-pulled count */}
                <span className={`font-mono text-xs nums ${active ? "text-ink" : "text-muted-ink"}`}>
                  {s.count.toLocaleString()}
                  <span aria-hidden className="ml-1">⟲</span>
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {/* No match */}
      {showNoMatch && (
        <div className="mt-2 border-l-2 border-rule-strong bg-card px-4 py-3 text-sm text-muted-ink">
          No card filed under “{prefix}”. Try a broader term.
        </div>
      )}
    </div>
  );
}
