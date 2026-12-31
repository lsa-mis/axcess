import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { NewScanPayload } from "../api/types";
import { Checkbox, PageHeader, StatusMessage } from "../components/ui";
import { LocalSignInCard, type SignInEnd } from "../components/LocalLoginScan";
import { GoogleSignInCard } from "../components/GoogleSignInCard";
import { AUTHORIZATION, GOOGLE_SIGN_IN, IMAGE_ACK, RECOVERY, SIGN_IN, START_AT } from "../components/newScan/copy";
import ScanForm, { SCAN_FORM_ID } from "../components/newScan/ScanForm";
import SubmitBar from "../components/newScan/SubmitBar";
import ScanTypeTabs, { SCAN_PANEL_ID, scanTabId } from "../components/newScan/ScanTypeTabs";
import {
  applyPolicy,
  policyFor,
  publicPayload,
  settingsFromSnapshot,
  toLocalLoginPayload,
  validateScan,
  withAddressRules,
  type FieldError,
  type FieldKey,
  type ScanMode,
  type ScanSettings,
} from "../components/newScan/scanPolicy";
import { useScopePreview } from "../components/newScan/useScopePreview";
import { CUSTOM_USER_AGENT_CHOICE } from "../components/newScan/userAgents";
import { useScanQueue, useShowWaitingScan } from "../hooks/useScanQueue";
import { hasAddressPassword, startWaitNote } from "../lib/scanQueue";
import { NUMBER_IDS } from "../components/newScan/checkSettings";
import { withScheme } from "../lib/webAddress";

const FIELD_IDS = {
  url: "scan-url",
  start_at: "scan-start-at",
  max_pages: "scan-max-pages",
  max_depth: "scan-max-depth",
  max_documents: "scan-max-documents",
  static_only: "scan-static-only",
  user_agent: "scan-user-agent",
  authorized: "scan-authorized",
  image_ack: "scan-image-ack",
  ...NUMBER_IDS,
} as const;

/** Which settings, when edited, settle each error the alert can list. */
const ERROR_CLEARED_BY: Partial<Record<FieldKey, ReadonlyArray<keyof ScanSettings>>> = {
  url: ["url"],
  max_pages: ["max_pages"],
  max_depth: ["max_depth"],
  max_documents: ["max_documents", "all_documents", "skip_documents"],
  user_agent: ["user_agent", "user_agent_choice"],
  start_at: ["start_at", "url"],
};

function positiveId(raw: string | null): number | null {
  const value = Number(raw);
  return Number.isInteger(value) && value > 0 ? value : null;
}

/** A sign-in ID as the server issues it; anything else is ignored. */
function signInIdFrom(raw: string | null): string | null {
  return raw && /^[A-Za-z0-9_-]{16,64}$/.test(raw) ? raw : null;
}

/**
 * What the page says after a sign-in ended without a scan. `google`: the
 * public scan's Google sign-in card ended. `withGoogle`: a sign-in scan's
 * sign-in that had a Google window ended, so the notice also says Axcess
 * signed out of Google (rule 12 in docs/plain-language.md: never drop a
 * privacy fact).
 */
type EndNotice = { reason: SignInEnd; minutes: number; google?: boolean; withGoogle?: boolean };

/**
 * What was entered in the form, by history entry, so that Back returns to it.
 * A reader who looked something up in Coverage and went Back used to find an
 * empty form with every setting at its default. W3C COGA, "Making Content
 * Usable", "Let Users Go Back" (https://www.w3.org/TR/coga-usable/) names a
 * Back button that clears what was entered as one to avoid (paraphrased).
 *
 * Only Back and Forward return to it, from the report of the scan it started
 * too, to correct a setting and start again. New scan, opened from another
 * page, starts empty. Rejected: one form for the whole visit. A page limit
 * left from an earlier try would still be set, and a scan with the wrong
 * settings looks like a right one.
 *
 * In memory only: a reload starts empty, and nothing is written to storage. A
 * sign-in scan's confirmations are not kept. They are given for each scan.
 *
 * ``from`` is the report whose settings were laid over the form ("Scan again").
 * None were when they could not be loaded, and Back asks for them once more.
 */
const entries = new Map<string, { settings: ScanSettings; from: number | null }>();

