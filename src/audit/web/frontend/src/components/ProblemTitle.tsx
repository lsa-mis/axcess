import { useEffect, useId, useRef } from "react";
import { cn } from "../lib/cn";
import { MAX_TITLE } from "../lib/repeatGroups";

/**
 * The title of a confirmed problem, for the LSA audit report and for the list
 * of problems in Manual review. It stands where the last answer was said
 * (ElementReview), so the answers above it do not move.
 *
 * It saves by itself, like the issue notes beside it, so the two work the same
 * way (SC 3.2.4 Consistent Identification, Level AA); there is no Save or
 * Cancel to choose between. Enter and Escape both close it and keep what was
 * typed: nothing a person wrote is lost by the key they are used to. Emptied,
 * the element's own words stand in again, and they show in the field as its
 * placeholder.
 *
 * A text field, not text that turns into one when pressed: "Change title" says
 * what it does (docs/plain-language.md, rule 8), and this has a label of its
 * own (SC 3.3.2 Labels or Instructions, Level A).
 */
export default function ProblemTitle({
  text,
  words,
  failure,
  onType,
  onDone,
}: {
  /** The title so far; the element's own words when it has none yet. */
  text: string;
  words: string;
  /** Why the last try did not store it. */
  failure?: string;
  onType: (text: string) => void;
  /** Close it. ``back``: by key, so focus goes back to "Change title". */
  onDone: (back: boolean) => void;
}) {
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    field.current?.focus({ preventScroll: true });
    field.current?.select();
  }, []);
  return (
    <div>
      <label htmlFor={id} className="block min-h-[1.25rem] font-semibold">
        Title for the report
      </label>
      {/* Room for the field's focus ring under the label. */}
      <div className="mt-3 flex min-h-[1.75rem] flex-wrap items-center gap-x-3 gap-y-4">
        <input
          ref={field}
          id={id}
          type="text"
          value={text}
          placeholder={words}
          maxLength={MAX_TITLE}
          autoComplete="off"
          aria-describedby={`${id}-hint`}
          onChange={(event) => onType(event.target.value)}
          // Not when only the window lost focus: the field still has it.
          onBlur={(event) => event.currentTarget !== document.activeElement && onDone(false)}
          onKeyDown={(event) => {
            if ((event.key !== "Enter" && event.key !== "Escape") || event.nativeEvent.isComposing) return;
            event.preventDefault();
            onDone(true);
          }}
          className="field -my-2 min-w-0 flex-[1_1_11rem] border-fg-subtle"
        />
        <p id={`${id}-hint`} className={cn(failure ? "font-semibold text-sev-critical" : "text-fg-muted")}>
          {failure ? `Axcess could not save the title. ${failure}` : "It saves by itself."}
        </p>
      </div>
    </div>
  );
}
