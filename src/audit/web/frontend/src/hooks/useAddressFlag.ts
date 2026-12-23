import { useCallback } from "react";
import { useSearchParams } from "react-router";
import { liveSearchParams } from "../lib/liveSearchParams";

/**
 * One on-or-off part of what a screen shows, kept in its address as
 * `?name=value` (`?guidance=open`, `?updates=paused`) instead of in component
 * state, so that `axcess open`, a shared link, reload and Back show the
 * screen as it was (plan step 11, docs/internal/command-line-and-agents-plan.md:
 * "Any state needs each screen to keep its visible state in its address").
 *
 * Off is the bare address: the parameter is removed, not set to a second
 * word, so the address a screen opens at stays as short as it was.
 *
 * The change replaces the history entry, as every view parameter does
 * (Documents' and Issues' filters): Back leaves the screen rather than
 * stepping through each dialog that was opened and closed on it. It builds
 * from the live address (liveSearchParams), so a change made while a search
 * box's update is pending keeps both.
 *
 * Why a hook and not one more copy of `setParams` in each route: the same
 * job on three screens (Issue detail, Image detail, Report summary) done
 * one way, the repo's rule against copies (AGENTS.md, "Remove or reuse
 * code before you add it").
 */
export function useAddressFlag(name: string, value: string): [boolean, (on: boolean) => void] {
  const [params, setParams] = useSearchParams();
  const on = params.get(name) === value;
  const set = useCallback(
    (next: boolean) => {
      setParams(
        () => {
          const address = liveSearchParams();
          if (next) address.set(name, value);
          else address.delete(name);
          return address;
        },
        { replace: true },
      );
    },
    [name, value, setParams],
  );
  return [on, set];
}