/**
 * The settings without what can be a secret, which a saved report leaves out
 * too (src/audit/web/scan_settings.py): a typed browser name, by which some
 * sites let a scanner in, and an address with an "@", which can hold a user
 * name and password (https://user:password@site/). The box is empty then, and
 * Start asks for it. Rejected: the address without its password. The site
 * would turn that scan away, and nothing would have said why.
 */
function withoutSecrets(settings: ScanSettings): ScanSettings {
  const address = (typed: string) => (typed.includes("@") ? "" : typed);
  return { ...settings, url: address(settings.url), start_at: address(settings.start_at), user_agent: "" };
}

/**
 * Start a scan: two tabs, one form.
 *
 * The route owns what a form needs from the outside world — the settings,
 * the capability queries, the scope preview and the two mutations — and
 * hands them to `ScanForm` under the policy for the selected tab. The tab is
 * `?mode=`, so it is bookmarkable and the topbar trail is the way back; a
 * change re-keys the form so it drops in fresh with that mode's defaults.
 * `?sign_in=` shows the card for a sign-in in progress, before any scan
 * exists, and `?scan=` the card for a sign-in scan once it has started.
 *
 * New scan opened with neither a tab nor a card in its address (the
 * sidebar's New scan link, for one) asks the server whether a sign-in is
 * waiting, and if so replaces the address with that sign-in's card. The
 * card used to live only in the address, so leaving the page lost it, and
 * the sign-in window sat open with no way back to its start button. The
 * address is replaced, not pushed, so Back still leaves New scan in one
 * step. The check runs once per visit: choosing the "Public website" tab
 * from the card shows the public form and stays there, so a waiting
 * sign-in never blocks a public scan.
 *
 * `?google_sign_in=` (public tab) shows the Google sign-in card: a public
 * scan with "Sign in to Google for Google files" on waits there, with no
 * scan yet, until the person signs in to Google and starts it
 * (GoogleSignInCard). The form's entries stay in this route while the card
 * shows, so Cancel returns to them (SC 3.3.7 Redundant Entry, Level A).
 *
 * `?from=<scan id>` starts again from a scan that failed or was stopped:
 * its settings are fetched from the server and laid over the tab's
 * defaults once. Only settings come back. Sign-in happens in the site's own
 * window and is never stored, and the authorization and image-storage
 * confirmations start unticked, because they are the person's to give for
 * this run. Nothing here is kept in browser storage.
 */
