import type { ReactNode, Ref } from "react";
import type { ScopePreview } from "../../api/types";
import { cn } from "../../lib/cn";
import ScopeLine from "./ScopeLine";
import type { ScopePreviewState } from "./useScopePreview";

/**
 * The one field every scan needs, treated as the page's hero input.
 *
 * The label is the name and nothing else. The help text and any error are
 * *descriptions*, wired with `aria-describedby`, and an error also sets
 * `aria-invalid` so the field itself reports its state. The scope line ("Will
 * scan…") is not a description: it is a status, and it changes as the reader
 * types. As a description, each change made Orca read the whole help again at
 * every pause in typing, with the one new sentence last (heard 2026-12-08; the
 * developer agreed to this). Now the help is heard on reaching the box, and
 * only the new sentence after that (SC 4.1.3 Status Messages, Level AA).
 * The previous markup nested help and preview inside the `<label>`, which
 * made the accessible name a whole paragraph.
 *
 * `aria-invalid` is always written, "false" included. The box is type="url"
 * for the keyboard a phone shows, and the browser calls any address without
 * "https://" invalid, so a screen reader said "invalid entry" for
 * "example.edu", which the help asks for and Axcess accepts (heard with Orca,
 * 2026-12-08). Only Axcess's own check decides (SC 3.3.1 Error
 * Identification, Level A).
 *
 * No `required`: the browser's own bubble would fight the form's alert,
 * which is announced, focused and links back here.
 *
 * It is the first card of the form: label, box, then the help and the
 * scope line under the box, where the eye lands after typing.
 *
 * `children` come last in the card: "Site to start at", which appears only
 * when the address has wildcards and names no one site. It goes in this
 * card, not in "Pages to scan", because it completes the address: it is
 * read and typed right after the address and the scope line that asks for
 * it (SC 1.3.2 Meaningful Sequence, Level A; SC 2.4.3 Focus Order,
 * Level A; W3C COGA, "Making Content Usable": related content grouped).
 */
export default function UrlHero({
  id,
  label,
  help,
  placeholder,
  value,
  onChange,
  onBlur,
  preview,
  error,
  afterSignIn = false,
  autoFocus = false,
  inputRef,
  children,
}: {
  id: string;
  label: string;
  help: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  onBlur?: () => void;
  preview: { state: ScopePreviewState; data: ScopePreview | null };
  error?: string;
  afterSignIn?: boolean;
  autoFocus?: boolean;
  inputRef?: Ref<HTMLInputElement>;
  children?: ReactNode;
}) {
  const helpId = `${id}-help`;
  const scopeId = `${id}-scope`;
  const errorId = `${id}-error`;
  return (
    <div className="flex flex-col gap-2 rounded-xs border border-border bg-surface p-4 sm:p-5">
      <label htmlFor={id} className="text-sm font-semibold text-fg">
        {label}
      </label>
      <input
        ref={inputRef}
        id={id}
        type="url"
        inputMode="url"
        autoComplete="url"
        spellCheck={false}
        autoFocus={autoFocus}
        placeholder={placeholder}
        value={value}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? `${helpId} ${errorId}` : helpId}
        onChange={(event) => onChange(event.target.value)}
        onBlur={onBlur}
        className={cn(
          "min-h-[52px] rounded-xs border-2 bg-surface px-4 py-3 text-base text-fg focus:border-umich-blue focus:outline-none",
          error ? "border-sev-critical" : "border-border",
        )}
      />
      <p id={helpId} className="max-w-measure text-xs text-fg-muted">
        {help}
      </p>
      {error ? (
        <p id={errorId} className="text-sm font-semibold text-sev-critical">
          {error}
        </p>
      ) : (
        <ScopeLine id={scopeId} state={preview.state} data={preview.data} afterSignIn={afterSignIn} />
      )}
      {children}
    </div>
  );
}
