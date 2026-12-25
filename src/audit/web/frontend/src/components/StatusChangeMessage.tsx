import { StatusMessage } from "./ui";

/**
 * What a "Change status of all" button says beside itself: that the change is
 * under way, and of how many, then how many changed.
 *
 * One press can change 50,000 occurrences. That takes a second or two and is
 * all or nothing, so there is no "300 of 1,234" to show. It is said, not only
 * shown, as the other long actions do (ExportMenu): the button's "Changing…"
 * is a new name for the control that has focus, which a screen reader need not
 * read out, and it does not say how many (SC 4.1.3 Status Messages, Level AA;
 * WCAG technique ARIA22). Rejected: the rule or issue type in the message too.
 * It is on the card, and with it the message took a line of its own, which
 * moved the table under the reader for as long as the change took.
 *
 * It is in the page before there is anything to say. StatusMessage is heard
 * when its words change, not when it arrives with them, as it did on both
 * screens until 2026-12-24. One component for the two, so they say the same.
 */
export default function StatusChangeMessage({
  count,
  noun,
  changing,
  changed,
}: {
  /** How many the change under way is for. The button's own list can be
   *  another by now: a reader may choose another filter while it runs. */
  count: number;
  noun: "occurrence" | "image";
  changing: boolean;
  /** How many the last change changed; undefined before there is one. */
  changed: number | undefined;
}) {
  return (
    <StatusMessage as="span" className="text-xs text-fg-subtle has-[>:empty]:sr-only">
      {changing
        ? `Changing the status of ${count.toLocaleString()} ${noun}${count === 1 ? "" : "s"}…`
        : changed !== undefined && `Status changed for ${changed.toLocaleString()}`}
    </StatusMessage>
  );
}
