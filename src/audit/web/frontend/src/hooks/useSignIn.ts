import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import type { LocalSignInStatus, NewScanPayload, SignInGoogleStep } from "../api/types";

/** Why a sign-in ended: the server's word for it, or "gone" when the server no longer knows it. */
export type SignInEnd = "cancelled" | "expired" | "failed" | "gone";

const ENDED = new Set<LocalSignInStatus>(["cancelled", "expired", "failed"]);

/** What the server says of a sign-in for a site, and of one for Google. */
interface SignInState {
  status: LocalSignInStatus;
  keep_minutes: number;
  settings: NewScanPayload | null;
  /** The Google window of a sign-in for a site. One for Google has no second window. */
  google?: SignInGoogleStep | null;
}

/**
 * A sign-in that waits for its person, as both sign-in cards follow it
 * (LocalSignInCard, GoogleSignInCard): its state every second, the start of its
 * scan, its cancel, and, once, how it ended.
 *
 * From the press on "start scan" the sign-in belongs to its scan, and the card
 * asks for it no more. The server forgets a sign-in as soon as its scan has it,
 * so "not found" is no end then: the start's own answer says how it went. Only
 * a start that the server refused goes back to waiting, and then a sign-in that
 * is gone is gone.
 *
 * Without this rule, a check that crossed the start could take the window away
 * from the new scan, back to the New scan form, which said "This sign-in has
 * ended" while the scan ran on (found with the installed app, 2026-12-25). It
 * was a matter of milliseconds: the card is still here after the scan has
 * started, until the scan's own page is drawn. WCAG 2.2 SC 3.2.5 Change on
 * Request (Level AAA, paraphrased): a screen changes when the reader asks for
 * it.
 *
 * In one place for both cards. Each had this code for itself, and the fault
 * with it. Rejected: `start.isPending` for `starting`. The cards reset `start`
 * when a window opens or closes, and a start with Google closes the Google
 * window first.
 */
export function useSignIn<State extends SignInState>({
  queryKey,
  load,
  startScan,
  cancelSignIn,
  onStarted,
  onEnded,
}: {
  queryKey: readonly string[];
  load: () => Promise<State>;
  startScan: () => Promise<{ scan_id: number }>;
  cancelSignIn: () => Promise<State>;
  onStarted: (scanId: number) => void;
  onEnded: (
    reason: SignInEnd,
    settings: NewScanPayload | null,
    keepMinutes: number,
    hadGoogle: boolean,
  ) => void;
}) {
  const [starting, setStarting] = useState(false);
  const status = useQuery({
    queryKey,
    queryFn: load,
    enabled: !starting,
    refetchInterval: 1000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    retry: false,
  });
  // The settings and limit from the last answer, so the form can be refilled
  // and the message worded even after the server has forgotten the sign-in.
  // `hadGoogle`: a Google window was opened, so the ended notice also says
  // Axcess signed out of Google and deleted that browser's data.
  const last = useRef<{ settings: NewScanPayload | null; minutes: number; hadGoogle: boolean }>({
    settings: null,
    minutes: 30,
    hadGoogle: false,
  });
  useEffect(() => {
    if (!status.data) return;
    last.current = {
      settings: status.data.settings ?? last.current.settings,
      minutes: status.data.keep_minutes,
      hadGoogle: last.current.hadGoogle || Boolean(status.data.google),
    };
  }, [status.data]);

  const ended = useRef(false);
  const end = (reason: SignInEnd) => {
    if (ended.current) return;
    ended.current = true;
    onEnded(reason, last.current.settings, last.current.minutes, last.current.hadGoogle);
  };
  const serverStatus = status.data?.status;
  const gone = status.error instanceof ApiError && status.error.status === 404;
  useEffect(() => {
    if (starting) return;
    if (serverStatus && ENDED.has(serverStatus)) end(serverStatus as SignInEnd);
    else if (gone) end("gone");
    // `end` reads refs only; re-running it for a new identity changes nothing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverStatus, gone, starting]);

  const start = useMutation({
    mutationFn: startScan,
    onMutate: () => setStarting(true),
    onSuccess: ({ scan_id }) => onStarted(scan_id),
    onError: () => setStarting(false),
  });
  const cancel = useMutation({
    mutationFn: cancelSignIn,
    onSuccess: () => end("cancelled"),
  });

  return { status, gone, start, starting, cancel };
}
