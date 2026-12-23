import type { ReactNode } from "react";
import { Check } from "lucide-react";
import { CHECKED_LINE, CURRENT_LINE, FLAGGED_LINE, RING } from "../lib/markLook";

/**
 * What the outlines in the saved copy mean, in the "?" beside Hide highlights
 * (routes/Inspector.tsx). ``lib/markLook.ts`` says why they look as they do.
 *
 * A picture of each beside its words: the reader matches what they see on the
 * page with what they see here, and the words say it for everyone else (W3C
 * COGA, "Making Content Usable", https://www.w3.org/TR/coga-usable/,
 * paraphrased: use symbols that help the reader, together with text). The
 * pictures are hidden from screen readers and drawn on white, like most pages,
 * also in the dark theme.
 *
 * It never describes what is not there: a single element that gets no box, or
 * a page whose elements a person cannot review.
 */
export default function HighlightKey({
  what,
  count,
  where,
  drawn,
  checked,
  reviewable,
}: {
  /** What is marked: "flagged element", or the links to one document. */
  what: { one: string; many: string };
  /** How many are in the copy on screen. */
  count: number;
  /** "on this page", or "in this page state". */
  where: string;
  /** The one element there is has a box. */
  drawn: boolean;
  /** It has an answer in Manual review. */
  checked: boolean;
  /** Manual review can say what each one is. */
  reviewable: boolean;
}) {
  if (count === 1) {
    if (!drawn) return <p>The {what.one} is not highlighted.</p>;
    return (
      <p>
        {checked
          ? `A green box with a check mark marks the ${what.one}: it is checked.`
          : `A blue box with a yellow ring marks the ${what.one}.`}
        {reviewable && " Press it to review it."}
      </p>
    );
  }
  if (!reviewable) {
    return (
      <p>
        Dashed red outlines mark the {count} {what.many} {where}. The one you are on has a numbered blue box with a
        yellow ring, and the rest of the page is dimmed. Press an outline to go to it.
      </p>
    );
  }
  return (
    <>
      <p>
        Outlines mark the {count} {what.many} {where}. Press one to review that element.
      </p>
      <ul className="mt-3 space-y-3">
        <Look line={`2px dashed ${FLAGGED_LINE}`}>Not checked yet</Look>
        <Look line={`2px solid ${CHECKED_LINE}`} check>
          Checked
        </Look>
        <Look line={`3px solid ${CURRENT_LINE}`} ring>
          The one you are on. It has a number, and the rest of the page is dimmed.
        </Look>
        <Look line={`2px dashed ${FLAGGED_LINE}`} ring>
          Goes with the one you are on: the same problem, or what a “yes” will include. It shows while Manual review is
          open.
        </Look>
      </ul>
    </>
  );
}

function Look({
  line,
  ring = false,
  check = false,
  children,
}: {
  line: string;
  ring?: boolean;
  check?: boolean;
  children: ReactNode;
}) {
  return (
    <li className="flex items-start gap-4">
      <span
        aria-hidden
        className="relative ml-1 mt-0.5 h-5 w-9 shrink-0 bg-white [forced-color-adjust:none]"
        style={{
          outline: line,
          outlineOffset: "-2px",
          boxShadow: ring ? `0 0 0 3px ${RING}, 0 0 0 4px ${CURRENT_LINE}` : undefined,
        }}
      >
        {check && (
          <span
            className="absolute -right-2 -top-2 flex h-4 w-4 items-center justify-center rounded-full text-white ring-1 ring-white"
            style={{ backgroundColor: CHECKED_LINE }}
          >
            <Check className="h-3 w-3" strokeWidth={3} />
          </span>
        )}
      </span>
      <span className="min-w-0">{children}</span>
    </li>
  );
}
