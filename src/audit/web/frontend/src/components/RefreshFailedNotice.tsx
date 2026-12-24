import { useLayoutEffect, useRef } from "react";
import { useRefreshFailed } from "../hooks/reportRefresh";
import { cn } from "../lib/cn";
import { FRAMED } from "../lib/framed";
import { StatusMessage } from "./ui";

/**
 * What a reader is told while the open report cannot be refreshed: what
 * happened, then what happens next (hooks/reportRefresh.ts). AppShell draws it,
 * once for all screens, and it goes away by itself when a try works.
 *
 * - It lies over the page's empty top edge, under the top bar, and takes no
 *   room of its own: what the reader looks at stays where it is when it comes or
 *   goes (one exception below). Rejected: a card above the page's content, which
 *   would push the page down, and which a reader further down would not see.
 * - It fits on one line at 320 px, also with the largest text from Settings,
 *   and is no taller there than that empty edge, so it covers no control. A
 *   panel of Compare reports has a narrower edge, so its line is less tall.
 *   Rejected: "Latest changes did not load", which took two lines and hid the
 *   names of the report's tabs.
 * - On a page that is scrolled it lies over the page. It takes no click, and it
 *   does not cover the control that has the focus: one that gets the focus is
 *   scrolled clear of it (scroll-padding-top in styles.css), and so is one that
 *   already has it when the notice comes, the one time that the page moves
 *   (SC 2.4.12 Focus Not Obscured (Enhanced), Level AAA).
 * - The live page in the page inspector is not tried again: that would open the
 *   site without being asked. So for that page it says only what failed.
 *   Rejected: saying nothing, which left an older page there as "Live page".
 * - Screen readers hear it once, politely, not at every try (SC 4.1.3 Status
 *   Messages, Level AA). Amber, as "Waiting for the connection" on a running
 *   scan's page, with the words carrying the meaning (SC 1.4.1 Use of Color,
 *   Level A). That one is about the scanned site, this one about Axcess.
 * - No "Try again" button: it would be a second way to do what happens by
 *   itself (W3C COGA, "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/, paraphrased: one way to do one thing).
 */
export default function RefreshFailedNotice() {
  const failed = useRefreshFailed();
  const notice = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const focused = document.activeElement;
    if (!failed || !notice.current || !focused?.matches(":not(body, main)")) return;
    const over = notice.current.getBoundingClientRect();
    const it = focused.getBoundingClientRect();
    if (it.top < over.bottom && it.bottom > over.top && it.left < over.right && it.right > over.left) {
      focused.scrollIntoView({ block: "nearest" });
    }
  }, [failed]);
  return (
    <StatusMessage
      ref={notice}
      id="refresh-failed"
      data-shown={failed || undefined}
      className={cn(
        "pointer-events-none fixed z-10 rounded-b-xs border border-t-0 border-edge bg-sev-major-bg px-2 py-px text-sm text-fg shadow-raised has-[>:empty]:sr-only sm:py-1",
        // A panel of Compare reports has no top bar.
        FRAMED ? "top-0 leading-4 sm:py-px" : "top-[72px]",
      )}
    >
      {failed === "report" && "Could not refresh. Trying again…"}
      {failed === "live page" && "Could not reload the live page."}
    </StatusMessage>
  );
}
