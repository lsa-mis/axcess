import { useEffect, useState } from "react";
import { withScheme } from "../../lib/webAddress";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { ScopePreview } from "../../api/types";

export type ScopePreviewState = "idle" | "checking" | "ok" | "error";

/**
 * The server's answer, with the two texts it is about. They can be the texts
 * before the last change: the check waits for a pause, and the answer before
 * stays on screen meanwhile.
 */
export interface ScopeAnswer extends ScopePreview {
  about: { url: string; startAt: string };
}

/**
 * The scope the crawler will actually use for a URL, as the user types it.
 *
 * Debounced at 400 ms: the old 250 ms fired mid-word on any real address,
 * and every fire is a request plus a live-region update. The previous
 * answer stays on screen while the next one loads, so the line never
 * flickers empty between keystrokes; `state` moves to "checking" only for
 * a URL the cache has not seen.
 */
export function useScopePreview(
  url: string,
  wholeHost: boolean,
  scope: string = "public",
  startAt: string = "",
): { state: ScopePreviewState; data: ScopeAnswer | null } {
  const [debounced, setDebounced] = useState(url);
  // Start at (for an address with wildcards) is checked by the same
  // request, after the same pause, so its message does not flicker either.
  const [debouncedStart, setDebouncedStart] = useState(startAt);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebounced(url);
      setDebouncedStart(startAt);
    }, 400);
    return () => window.clearTimeout(timer);
  }, [url, startAt]);

  const trimmed = debounced.trim();
  const start = debouncedStart.trim();
  const query = useQuery({
    queryKey: ["scope-preview", trimmed, wholeHost, scope, start],
    queryFn: async (): Promise<ScopeAnswer> => {
      // The completed address (lib/webAddress.ts), as the scan will use it.
      const address = withScheme(trimmed);
      const answer = await api.scopePreview(address, wholeHost, start);
      return { ...answer, about: { url: address, startAt: start } };
    },
    enabled: Boolean(trimmed),
    placeholderData: keepPreviousData,
    retry: false,
  });

  if (!url.trim()) return { state: "idle", data: null };
  if (query.isPending || (query.isPlaceholderData && query.isFetching) || trimmed !== url.trim()) {
    return { state: "checking", data: query.data ?? null };
  }
  if (query.isError) return { state: "error", data: null };
  if (query.data?.error) return { state: "error", data: query.data };
  return { state: "ok", data: query.data ?? null };
}
