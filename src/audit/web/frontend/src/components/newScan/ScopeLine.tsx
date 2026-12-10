import { AlertOctagon, AlertTriangle, Check, Loader2 } from "lucide-react";
import type { ScopePreview } from "../../api/types";
import { PATTERN_COPY, SUMMARY } from "./copy";
import type { ScopePreviewState } from "./useScopePreview";
import { StatusMessage } from "../ui";

/**
 * What the crawler will actually do with the address, in a sentence.
 *
 * The old preview printed "Scope:" and a code chip with the host and path,
 * which told an expert what they already knew and told everyone else
 * nothing. This says it: "Will scan lsa.umich.edu/anthro/ and every page
 * under it." It is a status region, so a screen reader hears the answer as
 * it settles; idle shows where that answer will appear.
 */
export default function ScopeLine({
  id,
  state,
  data,
  afterSignIn = false,
}: {
  id: string;
  state: ScopePreviewState;
  data: ScopePreview | null;
  afterSignIn?: boolean;
}) {
  // Idle says where the answer will appear. It is there from the first
  // render, so the status region has nothing to announce until it changes.
  // Its inner line is a flex box like every other state's, though it has no
  // icon: when the first address changed it from an inline block to a flex
  // box, Chromium made a new object for it, and Orca said only "Will scan"
  // (heard in step 8, 2026-12-10; see StatusMessage). SC 4.1.3 Status
  // Messages (Level AA).
  if (state === "idle") {
    return (
      <StatusMessage id={id} className="text-sm font-semibold text-umich-blue" innerClassName="flex items-start gap-2">
        <span>{SUMMARY.siteEmpty}</span>
      </StatusMessage>
    );
  }

  if (state === "checking") {
    return (
      <StatusMessage id={id} className="text-sm text-fg-muted" innerClassName="flex items-start gap-2">
        <Loader2
          className="mt-0.5 h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none"
          aria-hidden
        />
        <span>Checking the address…</span>
      </StatusMessage>
    );
  }

  if (state === "error" || !data) {
    return (
      <StatusMessage id={id} className="text-sm text-sev-critical" innerClassName="flex items-start gap-2">
        <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        <span>{data?.error ?? "Axcess could not tell what to scan from this address. Check the address and try again."}</span>
      </StatusMessage>
    );
  }

  const tail = afterSignIn ? ", after you sign in." : ".";
  if (data.pattern) {
    // An address with wildcards: which sites, which pages, where it starts,
    // in that order, and the any-ending warning last. One status, said once
    // as it settles, so the warning is heard with the scope it is about
    // (SC 4.1.3 Status Messages, Level AA).
    const pages = data.whole_host || data.path_prefix === "/" ? "every page on" : `pages under ${data.path_prefix} on`;
    return (
      <StatusMessage id={id} className="text-sm text-fg" innerClassName="flex flex-col gap-2">
        <span className="flex items-start gap-2">
          <Check className="mt-0.5 h-4 w-4 shrink-0 text-umich-blue" aria-hidden />
          <span>
            <strong>Will scan</strong> {pages} every site that matches{" "}
            <span className="break-all font-semibold">{data.pattern}</span>
            {tail}{" "}
            {data.start_host ? PATTERN_COPY.startsAt(data.start_host) : PATTERN_COPY.startsBelow}
          </span>
        </span>
        {data.any_ending && (
          <span className="flex items-start gap-2 font-semibold">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-sev-major" aria-hidden />
            <span>{PATTERN_COPY.anyEnding}</span>
          </span>
        )}
      </StatusMessage>
    );
  }
  return (
    <StatusMessage id={id} className="text-sm text-fg" innerClassName="flex items-start gap-2">
      <Check className="mt-0.5 h-4 w-4 shrink-0 text-umich-blue" aria-hidden />
      <span>
        <strong>Will scan</strong>{" "}
        {data.whole_host ? (
          <>
            every page on <span className="break-all font-semibold">{data.host}</span>
            {tail}
          </>
        ) : (
          <>
            <span className="break-all font-semibold">
              {data.host}
              {data.path_prefix}
            </span>{" "}
            and every page under it{tail}
            {data.auto_slash_added && (
              <span className="text-fg-muted">
                {" "}
                Axcess added a slash (/) at the end, so nearby sections of the site are not included by mistake.
              </span>
            )}
          </>
        )}
      </span>
    </StatusMessage>
  );
}
