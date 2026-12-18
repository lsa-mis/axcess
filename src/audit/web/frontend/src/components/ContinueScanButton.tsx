import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { api } from "../api/client";
import type { ContinueScanSignIn } from "../api/types";
import { useModalDialog } from "../hooks/useModalDialog";
import TextField from "./newScan/TextField";
import { Button } from "./ui";

/**
 * "Continue scan": carries on a report that is not finished, in place of
 * "Scan again" (the developer's decision, 2026-11-20).
 *
 * - What it is for. A scan cut off when Axcess closed keeps the addresses
 *   it had still to visit (audit/web/continuing.py). Until 2026-11-20,
 *   "Scan again" quietly continued such a report instead of making a new
 *   one, so the reader asked for a new report and got an old one back. Now
 *   continuing is its own action with its own name, and "Scan again"
 *   always makes a new report. Where the latest report is not finished,
 *   this replaces "Scan again", so the row offers one way forward that
 *   says what it will do (W3C COGA, "Making Content Usable",
 *   https://www.w3.org/TR/coga-usable/: one way to do one thing, clear
 *   words). A new report of the site is still one step away on New scan.
 * - A button, not a link: it acts here, as Delete does, instead of opening
 *   a form. It continues the report with the settings it started with, so
 *   there is nothing to choose. Starting a crawl of a real site still must
 *   not follow from one stray click (the rule ScanAgainLink records), so
 *   it asks first, naming the report and the site, as Delete does.
 *   window.confirm is used directly rather than confirmDestructive: that
 *   one follows the preference for confirming deletions, which is not this.
 * - A report whose start address had a user name and password
 *   (`signInNeeded`). Axcess does not keep them after a scan (review M5,
 *   2026-12-04), so continuing needs them again. For that report the
 *   button opens a modal dialog in place of the confirm: the same question,
 *   plus a User name and a Password field (the developer chose this,
 *   2026-12-04). Rejected: the fields inside the table row, which are
 *   cramped at 320 px and push the row apart (SC 1.4.10 Reflow, Level AA);
 *   and sending the person to Scan again, which drops Continue scan for
 *   these reports. A native `<dialog>` opened with showModal()
 *   (useModalDialog, as ShortcutsDialog): the browser traps focus, makes
 *   the page behind inert, closes it on Escape and returns focus to this
 *   button (WAI-ARIA APG Dialog (Modal) pattern,
 *   https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/). The two
 *   sentences above the fields are the dialog's description: focus opens on
 *   the first field, after them, and Orca said only "User name, entry", not
 *   whose user name or why (heard 2026-12-08). A real
 *   `<form>`, so Enter in a field sends it. The fields name their purpose
 *   for password managers (TextField's autoComplete; SC 1.3.5 and SC 3.3.8,
 *   Level AA). The password is held only while the dialog is open and is
 *   cleared when it closes, sent or not. The server's refusal shows inside
 *   the dialog, beside the fields it is about (SC 3.3.1 Error
 *   Identification, Level A).
 * - Quiet look, like the links beside it: no border, the link colour, and
 *   no underline, which in this table marks a link (a button that looked
 *   like a link would promise to go somewhere). Real text in the name: the
 *   visible words first, then screen-reader-only words naming the report
 *   and site (technique C7; SC 2.5.3 Label in Name, Level A). No
 *   `aria-label`.
 * - An error shows as text beside it, with role="alert", as Delete's does
 *   (SC 3.3.1 Error Identification, Level A).
 */
/**
 * The button's own classes over the ghost look, shared with the Reports
 * table's sizing rows (routes/Scans.tsx, SizerRows), whose stand-in must be
 * as wide as the button.
 */
export const CONTINUE_SCAN_CLASS = "whitespace-nowrap px-1 text-umich-blue";

export default function ContinueScanButton({
  scanId,
  site,
  signInNeeded = false,
}: {
  scanId: number;
  site: string;
  signInNeeded?: boolean;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [userName, setUserName] = useState("");
  const [password, setPassword] = useState("");
  const closeDialog = () => {
    setDialogOpen(false);
    setUserName("");
    setPassword("");
    setError(null);
  };
  const dialogRef = useModalDialog(dialogOpen, closeDialog);
  const mutation = useMutation({
    mutationFn: (signIn?: ContinueScanSignIn) => api.continueScan(scanId, signIn),
    onSuccess: async () => {
      closeDialog();
      await queryClient.invalidateQueries({ queryKey: ["scans"] });
      await queryClient.invalidateQueries({ queryKey: ["scan", scanId] });
      navigate(`/scans/${scanId}`);
    },
    onError: (err: unknown) => setError(err instanceof Error ? err.message : String(err)),
  });
  const question =
    "Axcess visits the pages this report had not reached yet, with the " +
    "settings it started with, and adds them to the same report.";
  const titleId = `continue-scan-${scanId}-title`;
  const whyId = `continue-scan-${scanId}-why`;
  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    mutation.mutate({ user_name: userName, password });
  };
  return (
    <>
      <Button
        variant="ghost"
        busy={mutation.isPending}
        className={CONTINUE_SCAN_CLASS}
        onClick={() => {
          setError(null);
          if (signInNeeded) {
            setDialogOpen(true);
            return;
          }
          const ok = window.confirm(`Continue report #${scanId} (${site})?\n\n` + question);
          if (ok) mutation.mutate(undefined);
        }}
      >
        <Play className="h-4 w-4 shrink-0" aria-hidden />
        {mutation.isPending ? "Continuing…" : "Continue scan"}
        <span className="sr-only">: report #{scanId}, {site}</span>
      </Button>
      {error && !dialogOpen && (
        <span className="ml-2 text-xs text-sev-critical" role="alert">
          {error}
        </span>
      )}
      {signInNeeded && (
        <dialog
          ref={dialogRef}
          aria-labelledby={titleId}
          aria-describedby={whyId}
          // whitespace-normal: the dialog is rendered inside the table's
          // Actions cell, whose no-wrap would otherwise cut its text off.
          className="w-[min(92vw,32rem)] whitespace-normal rounded-xs border border-edge bg-surface-raised p-0 text-fg shadow-raised backdrop:bg-scrim"
        >
          <form onSubmit={onSubmit} className="flex flex-col gap-4 px-5 py-4 text-left">
            <h2 id={titleId} className="section-title">
              Continue report #{scanId} ({site})?
            </h2>
            <div id={whyId} className="flex flex-col gap-4 text-sm">
              <p>{question}</p>
              <p>
                This report&rsquo;s start address had a user name and password. Axcess does not keep
                them after a scan, so enter them again. They are used for this scan only, sent only to
                this site, and not saved.
              </p>
            </div>
            <TextField
              label="User name"
              value={userName}
              onChange={setUserName}
              autoComplete="username"
            />
            <TextField
              label="Password"
              type="password"
              value={password}
              onChange={setPassword}
              autoComplete="current-password"
            />
            {error && (
              <p className="text-sm font-semibold text-sev-critical" role="alert">
                {error}
              </p>
            )}
            <div className="flex flex-wrap justify-end gap-2">
              <Button type="button" variant="secondary" onClick={closeDialog}>
                Cancel continuing
              </Button>
              <Button type="submit" variant="primary" busy={mutation.isPending}>
                {mutation.isPending ? "Continuing…" : "Continue scan"}
              </Button>
            </div>
          </form>
        </dialog>
      )}
    </>
  );
}
