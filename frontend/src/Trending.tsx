import { type Suggestion } from "./api";

interface Props {
  items: Suggestion[];
  onPick: (query: string) => void;
}

// Trending searches, styled as the resting catalog. Data comes from GET /trending
// (recency-aware). Titles here stay in Inter — the serif moment is reserved for
// result cards; trending is administrative scanning.
export function Trending({ items, onPick }: Props) {
  return (
    <div>
      {/* Labelled divider header */}
      <div className="flex items-center gap-3">
        <span className="font-mono text-[11px] uppercase tracking-[0.12em] text-muted-ink">
          Trending searches
        </span>
        <span className="h-px flex-1 bg-rule" />
        <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-muted-ink">
          [ Most Pulled ]
        </span>
      </div>

      {items.length === 0 ? (
        <p className="mt-3 text-sm text-muted-ink">Nothing in the catalog yet.</p>
      ) : (
        <ol className="mt-2">
          {items.map((t, i) => (
            <li key={t.query}>
              <button
                onClick={() => onPick(t.query)}
                title={t.query}
                className="grid h-8 w-full grid-cols-[40px_1fr_auto] items-center text-left transition-colors hover:bg-card focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue"
              >
                <span className="font-mono text-xs text-muted-ink nums">
                  {String(i + 1).padStart(2, "0")}
                </span>
                <span className="truncate pr-4 text-sm text-ink">{t.query}</span>
                <span className="font-mono text-xs text-muted-ink nums">
                  {t.count.toLocaleString()}
                  <span aria-hidden className="ml-1">⟲</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
