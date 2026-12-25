import { useSyncExternalStore } from "react";
import type { QueryClient } from "@tanstack/react-query";
import type { FindingStatus } from "./api/types";

/**
 * What shows an occurrence's status, its answer in the page inspector, or a
 * count of either, by the first part of its query's key.
 */
const SHOWS_DECISIONS = [
  "a11y-by-rule",
  "a11y-drill",
  "a11y-rollup",
  "confirmed-problems", // what the page inspector offers for "a repeat of"
  "export-options", // how large each file is, which follows from the answers
  "finding",
  "findings",
  "grouped-findings",
  "issue-detail",
  "issues",
];

/**
 * After a person sets a status or an answer, load again whatever shows either.
 *
 * "Not a problem" is both (``src/audit/occurrence_reviews.py``), so a screen
 * left alone could show the old one for as long as its data counts as fresh
 * (main.tsx). What is on screen loads now, the rest when it is next opened.
 *
 * A page's evidence always waits until then: the inspector draws its
 * highlights again when that data changes, which would move the saved page
 * under the reader.
 */
export function decisionsChanged(queryClient: QueryClient): void {
  unsavedReasons.clear();
  for (const name of SHOWS_DECISIONS) void queryClient.invalidateQueries({ queryKey: [name] });
  void queryClient.invalidateQueries({ queryKey: ["page-evidence"], refetchType: "none" });
}

export const RATIONALE_REQUIRED_STATUSES = new Set<FindingStatus>([
  "in_progress",
  "remediated",
  "accepted_risk",
  "false_positive",
]);

/** The most a reason can hold: the server refuses a longer one
 *  (``MAX_STATUS_RATIONALE_LENGTH`` in ``audit/db/repo.py``). */
export const MAX_RATIONALE_LENGTH = 2000;

/** A status that waits for the reason it needs. */
export interface StatusQuestion {
  status: FindingStatus;
  /** What gets the status, as a sentence says it: "occurrence #7". */
  subject: string;
  /** This change on this screen, to find what was typed for it before. */
  id: string;
}

/**
 * What was typed for changes that are not saved, by the question's id, so
 * that the same question opens with it again (StatusReasonDialog says why).
 * ``decisionsChanged`` empties it after any save. Only in memory, never in
 * the browser's storage: nothing typed is left for the next person.
 */
export const unsavedReasons = new Map<string, string>();

let question: StatusQuestion | null = null;
let giveAnswer: (reason: string | null) => void = () => undefined;
const listeners = new Set<() => void>();

function show(next: StatusQuestion | null): void {
  question = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The question to ask now, if any. Only StatusReasonDialog asks it. */
export function useStatusQuestion(): StatusQuestion | null {
  return useSyncExternalStore(subscribe, () => question);
}

/** Close the question, with the reason, or with null to change nothing. */
export function answerStatusQuestion(reason: string | null): void {
  if (!question) return;
  show(null);
  giveAnswer(reason);
}

/**
 * Ask for the reason a status needs, before it is saved.
 *
 * Gives the reason, "" for a status that needs none, or null when the person
 * cancels or leaves the screen: then the caller saves nothing, and its menu
 * shows the saved status. The caller first clears what it said about the
 * change before (``mutation.reset()``), or after Cancel "Status changed for
 * 4" would read as this change's (SC 4.1.3 Status Messages, Level AA).
 *
 * ``ids`` are the occurrences or images that would change. What was typed is
 * kept for exactly those: two groups can have the same subject, such as the
 * failures of a rule and what it could not decide, with 4 occurrences each.
 *
 * Until 2026-12-23 it was ``window.prompt``. Electron has no ``prompt()``, the
 * call throws, so in the desktop app these four statuses were never saved,
 * and nothing said so. ESLint refuses ``prompt`` now (eslint.config.js).
 */
export async function requestStatusRationale(
  status: FindingStatus,
  subject: string,
  ids: number[],
): Promise<string | null> {
  if (!RATIONALE_REQUIRED_STATUSES.has(status)) return "";
  const asked = document.activeElement;
  // After the key or press that chose the status is done. Tab chooses an
  // option of `Select` and then moves focus on: on from the dialog's text
  // box, when the dialog is open by then.
  await new Promise((resolve) => setTimeout(resolve));
  // One at a time: the question on screen keeps its place and its words.
  if (question) return null;
  // The dialog gives focus back to what had it, which after Tab is the
  // control after the one that asked (SC 2.4.3 Focus Order, Level A).
  if (asked instanceof HTMLElement && asked !== document.activeElement) asked.focus();
  return new Promise((resolve) => {
    giveAnswer = resolve;
    show({ status, subject, id: `${window.location.pathname} ${status} ${ids.join()}` });
  });
}
