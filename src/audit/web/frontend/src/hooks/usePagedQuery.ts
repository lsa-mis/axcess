import { useCallback, useEffect, useId } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { useTablePageSize } from "./usePreferences";

/**
 * One page of a table's rows, for a table the server pages because a report can
 * have too many rows to send at once: the query, and `pagination` for
 * `PagedTable`. A table with all its rows in the browser uses `usePagedRows`
 * (components/TablePagination.tsx).
 *
 * The page lives in the URL (`?page=`), so Back, reload and a shared link all
 * land on the same page. A screen that changes the filter or the sort takes
 * `page` out of the URL in the same step: other rows start at their first page.
 *
 * `list` is the first part of the query's key and says which list this is;
 * `view` is how it is filtered and sorted. While another page or view of the
 * same list loads, the old rows stay on screen and the pager waits, so the
 * table does not collapse and jump on every page turn.
 */
export function usePagedQuery<T>({
  list,
  view,
  load,
  total: count,
  enabled,
}: {
  list: readonly unknown[];
  view: readonly unknown[];
  load: (limit: number, offset: number) => Promise<T>;
  /**
   * How many rows this view has in all. While they load, `answer` is still the
   * one for the view before: read this view's total from it where that differs,
   * so that no wrong number is shown or said.
   */
  total: (answer: T) => number;
  enabled: boolean;
}) {
  const [params, setParams] = useSearchParams();
  const pageSize = useTablePageSize();
  const pagerId = `pager-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const asked = Math.floor(Number(params.get("page") ?? "1"));
  const page = Number.isSafeInteger(asked) && asked >= 1 ? asked : 1;
  const offset = (page - 1) * pageSize;

  const query = useQuery<T>({
    queryKey: [...list, ...view, pageSize, offset],
    queryFn: () => load(pageSize, offset),
    placeholderData: (previous, last) =>
      list.every((part, index) => part === last?.queryKey[index]) ? keepPreviousData(previous) : undefined,
    enabled,
  });

  const total = query.data === undefined ? 0 : count(query.data);
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const setPage = useCallback(
    (next: number) =>
      setParams(
        (current) => {
          const updated = new URLSearchParams(current);
          if (next <= 1) updated.delete("page");
          else updated.set("page", String(next));
          return updated;
        },
        { replace: true },
      ),
    [setParams],
  );
  // A page past the end (a larger Rows per page setting, an old link, rows that
  // a new status took out of the list) shows the last page, as usePagedRows does.
  const pastTheEnd = query.data !== undefined && !query.isPlaceholderData && page > pages;
  useEffect(() => {
    if (pastTheEnd) setPage(pages);
  }, [pastTheEnd, pages, setPage]);

  return {
    query,
    pagination: {
      page: Math.min(page, pages),
      pages,
      total,
      setPage,
      pageSize,
      pagerId,
      disabled: query.isPlaceholderData,
    },
  };
}
