import { Button } from "../ui";

/** The note under Start in the summary rail, which is Start's description. */
export const SUBMIT_NOTE_ID = "scan-submit-note";

/** The sentence over Start while another scan runs or waits. */
export const SUBMIT_WAIT_ID = "scan-submit-wait";

/**
 * Start, pinned at the foot of the summary rail beside the form
 * (`ScanForm`'s `actions`), and after the form on a narrow screen, where the
 * rail follows it.
 *
 * Why there. They were at the top right of the page, beside the title,
 * where the rest of the app puts a page's action. But the rest of the app's
 * actions (Export report) act on a page as it is; this one submits a form,
 * and once the reader scrolled down through the settings it was gone. At the
 * top, keyboard order also reached Start before any field. At the foot of
 * the rail:
 * - It is always in view on a wide screen: the rail is sticky, only the
 *   summary inside it scrolls, and its footer is pinned
 *   (`ScanSummaryCard`).
 * - Keyboard and reading order are the form, then the summary of what it
 *   will do, then Start (WCAG 2.2 SC 2.4.3 Focus Order, Level A), so a
 *   reader confirms before starting.
 * - It covers nothing a keyboard reaches: the pinned footer sits over the
 *   summary text only, which holds no controls (SC 2.4.11 Focus Not
 *   Obscured (Minimum), Level AA). A bar fixed to the bottom of the window
 *   was rejected for that reason: it would sit over form fields as they
 *   take focus.
 * - There is one Start, not one at the top and one here: two controls for
 *   one action make a reader wonder how they differ (W3C COGA, "Making
 *   Content Usable", https://www.w3.org/TR/coga-usable/).
 * - No Cancel beside it. It only went to Reports, which the sidebar's
 *   Reports link and the browser's Back already do, and nothing exists to
 *   cancel before Start; a third way out is a duplicate control for one
 *   function (COGA, as above), and next to Start a slip lost every entry.
 *   The waiting sign-in card keeps its own "Cancel sign-in", which does
 *   something nothing else does: it closes the window and forgets the
 *   sign-in.
 *
 * Start keeps `form`, naming the form it submits, though it now sits inside
 * it: Enter in a field still submits, as the form's default button.
 *
 * Start is never disabled: a disabled button cannot say why, so pressing it
 * runs validation and the alert at the top of the form explains. While a
 * request is in flight it is `aria-disabled`, which keeps focus where it is
 * and still announces the state. The note in the rail (what happens after
 * Start) is its description.
 *
 * While another scan runs or waits (2026-12-19), a public scan waits in
 * line instead of being refused (audit/web/scan_queue.py), and a sentence
 * over Start says so before it is pressed: which scan runs, that this one
 * will wait and start by itself, and what quitting Axcess does to it (kept
 * and started when Axcess opens again, since 2026-12-22; forgotten when
 * its start address has a password, which Axcess never saves); or, for a
 * scan that uses a sign-in, that it does not wait (`startWaitNote`). It is Start's first description, so a screen reader
 * hears it with the button (SC 3.3.2 Labels or Instructions, Level A).
 * Start keeps its name: the server decides when it is pressed, and a scan
 * that ends meanwhile makes a label such as "Add to the line" wrong,
 * while "Start scan" is true either way, now or by itself later. No live
 * region: the sentence follows another scan, not anything the reader did,
 * and is heard when they reach Start.
 */
export default function SubmitBar({
  form,
  label,
  pendingLabel,
  pending,
  hasNote,
  waitNote,
}: {
  form: string;
  label: string;
  pendingLabel: string;
  pending: boolean;
  hasNote: boolean;
  /** While another scan runs or waits: what Start does now. */
  waitNote?: string | null;
}) {
  const describedBy = [waitNote ? SUBMIT_WAIT_ID : null, hasNote ? SUBMIT_NOTE_ID : null].filter(Boolean).join(" ");
  return (
    <div className="flex flex-col gap-2">
      {waitNote && (
        <p id={SUBMIT_WAIT_ID} className="text-sm text-fg">
          {waitNote}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="submit"
          form={form}
          variant="primary"
          aria-disabled={pending || undefined}
          aria-describedby={describedBy || undefined}
          onClick={(event) => {
            if (pending) event.preventDefault();
          }}
        >
          {pending ? pendingLabel : label}
        </Button>
      </div>
    </div>
  );
}
