import { useEffect, useId, useRef } from "react";
import { AlertOctagon } from "lucide-react";
import { ERRORS } from "./copy";
import type { FieldError, FieldKey } from "./scanPolicy";

/**
 * The one place a failed submit is reported.
 *
 * It takes focus after each failed submit, and each line is a link that
 * moves focus to the control at fault, so a keyboard or screen-reader user who
 * pressed Start at the bottom of a long form is told what happened and taken
 * there. The public form used to render a card with neither, and to *disable*
 * the button instead, which explains nothing.
 *
 * A named group, not `role="alert"`: as both focused and live, it was read
 * twice (heard with Orca, 2026-12-08; the developer asked for once). Its
 * name is its first two lines: what happened and what to do. The problems are
 * not its description as well, because they were then read twice. The next
 * Tab reaches the first of them, in a list that says how many there are.
 *
 * Focus follows the submit (`attempt`), not the list. The list gets shorter as
 * the reader puts things right, and moving focus then would take them out of
 * the box they are typing in (SC 3.2.2 On Input, Level A). A second submit
 * with the same problems is still a new event.
 */
export default function FormErrorAlert({
  errors,
  attempt,
  fieldIds,
}: {
  errors: FieldError[];
  /** How many submits have failed. */
  attempt: number;
  /** The DOM id of each field an error can name, for the alert's links. */
  fieldIds: Partial<Record<FieldKey, string>>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (attempt) ref.current?.focus();
  }, [attempt]);

  if (errors.length === 0) return null;

  const focusField = (field: FieldKey) => {
    const id = fieldIds[field];
    const element = id ? document.getElementById(id) : null;
    element?.focus();
    element?.scrollIntoView({ block: "center" });
  };

  return (
    <div
      ref={ref}
      role="group"
      aria-labelledby={`${id}-title ${id}-lead`}
      tabIndex={-1}
      className="flex items-start gap-3 rounded-xs border border-sev-critical/50 bg-sev-critical-bg p-4 text-sm text-fg focus:outline-none focus-visible:shadow-focus"
    >
      <AlertOctagon className="mt-0.5 h-5 w-5 shrink-0 text-sev-critical" aria-hidden />
      <div className="min-w-0">
        <p id={`${id}-title`} className="font-semibold text-sev-critical">{ERRORS.title}</p>
        <p id={`${id}-lead`} className="mt-1 text-fg-muted">{ERRORS.lead}</p>
        <ul className="mt-2 flex flex-col gap-1">
          {errors.map((error) => (
            <li key={`${error.field}:${error.message}`}>
              {fieldIds[error.field] ? (
                <a
                  href={`#${fieldIds[error.field]}`}
                  onClick={(event) => {
                    event.preventDefault();
                    focusField(error.field);
                  }}
                  className="report-link inline-flex min-h-target items-center font-semibold"
                >
                  {error.message}
                </a>
              ) : (
                <span className="inline-flex min-h-target items-center">{error.message}</span>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
