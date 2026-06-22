import { useEffect, useState } from "react";

/**
 * Returns a debounced copy of `value` that only updates after `delayMs` of no
 * changes. We type fast but only the *settled* value triggers a backend call,
 * which is how we satisfy "the UI should avoid unnecessary backend calls".
 *
 * Example: typing "iphone" fires ONE /suggest call (for "iphone") instead of
 * six (i, ip, iph, ...), because each keystroke resets the timer.
 */
export function useDebounce<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer); // cancel the pending update on each keystroke
  }, [value, delayMs]);

  return debounced;
}