export default function NewScanRoute() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const mode: ScanMode = searchParams.get("mode") === "login" ? "login" : "public";
  const policy = policyFor(mode);
  const handoffScanId = Number(searchParams.get("scan"));
  const inHandoff = mode === "login" && Number.isInteger(handoffScanId) && handoffScanId > 0;
  const signInId = mode === "login" && !inHandoff ? signInIdFrom(searchParams.get("sign_in")) : null;
  const googleSignInId = mode === "public" ? signInIdFrom(searchParams.get("google_sign_in")) : null;
  const inCard = inHandoff || signInId !== null;
  const inGoogleCard = googleSignInId !== null;
  const fromScanId = positiveId(searchParams.get("from"));
  const location = useLocation();
  const alreadyWaiting = Boolean((location.state as { alreadyWaiting?: boolean } | null)?.alreadyWaiting);
  const [endNotice, setEndNotice] = useState<EndNotice | null>(null);

  const selectMode = (next: ScanMode) => {
    const params = new URLSearchParams(searchParams);
    params.delete("scan");
    params.delete("sign_in");
    params.delete("google_sign_in");
    // The chosen tab, pressed while its form is shown, changes nothing. The
    // press added a step to the history that looked the same, so Back seemed
    // not to work, and it closed the open groups and moved focus to the address
    // box. On a card it goes on, to ask what is waiting (below).
    if (next === mode && !inCard && !inGoogleCard) return;
    // Only the report's own tab is about the report to scan again. The other one
    // has its own defaults, so its address must not name the report: the line
    // above that form said "Loading the settings" for ever and, on the way back
    // by a press, that they had been copied.
    if (snapshot && snapshot.mode !== next) params.delete("from");
    setEndNotice(null);
    if (next === "login") {
      params.set("mode", "login");
      // Back on the sign-in tab, a sign-in that is still waiting comes back
      // as its card, in whatever state it is in (window open or closed),
      // instead of the empty form: it was only hidden by the other tab.
      // Same check as a fresh visit (below), so there is one way it works.
      checkAskedAt.current = Date.now();
      setCheckSignIn(true);
    } else {
      params.delete("mode");
      // Back on the public tab, a Google sign-in still waiting comes back as
      // its card, the same way a site sign-in does on the sign-in tab.
      checkGoogleAskedAt.current = Date.now();
      setCheckGoogleSignIn(true);
    }
    setSearchParams(params);
  };

  const [settings, setSettings] = useState<ScanSettings>(
    () =>
      entries.get(location.key)?.settings ??
      applyPolicy({ ...policy.defaults, url: searchParams.get("url") ?? "" }, policy),
  );
  // A new tab is a new kind of scan: everything but the address starts from
  // that mode's defaults, which is also what the default card claims. Back to
  // a tab returns to what was entered there. An address left empty stays empty,
  // and is not filled in from the other tab: it may have held a password
  // (withoutSecrets).
  const shownMode = useRef(mode);
  useEffect(() => {
    if (shownMode.current === mode) return;
    shownMode.current = mode;
    const left = entries.get(location.key);
    appliedFrom.current = left?.from ?? null; // as at the start (below)
    setSettings(
      (previous) =>
        left?.settings ?? applyPolicy({ ...policyFor(mode).defaults, url: previous.url }, policyFor(mode)),
    );
    setErrors([]);
    // Focus goes to the tab when nothing has it (SC 2.4.3 Focus Order, Level A):
    // the box that had it went with the other tab's form, and after Back this
    // form's box does not take it (ScanForm). It does not stay on the tab left.
    const at = document.activeElement;
    if (at === document.body || at?.getAttribute("role") === "tab") {
      document.getElementById(scanTabId(mode))?.focus({ preventScroll: true });
    }
  }, [mode, location.key]);

  const [errors, setErrors] = useState<FieldError[]>([]);
  const [authorized, setAuthorized] = useState(false);
  const [imageAck, setImageAck] = useState(false);
  const urlInputRef = useRef<HTMLInputElement>(null);

  const previousSettings = useQuery({
    queryKey: ["scan-settings", fromScanId],
    queryFn: () => api.getScanSettings(fromScanId ?? 0),
    enabled: fromScanId !== null,
    retry: false,
    staleTime: Infinity,
  });
  // Laid over a new form once, and only on the tab the scan belongs to, after
  // the tab-change reset above. A form that was kept has them already. A tab
  // chosen by hand afterwards still starts from its own defaults: its address
  // does not name the scan (selectMode).
  const appliedFrom = useRef<number | null>(entries.get(location.key)?.from ?? null);
  const snapshot = previousSettings.data;
  useEffect(() => {
    // Not while a card is shown: switching tabs would leave the card.
    if (!snapshot || appliedFrom.current === snapshot.scan_id || inCard || inGoogleCard) return;
    if (snapshot.mode !== mode) {
      // A link that named the wrong tab, or a waiting sign-in whose card came
      // first and is gone: move to the scan's own tab first. The address is
      // replaced, since the reader did not make this move: Back came to the
      // wrong tab again and stayed there, on "Loading the settings".
      setSearchParams(
        (previous) => {
          const params = new URLSearchParams(previous);
          params.delete("scan");
          params.delete("sign_in");
          if (snapshot.mode === "login") params.set("mode", "login");
          else params.delete("mode");
          return params;
        },
        { replace: true },
      );
      return;
    }
    appliedFrom.current = snapshot.scan_id;
    setSettings(settingsFromSnapshot(snapshot, policyFor(mode)));
    setErrors([]);
  }, [snapshot, mode, setSearchParams, inCard, inGoogleCard]);
  // Kept for Back, but not while a report's settings are on their way: when the
  // reader leaves before they arrive, they are still to be laid over the form.
  const copyFailed = previousSettings.isError;
  useEffect(() => {
    if (fromScanId !== null && appliedFrom.current !== fromScanId && !copyFailed) return;
    entries.set(location.key, { settings: withoutSecrets(settings), from: appliedFrom.current });
  }, [location.key, settings, fromScanId, copyFailed]);

  const update = (patch: Partial<ScanSettings>) => {
    // The address and the subdomain switch stay in step (withAddressRules).
    setSettings((previous) => applyPolicy(withAddressRules(previous, patch), policy));
    // A field the alert named is being edited: drop its line so the alert
    // shrinks as the reader works through it.
    if (errors.length) {
      setErrors((previous) =>
        previous.filter((error) => !(ERROR_CLEARED_BY[error.field] ?? [error.field]).some((key) => key in patch)),
      );
    }
  };
  const reset = () => {
    // The address and where it starts are not settings: Reset keeps both.
    setSettings((previous) =>
      applyPolicy({ ...policy.defaults, url: previous.url, start_at: previous.start_at }, policy),
    );
    setErrors([]);
  };

  const preview = useScopePreview(settings.url, settings.whole_host, mode, settings.start_at);
  const alfaCapability = useQuery({
    queryKey: ["capabilities", "alfa"],
    queryFn: api.getAlfaCapability,
  });
  const localAnalysisCapability = useQuery({
    queryKey: ["capabilities", "local-analysis"],
    queryFn: api.getLocalAnalysisCapability,
    retry: false,
  });
  // A retry may restore AI choices from an older scan. Honor today's saved
  // off setting, and say why beside the switches instead of leaving a checked
  // but unavailable model option (WCAG 2.2 SC 3.3.2 Labels or Instructions,
  // Level A). Keep deterministic motion/OCR choices unchanged.
  const aiOff = localAnalysisCapability.data?.ai_enabled === false;
  useEffect(() => {
    if (aiOff && (!settings.skip_vlm || !settings.skip_semantic)) {
      setSettings((previous) => ({ ...previous, skip_vlm: true, skip_semantic: true }));
    }
  }, [aiOff, settings.skip_vlm, settings.skip_semantic]);
  const protectedCapability = useQuery({
    queryKey: ["capabilities", "protected-scans"],
    queryFn: api.getProtectedScanCapability,
    retry: false,
  });
  const protectedReady = Boolean(
    protectedCapability.data?.available || protectedCapability.data?.local_available,
  );

  // Once per visit when the address names no tab and no card, and again
  // each time the reader returns to the sign-in tab (selectMode).
  // Until the answer comes the form is held back, so it does not appear and
  // then vanish under the reader's pointer or focus. The request is local
  // and answers at once; an error (a browser that is not on this computer
  // cannot have a sign-in here) shows the form.
  const [checkSignIn, setCheckSignIn] = useState(
    () =>
      !searchParams.get("mode") &&
      !searchParams.get("scan") &&
      !searchParams.get("sign_in") &&
      !searchParams.get("google_sign_in"),
  );
  // When the current check was asked for. The query keeps its last answer
  // while the check is off, so returning to the sign-in tab found the answer
  // from the first visit ("no sign-in yet") already there, acted on it before
  // the fresh request came back, and showed the empty form; the next return
  // then found the right answer, so it worked every second time. Only an
  // answer newer than this, with no request in flight, is acted on.
  const checkAskedAt = useRef(0);
  const waitingSignIn = useQuery({
    queryKey: ["local-sign-in", "current"],
    queryFn: api.getCurrentLocalSignIn,
    enabled: checkSignIn,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  useEffect(() => {
    if (!checkSignIn || waitingSignIn.isPending || waitingSignIn.isFetching) return;
    const answeredAt = Math.max(waitingSignIn.dataUpdatedAt, waitingSignIn.errorUpdatedAt);
    if (answeredAt < checkAskedAt.current) return; // the last visit's answer; a fresh one is coming
    setCheckSignIn(false);
    const found = waitingSignIn.data?.sign_in;
    if (!found || (found.status !== "opening_browser" && found.status !== "awaiting_authentication")) return;
    // A sign-in that continues a report waits in that report's Continue scan
    // dialog, as for Google below.
    if (found.continues_report != null) return;
    setSearchParams(
      (previous) => {
        const params = new URLSearchParams(previous);
        params.set("mode", "login");
        params.delete("scan");
        params.set("sign_in", found.sign_in_id);
        return params;
      },
      { replace: true },
    );
  }, [
    checkSignIn,
    waitingSignIn.isPending,
    waitingSignIn.isFetching,
    waitingSignIn.data,
    waitingSignIn.dataUpdatedAt,
    waitingSignIn.errorUpdatedAt,
    setSearchParams,
  ]);

  // The same check for a Google sign-in still waiting (the developer's
  // request, 2026-11-26: "copy the same UX and logic how authenticated scan
  // is being conducted"). A public scan with "Sign in to Google for Google
  // files" waits for the person in a Google window, as a sign-in scan waits
  // in the site's window; leaving New scan and coming back returned to an
  // empty form, though the Google window and its sign-in were still
  // waiting (SC 3.3.7 Redundant Entry, Level A: nothing entered is asked
  // for again). Asked on a fresh visit, as the site check is, and each time
  // the reader returns to the public tab (selectMode); the form is held
  // back until the answer, and an answer older than the question is not
  // acted on, for the reasons given above. A waiting site sign-in comes
  // first: the fresh visit then opens the sign-in tab, where this card is
  // not shown.
  const [checkGoogleSignIn, setCheckGoogleSignIn] = useState(
    () =>
      !searchParams.get("mode") &&
      !searchParams.get("scan") &&
      !searchParams.get("sign_in") &&
      !searchParams.get("google_sign_in"),
  );
  const checkGoogleAskedAt = useRef(0);
  const waitingGoogleSignIn = useQuery({
    queryKey: ["google-sign-in", "current"],
    queryFn: api.getCurrentGoogleSignIn,
    enabled: checkGoogleSignIn,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  useEffect(() => {
    if (!checkGoogleSignIn || waitingGoogleSignIn.isPending || waitingGoogleSignIn.isFetching) return;
    const answeredAt = Math.max(waitingGoogleSignIn.dataUpdatedAt, waitingGoogleSignIn.errorUpdatedAt);
    if (answeredAt < checkGoogleAskedAt.current) return; // the last visit's answer; a fresh one is coming
    setCheckGoogleSignIn(false);
    const found = waitingGoogleSignIn.data?.sign_in;
    if (!found || (found.status !== "opening_browser" && found.status !== "awaiting_authentication")) return;
    // One that continues a report (2026-12-19) waits in that report's
    // Continue scan dialog, not here: its start adds to that report, and
    // this form's entries are not its settings. Starting a scan here while
    // it waits is refused with words that say where it is.
    if (found.continues_report != null) return;
    setGoogleAlreadyWaiting(false);
    setSearchParams(
      (previous) => {
        // The sign-in tab won (a site sign-in is waiting too): stay there.
        if (previous.get("mode") === "login") return previous;
        const params = new URLSearchParams(previous);
        params.delete("scan");
        params.delete("sign_in");
        params.set("google_sign_in", found.sign_in_id);
        return params;
      },
      { replace: true },
    );
  }, [
    checkGoogleSignIn,
    waitingGoogleSignIn.isPending,
    waitingGoogleSignIn.isFetching,
    waitingGoogleSignIn.data,
    waitingGoogleSignIn.dataUpdatedAt,
    waitingGoogleSignIn.errorUpdatedAt,
    setSearchParams,
  ]);

  // What the server cannot run, the form does not offer: fall back rather
  // than let a scan start with an engine or a model that is not there.
  useEffect(() => {
    if (alfaCapability.data?.available === false && settings.scan_engine !== "axe") {
      setSettings((previous) => ({ ...previous, scan_engine: "axe" }));
    }
  }, [alfaCapability.data?.available, settings.scan_engine]);
  useEffect(() => {
    const local = localAnalysisCapability.data;
    if (!local) return;
    if (local.vision.available === false && !settings.skip_vlm) {
      setSettings((previous) => ({ ...previous, skip_vlm: true }));
    }
    if (local.semantic.available === false && !settings.skip_semantic) {
      setSettings((previous) => ({ ...previous, skip_semantic: true }));
    }
  }, [localAnalysisCapability.data, settings.skip_semantic, settings.skip_vlm]);

  // A new scan changes the scan list, so the list is marked out of date, as
  // quick retry and delete already do. Only navigating, Reports showed its
  // cached list for its five fresh seconds, and a list with no running scan
  // does not refresh itself: before a site's first scan, "No reports yet".
  const queryClient = useQueryClient();
  const showWaitingScan = useShowWaitingScan();
  // Whether Start would wait in line, said beside it (SubmitBar).
  const scanQueue = useScanQueue();
  const createPublic = useMutation({
    mutationFn: (payload: ScanSettings) => api.createScan(payload),
    onSuccess: (result) => {
      if (result.google_sign_in) {
        // No scan yet: the Google window opens first. The card replaces the
        // form in place; the entries stay in this route.
        const googleSignIn = result.google_sign_in;
        setEndNotice(null);
        setGoogleAlreadyWaiting(googleSignIn.already_waiting);
        setSearchParams(
          (previous) => {
            const params = new URLSearchParams(previous);
            params.set("google_sign_in", googleSignIn.sign_in_id);
            return params;
          },
          { replace: true },
        );
        return;
      }
      if (result.waiting) {
        // Another scan runs: this one waits in line, with no report yet.
        // Reports lists it, and says it was added (useShowWaitingScan).
        showWaitingScan(result.waiting);
        return;
      }
      void queryClient.invalidateQueries({ queryKey: ["scans"] });
      navigate(`/scans/${result.scan_id}`);
    },
    onError: (reason: unknown) =>
      setErrors([{ field: "form", message: reason instanceof Error ? reason.message : String(reason) }]),
  });
  // Opening the sign-in window creates no scan, so the scan list is not
  // touched here; it is when the sign-in scan starts (`onScanStarted`).
  const createLogin = useMutation({
    mutationFn: (payload: ScanSettings) =>
      api.createLocalSignIn(toLocalLoginPayload(payload, { imageAck })),
    onSuccess: (signIn) => {
      setEndNotice(null);
      navigate(`/scans/new?mode=login&sign_in=${encodeURIComponent(signIn.sign_in_id)}`, {
        replace: true,
        state: { alreadyWaiting: signIn.already_waiting },
      });
    },
    onError: (reason: unknown) =>
      setErrors([{ field: "form", message: reason instanceof Error ? reason.message : String(reason) }]),
  });
  const pending = createPublic.isPending || createLogin.isPending;
  const [googleAlreadyWaiting, setGoogleAlreadyWaiting] = useState(false);

  // The Google sign-in started its scan: the report, as for any public scan.
  const onGoogleScanStarted = (scanId: number) => {
    void queryClient.invalidateQueries({ queryKey: ["scans"] });
    navigate(`/scans/${scanId}`);
  };
  // Back to the public form with the entries as they were, or, on a page
  // opened afresh on the card, refilled from the settings the server kept.
  const onGoogleSignInEnded = (
    reason: SignInEnd,
    signInSettings: NewScanPayload | null,
    minutes: number,
  ) => {
    if (signInSettings && !settings.url.trim()) {
      setSettings(applyPolicy({ ...policyFor("public").defaults, ...signInSettings }, policyFor("public")));
    }
    setEndNotice({ reason, minutes, google: true });
    setGoogleAlreadyWaiting(false);
    setSearchParams(
      (previous) => {
        const params = new URLSearchParams(previous);
        params.delete("google_sign_in");
        return params;
      },
      { replace: true },
    );
  };

  // The sign-in scan started: its own progress page, as a public scan's
  // (the developer's request, 2026-11-26; see SignInScanNote for what the
  // in-between panel said and where it went). Replacing this history entry,
  // so Back does not return to a sign-in card for a sign-in already used.
  const onScanStarted = (scanId: number) => {
    void queryClient.invalidateQueries({ queryKey: ["scans"] });
    navigate(`/scans/${scanId}`, { replace: true });
  };
  // Back to the form, with the reader's entries as they left them
  // (SC 3.3.7 Redundant Entry, Level A). This route kept them while the
  // card was shown. If the route was opened afresh on the card (the New
  // scan link, after leaving the page), its form starts empty, so it is
  // refilled from the sign-in's own settings, which the server sent while
  // the sign-in waited. A refilled form leaves the confirmations unticked:
  // as for `from=`, they are the person's to give for each run, and this
  // route no longer holds the ticks they gave.
  const onSignInEnded = (
    reason: SignInEnd,
    signInSettings: NewScanPayload | null,
    minutes: number,
    hadGoogle: boolean,
  ) => {
    if (signInSettings && !settings.url.trim()) {
      setSettings(applyPolicy({ ...policyFor("login").defaults, ...signInSettings }, policyFor("login")));
    }
    setEndNotice({ reason, minutes, withGoogle: hadGoogle });
    setSearchParams(
      (previous) => {
        const params = new URLSearchParams(previous);
        params.set("mode", "login");
        params.delete("sign_in");
        params.delete("scan");
        return params;
      },
      { replace: true },
    );
  };
  // The notice takes focus when it appears: the card, and the button the
  // reader pressed, are gone, and focus would otherwise fall to the page top
  // (SC 2.4.3 Focus Order, Level A). It is also a polite live region, so an
  // expiry that happens while the reader is elsewhere is announced without
  // interrupting them (SC 4.1.3 Status Messages, Level AA).
  const endNoticeRef = useRef<HTMLParagraphElement>(null);
  // After the card has gone: the address changes a render after the
  // notice is set. Runs after the form's own autofocus on its address field,
  // so the reader hears what happened first; the next Tab reaches that field.
  useEffect(() => {
    if (endNotice && !inCard && !inGoogleCard) endNoticeRef.current?.focus();
    // `mode`: again after the move to a report's own tab (above), a new form too.
  }, [endNotice, inCard, inGoogleCard, mode]);

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pending) return;
    const found = validateScan(settings, policy, { authorized, imageAck });
    // An address with wildcards that names no one site needs "Site to start
    // at". The server decides what a pattern is (the browser cannot parse
    // "?" or "[" in a site name), so its answer, already on screen under the
    // address, names the field here. The server checks again on Start, so an
    // answer about other text than the form now holds says nothing: pressing
    // Enter right after correcting the site must start the scan, not show the
    // old message again (PR #92 review). An empty box is "missing" as long as
    // the answer is about this address, even if its own text was just deleted.
    const answer = preview.data?.about.url === withScheme(settings.url) ? preview.data : null;
    const startAt = settings.start_at.trim();
    const startAtProblem = !answer?.needs_start_at
      ? null
      : !startAt
        ? START_AT.missing
        : answer.about.startAt === startAt
          ? answer.start_at_error
          : null;
    if (startAtProblem) found.push({ field: "start_at", message: startAtProblem });
    setErrors(found);
    setEndNotice(null);
    if (found.length) return;
    if (mode === "login") createLogin.mutate(settings);
    // The public payload completes the address and adds the chosen
    // browser's string (publicPayload); the sign-in payload completes the
    // address in toLocalLoginPayload (parseUrl).
    else createPublic.mutate(publicPayload(settings));
  };

  const loginDisabledReason =
    mode === "public" && !protectedCapability.isLoading && !protectedReady
      ? (protectedCapability.data?.reason ?? "Sign-in scans are not available on this server.")
      : null;
  const loginModeHref = (() => {
    const params = new URLSearchParams(searchParams);
    params.delete("scan");
    params.delete("sign_in");
    // A report's settings stay in the form that is left here (selectMode).
    params.delete("from");
    params.set("mode", "login");
    return `/scans/new?${params.toString()}`;
  })();

  return (
    <>
      {/* No `crumbs` here: the trail lives in the topbar, same as every report
          view. Passing it again would print the breadcrumb twice on this one
          route and in a different place from the rest of the app. */}
      {/* No actions here: Start is at the foot of the summary
          rail, after the form (see SubmitBar for why). */}
      <PageHeader title="New scan" />

      <div className="mb-5 flex flex-col gap-2">
        <ScanTypeTabs mode={mode} onChange={selectMode} disabledReason={loginDisabledReason} />
        {loginDisabledReason && (
          <Link
            to={loginModeHref}
            className="report-link inline-flex min-h-target w-fit items-center font-semibold"
          >
            See how to set up sign-in scans
          </Link>
        )}
      </div>

      {fromScanId !== null && !inCard && !inGoogleCard && (
        // Mounted before the fetch settles, so the result is announced.
        <StatusMessage
          className="mb-5 rounded-xs border border-edge bg-umich-blue/[0.08] px-4 py-3 text-sm text-fg"
        >
          {previousSettings.isError ? (
            RECOVERY.failed(fromScanId)
          ) : snapshot && snapshot.mode === mode ? (
            <>
              {RECOVERY.loaded(fromScanId)}
              {mode === "login" && <> {RECOVERY.loadedLogin}</>}
              {snapshot.settings.user_agent_choice === CUSTOM_USER_AGENT_CHOICE && (
                <> {RECOVERY.typedUserAgent}</>
              )}
            </>
          ) : (
            RECOVERY.loading(fromScanId)
          )}
        </StatusMessage>
      )}

      {endNotice && !inCard && !inGoogleCard && (
        <StatusMessage
          ref={endNoticeRef}
          tabIndex={-1}
          className="mb-5 rounded-xs border border-edge bg-umich-blue/[0.08] px-4 py-3 text-sm text-fg focus:outline-none focus-visible:ring-2 focus-visible:ring-umich-blue"
        >
          {endNotice.google
            ? endNotice.reason === "expired"
              ? GOOGLE_SIGN_IN.ended.expired(endNotice.minutes)
              : GOOGLE_SIGN_IN.ended[endNotice.reason]
            : endNotice.reason === "expired"
              ? SIGN_IN.ended.expired(endNotice.minutes)
              : SIGN_IN.ended[endNotice.reason]}
          {endNotice.withGoogle &&
            (endNotice.reason === "cancelled" || endNotice.reason === "expired") && (
              <> {SIGN_IN.endedGoogle}</>
            )}
        </StatusMessage>
      )}

      {inGoogleCard ? (
        // The Google sign-in card is what the "Public website" tab shows
        // while a public scan waits for Google sign-in, so it is that tab's
        // panel, as the sign-in card is the other tab's (WAI-ARIA Authoring
        // Practices, Tabs pattern: https://www.w3.org/WAI/ARIA/apg/patterns/tabs/).
        <div id={SCAN_PANEL_ID} role="tabpanel" aria-labelledby={scanTabId("public")}>
          <GoogleSignInCard
            key={googleSignInId}
            signInId={googleSignInId ?? ""}
            alreadyWaiting={googleAlreadyWaiting}
            onEnded={onGoogleSignInEnded}
            onStarted={onGoogleScanStarted}
          />
        </div>
      ) : inCard ? (
        // The card is what the "Site with a sign-in" tab shows while a
        // sign-in or a sign-in scan is under way, so it is that tab's panel,
        // the element the tab's aria-controls names (WAI-ARIA Authoring
        // Practices, Tabs pattern: https://www.w3.org/WAI/ARIA/apg/patterns/tabs/).
        // Without the wrapper the tab pointed at a panel that was not there,
        // an invalid aria-controls (axe: aria-valid-attr-value).
        <div id={SCAN_PANEL_ID} role="tabpanel" aria-labelledby={scanTabId("login")}>
          {inHandoff ? (
            // An address from before 2026-11-26 (`?mode=login&scan=`): the
            // scan's own page, where a started sign-in scan now opens.
            <Navigate replace to={`/scans/${handoffScanId}`} />
          ) : (
            <LocalSignInCard
              key={signInId}
              signInId={signInId ?? ""}
              alreadyWaiting={alreadyWaiting}
              onEnded={onSignInEnded}
              onStarted={onScanStarted}
            />
          )}
        </div>
      ) : checkSignIn || (mode === "public" && checkGoogleSignIn) ? null : (
        <ScanForm
          key={mode}
          policy={policy}
          settings={settings}
          update={update}
          onReset={reset}
          preview={preview}
          capabilities={{ alfa: alfaCapability.data, local: localAnalysisCapability.data }}
          errors={errors}
          fieldIds={FIELD_IDS}
          onSubmit={onSubmit}
          urlInputRef={urlInputRef}
          actions={
            <SubmitBar
              form={SCAN_FORM_ID}
              label={policy.submitLabel}
              pendingLabel={policy.submitPendingLabel}
              pending={pending}
              hasNote={Boolean(policy.submitNote)}
              waitNote={startWaitNote(scanQueue.data, {
                // As publicPayload sends it: no documents, no Google sign-in.
                signIn: mode === "login" || (!settings.skip_documents && settings.google_sign_in),
                // A user name and password in the address: never saved, so
                // forgotten if Axcess quits before the scan starts.
                addressPassword: hasAddressPassword(settings.url),
              })}
            />
          }
          beforeGroups={
            mode === "login" ? (
              <div className="ax-panel p-3">
                <Checkbox
                  id={FIELD_IDS.authorized}
                  checked={authorized}
                  onChange={(value) => {
                    setAuthorized(value);
                    if (value) setErrors((previous) => previous.filter((error) => error.field !== "authorized"));
                  }}
                  label={AUTHORIZATION.label}
                  hint={AUTHORIZATION.hint}
                  error={errors.find((error) => error.field === "authorized")?.message}
                />
              </div>
            ) : null
          }
          afterGroups={
            mode === "login" && !settings.skip_ocr ? (
              <div className="rounded-xs border border-edge bg-sev-major-bg p-3">
                <Checkbox
                  id={FIELD_IDS.image_ack}
                  tone="warning"
                  checked={imageAck}
                  onChange={(value) => {
                    setImageAck(value);
                    if (value) setErrors((previous) => previous.filter((error) => error.field !== "image_ack"));
                  }}
                  label={IMAGE_ACK.label}
                  hint={settings.skip_vlm ? IMAGE_ACK.hintOcr : IMAGE_ACK.hintVision}
                  error={errors.find((error) => error.field === "image_ack")?.message}
                />
              </div>
            ) : null
          }
        />
      )}
    </>
  );
}
