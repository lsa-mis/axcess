import type {
  ContinueScanChoices,
  ContinueScanResult,
  ContinueScanSignIn,
  DocumentHiddenLinksResponse,
  DocumentLinkStates,
  DocumentOnPage,
  ScanDocumentResponse,
  ScanQueue,
  ScanSettingsSnapshot,
  A11yByRuleResponse,
  A11yRuleGroupFinding,
  A11yDrillPage,
  A11yRollup,
  AlfaCapability,
  ConfirmedProblems,
  ComparisonCategory,
  ComparisonReport,
  SiteHistory,
  IssueDetail,
  EvaluationRecord,
  ManualChecksResponse,
  ManualOutcome,
  PageEvidence,
  PageReviews,
  ScanPagesResponse,
  ScanPagesSort,
  ScanDocumentsResponse,
  PageInspection,
  DiffReport,
  ExportFormat,
  OccurrenceReviewRequest,
  ReviewToPutBack,
  ReviewsSaved,
  SavedOccurrenceReview,
  ExportOptions,
  FindingDetail,
  AltCheckAllStatus,
  ReportImage,
  ReportImagesFilter,
  ReportImageDetail,
  ReportImagesResponse,
  FindingsFilter,
  FindingsPage,
  FindingStatus,
  GroupedFindingsResponse,
  IssuesResponse,
  CreateScanResult,
  CurrentGoogleSignIn,
  CurrentLocalSignIn,
  LocalLoginScanPayload,
  LocalLoginScanState,
  GoogleSignInState,
  LocalSignInState,
  LocalAnalysisCapability,
  NewScanPayload,
  ProgramAccess,
  TerminalCommand,
  ProtectedAgentEnrollmentResponse,
  ProtectedCompanionStartResponse,
  ProtectedCompanionStatusResponse,
  ProtectedIdentityContextResponse,
  ProtectedManualChecksResponse,
  ProtectedIssueIndexResponse,
  ProtectedScansResponse,
  ProtectedScanCreateResponse,
  ProtectedScanCapability,
  ProtectedScanPayload,
  ProtectedScanRecord,
  ScanDetail,
  ScanIssueCounts,
  ScanSummary,
  SiteGroup,
  ScopePreview,
  AiInstallStatus,
  AiPlan,
  MyModelFile,
  AiPreferences,
  AiTierId,
  SuggestionAvailability,
  SuggestionFeedback,
  SuggestionOccurrenceKind,
  SuggestionRecord,
  TrackingData,
  CoverageChecks,
  CoverageFound,
  WcagVersion,
} from "./types";

/**
 * Turn an error response into something a person can act on.
 *
 * The API reports a refusal as `{ error }` naming the setting at fault.
 * Showing that alone beats the raw body: the previous format prefixed the
 * method and URL and then truncated at 200 characters, which for a
 * validation failure cut the message off before the field name and left the
 * reader looking at a slice of their own request.
 */
export function apiErrorMessage(status: number, body: string): string {
  try {
    const parsed: unknown = JSON.parse(body);
    if (parsed && typeof parsed === "object") {
      const value = (parsed as { error?: unknown; detail?: unknown });
      const message =
        typeof value.error === "string"
          ? value.error
          : typeof value.detail === "string"
            ? value.detail
            : "";
      if (message.trim()) return message.slice(0, 400);
    }
  } catch {
    // Not JSON (a proxy error page, an empty body). Fall through.
  }
  const detail = body.trim().slice(0, 200);
  return `Axcess could not complete this request (error ${status}). Try again later.${detail ? ` Details: ${detail}` : ""}`;
}

/**
 * A non-2xx response, carrying the status alongside the message.
 *
 * Routes need the status to tell "this evidence is not in this report" (404,
 * a fact about the report) from "the server failed" (500, a fact about the
 * install — an un-migrated database, say). Without it a route can only print
 * one sentence for both, and the wrong one sends the reader looking for a
 * mistake they did not make.
 */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * Thin fetch wrapper for the /api/* surface. Throws on non-2xx with the
 * response body text attached so React Query surfaces useful errors.
 */
async function request<T>(input: string, init?: RequestInit): Promise<T> {
  const res = await fetch(input, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new ApiError(res.status, apiErrorMessage(res.status, body));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/**
 * Copy one GGUF file the person chose into Axcess's AI folder.
 *
 * XMLHttpRequest, not fetch: fetch reports no upload progress, and a model
 * file is gigabytes. The browser streams the file from disk.
 */
function copyMyModel(
  file: File,
  kind: MyModelFile["kind"],
  onProgress: (fraction: number) => void,
  forModel: string | null = null,
): Promise<MyModelFile> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const query = new URLSearchParams({ kind, name: file.name });
    if (forModel) query.set("for_model", forModel);
    xhr.open("PUT", `/api/ai/my-models?${query.toString()}`);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText) as MyModelFile);
      } else {
        reject(new ApiError(xhr.status, apiErrorMessage(xhr.status, xhr.responseText)));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Axcess could not copy the file. Try again."));
    xhr.send(file);
  });
}

/**
 * Deliver the protected report's deliberately redacted Markdown summary.
 *
 * This is intentionally not an ``exportUrl`` anchor: the server requires an
 * explicit same-origin POST so it can verify the proxy identity, enforce
 * retention/completion state, and record the authorized download. The browser
 * receives a one-shot Blob only to trigger the recipient-controlled download;
 * Axcess never writes a generated protected export to server storage.
 */
async function downloadProtectedRedactedExport(scanId: number): Promise<void> {
  const input = `/api/protected-scans/${scanId}/exports/redacted`;
  const res = await fetch(input, {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    headers: { Accept: "text/markdown" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new ApiError(res.status, apiErrorMessage(res.status, body));
  }
  saveBlob(await res.blob(), `protected_scan_${scanId}_redacted.md`);
}

/** Hand a fetched file to the browser's own download handling. */
function saveBlob(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  // Not revoked at once: Firefox can still be reading a large blob when the
  // click returns, and revoking it then cancels the download.
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
}

/** The ``filename="..."`` the server named a download with, if any. */
function dispositionFilename(header: string | null): string | null {
  return header?.match(/filename="([^"]+)"/)?.[1] ?? null;
}

/**
 * Download one report export and say what arrived.
 *
 * ``fetch`` rather than following the ``<a download>`` itself, so a refusal
 * or a server error reaches the Export panel as text. Followed directly,
 * the browser either saved the error body as the file or failed silently,
 * and nothing on the page said so.
 */
async function downloadExport(
  scanId: number,
  format: ExportFormat,
  redact = false,
): Promise<{ filename: string; sizeBytes: number; draft: boolean; redacted: boolean }> {
  const res = await fetch(exportUrl(scanId, format, true, redact), {
    credentials: "same-origin",
    cache: "no-store",
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new ApiError(res.status, apiErrorMessage(res.status, body));
  }
  const blob = await res.blob();
  const filename =
    dispositionFilename(res.headers.get("Content-Disposition")) ?? `scan_${scanId}.${format}`;
  saveBlob(blob, filename);
  return {
    filename,
    sizeBytes: blob.size,
    draft: res.headers.get("X-Axcess-Export-State") === "draft",
    redacted: res.headers.get("X-Axcess-Export-Redaction") !== null,
  };
}

/** The comparison API's row cap (``comparison.MAX_PAGE_SIZE``). Issue groups
 *  are bounded by the rule catalogue, so every group of two reports fits. */
export const COMPARISON_MAX_ROWS = 500;

export const api = {
  listScans: () => request<ScanSummary[]>("/api/scans"),
  listSites: () => request<SiteGroup[]>("/api/sites"),
  listSitesWithoutCounts: () => request<SiteGroup[]>("/api/sites?counts=false"),
  getScan: (id: number) => request<ScanDetail>(`/api/scans/${id}`),
  /** A completed report's two issue counts (409 for any other status). */
  getScanIssueCounts: (id: number) => request<ScanIssueCounts>(`/api/scans/${id}/issue-counts`),
  /** A previous scan's settings, to start New scan again from them. */
  getScanSettings: (id: number) => request<ScanSettingsSnapshot>(`/api/scans/${id}/settings`),
  getAlfaCapability: () => request<AlfaCapability>("/api/capabilities/alfa"),
  getLocalAnalysisCapability: () =>
    request<LocalAnalysisCapability>("/api/capabilities/local-analysis"),
  getProtectedScanCapability: () =>
    request<ProtectedScanCapability>("/api/capabilities/protected-scans"),
  /** Open the sign-in window. Gives back the sign-in already waiting, if one is. */
  createLocalSignIn: (payload: LocalLoginScanPayload) =>
    request<LocalSignInState>("/api/local-login-scans", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getCurrentLocalSignIn: () =>
    request<CurrentLocalSignIn>("/api/local-sign-ins/current", { cache: "no-store" }),
  getLocalSignIn: (signInId: string) =>
    request<LocalSignInState>(`/api/local-sign-ins/${encodeURIComponent(signInId)}`, {
      cache: "no-store",
    }),
  /** "I'm signed in, start scan": creates the scan and starts it. */
  startLocalSignInScan: (signInId: string) =>
    request<LocalLoginScanState>(`/api/local-sign-ins/${encodeURIComponent(signInId)}/start`, {
      method: "POST",
    }),
  /** "I'm signed in to the site, next: sign in to Google": opens a second,
   *  separate Google window for this sign-in. Checks nothing yet. */
  openLocalSignInGoogle: (signInId: string) =>
    request<LocalSignInState>(`/api/local-sign-ins/${encodeURIComponent(signInId)}/google`, {
      method: "POST",
    }),
  reopenLocalSignIn: (signInId: string) =>
    request<LocalSignInState>(`/api/local-sign-ins/${encodeURIComponent(signInId)}/reopen`, {
      method: "POST",
    }),
  /** Reopens a sign-in scan's closed Google window, from the kept Google sign-in. */
  reopenSignInGoogle: (signInId: string) =>
    request<LocalSignInState>(
      `/api/local-sign-ins/${encodeURIComponent(signInId)}/google/reopen`,
      { method: "POST" },
    ),
  cancelLocalSignIn: (signInId: string) =>
    request<LocalSignInState>(`/api/local-sign-ins/${encodeURIComponent(signInId)}/cancel`, {
      method: "POST",
    }),
  getCurrentGoogleSignIn: () =>
    request<CurrentGoogleSignIn>("/api/google-sign-ins/current", { cache: "no-store" }),
  getGoogleSignIn: (signInId: string) =>
    request<GoogleSignInState>(`/api/google-sign-ins/${encodeURIComponent(signInId)}`, {
      cache: "no-store",
    }),
  /** "I'm signed in to Google, start scan": checks the sign-in, then starts the scan. */
  startGoogleSignInScan: (signInId: string) =>
    request<{ scan_id: number }>(`/api/google-sign-ins/${encodeURIComponent(signInId)}/start`, {
      method: "POST",
    }),
  /** Reopens a closed Google window, from the kept Google sign-in. */
  reopenGoogleSignIn: (signInId: string) =>
    request<GoogleSignInState>(`/api/google-sign-ins/${encodeURIComponent(signInId)}/reopen`, {
      method: "POST",
    }),
  /** Signs out of Google, closes the window and deletes its data. */
  cancelGoogleSignIn: (signInId: string) =>
    request<GoogleSignInState>(`/api/google-sign-ins/${encodeURIComponent(signInId)}/cancel`, {
      method: "POST",
    }),
  getLocalLoginScan: (scanId: number) =>
    request<LocalLoginScanState>(`/api/local-login-scans/${scanId}`, {
      cache: "no-store",
    }),
  getEvaluation: (scanId: number) =>
    request<EvaluationRecord>(`/api/scans/${scanId}/evaluation`),
  updateEvaluation: (scanId: number, payload: Partial<EvaluationRecord>) =>
    request<EvaluationRecord>(`/api/scans/${scanId}/evaluation`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  /** Quick, unlike the page's evidence, which has them too. */
  getPageReviews: (scanId: number, pageId: number) =>
    request<PageReviews>(`/api/scans/${scanId}/pages/${pageId}/reviews`),
  /** What a person confirmed so far for one issue type, on every page: the likeliest to be
   *  repeated on this one. */
  getConfirmedProblems: (scanId: number, issueKey: string, pageId: number) =>
    request<ConfirmedProblems>(
      `/api/scans/${scanId}/confirmed-problems?${new URLSearchParams({ issue_key: issueKey, page_id: String(pageId) })}`,
    ),
  /** Save a person's review of the occurrences on one element of a page. */
  saveOccurrenceReview: (scanId: number, pageId: number, payload: OccurrenceReviewRequest) =>
    request<SavedOccurrenceReview>(`/api/scans/${scanId}/pages/${pageId}/review`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  /** Put back what one save changed, as it said it, but for what is newer. */
  undoOccurrenceReview: (scanId: number, changed: ReviewToPutBack[]) =>
    request<ReviewsSaved>(`/api/scans/${scanId}/reviews/undo`, {
      method: "POST",
      body: JSON.stringify({ changed }),
    }),
  getManualChecks: (scanId: number) =>
    request<ManualChecksResponse>(`/api/scans/${scanId}/manual-checks`),
  updateManualCheck: (
    scanId: number,
    criterion: string,
    payload: { outcome: ManualOutcome; rationale: string },
  ) =>
    request(`/api/scans/${scanId}/manual-checks/${encodeURIComponent(criterion)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  addManualEvidence: (
    scanId: number,
    criterion: string,
    payload: { note: string; page_id?: number; evidence_url?: string },
  ) =>
    request(`/api/scans/${scanId}/manual-checks/${encodeURIComponent(criterion)}/evidence`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  /** One page of the pages a report visited; `limit` is at most 200. */
  listScanPages: (
    scanId: number,
    { limit, offset, sort }: { limit: number; offset: number; sort: ScanPagesSort },
  ) => {
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
      sort,
    });
    return request<ScanPagesResponse>(`/api/scans/${scanId}/pages?${params}`);
  },
  /** One page of the files a report's pages link to; `limit` is at most 200. */
  listScanDocuments: (scanId: number, { limit, offset }: { limit: number; offset: number }) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    return request<ScanDocumentsResponse>(`/api/scans/${scanId}/documents?${params}`);
  },
  getScanDocument: (scanId: number, fileId: number) =>
    request<ScanDocumentResponse>(`/api/scans/${scanId}/documents/${fileId}`),
  getDocumentOnPage: (scanId: number, fileId: number, pageId: number) =>
    request<DocumentOnPage>(`/api/scans/${scanId}/documents/${fileId}/pages/${pageId}`),
  /** Drawn on the server from every saved copy of the page; can take a few seconds. */
  getDocumentLinkStates: (scanId: number, fileId: number, pageId: number) =>
    request<DocumentLinkStates>(`/api/scans/${scanId}/documents/${fileId}/pages/${pageId}/states`),
  /** At most 50 pages; drawn on the server, so it can take a few seconds the first time. */
  getDocumentHiddenLinks: (scanId: number, fileId: number, pageIds: number[]) =>
    request<DocumentHiddenLinksResponse>(
      `/api/scans/${scanId}/documents/${fileId}/hidden-links?${pageIds.map((id) => `page=${id}`).join("&")}`,
    ),
  getPageEvidence: (scanId: number, pageId: number) =>
    request<PageEvidence>(`/api/scans/${scanId}/pages/${pageId}`),
  getProgramAccess: () => request<ProgramAccess>("/api/program-access", { cache: "no-store" }),
  /** Only the app may: the server refuses this from the command or an agent. */
  setProgramAccess: (access: ProgramAccess) =>
    request<ProgramAccess>("/api/program-access", {
      method: "PUT",
      body: JSON.stringify(access),
    }),
  getTerminalCommand: () =>
    request<TerminalCommand>("/api/terminal-command", { cache: "no-store" }),
  /** Only the app may. On macOS the server's change can ask for the person's password. */
  setTerminalCommand: (added: boolean) =>
    request<TerminalCommand>("/api/terminal-command", {
      method: "PUT",
      body: JSON.stringify({ added }),
    }),
  /** Desktop only: this computer, the AI sizes it can run, and the current setup. 404 elsewhere. */
  startAiRuntime,
  getAiRuntime,
  getAiPlan: () => request<AiPlan>("/api/ai/plan", { cache: "no-store" }),
  getAiPreferences: () => request<AiPreferences>("/api/ai/preferences", { cache: "no-store" }),
  setAiEnabled: (enabled: boolean) =>
    request<AiPreferences>("/api/ai/preferences", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  /** "Run AI on the graphics card only"; restarts AI when it runs. */
  setAiGpuOnly: (gpuOnly: boolean) =>
    request<AiPreferences>("/api/ai/preferences", {
      method: "PUT",
      body: JSON.stringify({ gpu_only: gpuOnly }),
    }),
  getAiInstall: () => request<AiInstallStatus>("/api/ai/install", { cache: "no-store" }),
  /** Start or resume downloading the AI program and models for one size. */
  installAi: (tier: AiTierId) =>
    request<AiInstallStatus>("/api/ai/install", {
      method: "POST",
      body: JSON.stringify({ tier }),
    }),
  pauseAiInstall: () => request<AiInstallStatus>("/api/ai/install", { method: "DELETE" }),
  /** Turn AI features off and delete what Axcess downloaded. */
  removeAi: () => request<void>("/api/ai", { method: "DELETE" }),
  copyMyModel,
  /** Run your own model (files copied in before) in the private AI service. */
  useMyModel: (model: string, imageAddon: string | null, sampling: Record<string, number> | null) =>
    request<AiPlan>("/api/ai/my-models/use", {
      method: "POST",
      body: JSON.stringify({ model, image_addon: imageAddon, sampling, confirm: true }),
    }),
  /** Whether AI fix suggestions are turned on and their local model is ready. */
  getSuggestionStatus: () =>
    request<SuggestionAvailability>("/api/suggestions/status", { cache: "no-store" }),
  /** Queue an AI fix suggestion for one occurrence. Nothing leaves this computer. */
  requestSuggestion: (scanId: number, kind: SuggestionOccurrenceKind, occurrenceId: number) =>
    request<SuggestionRecord>(`/api/scans/${scanId}/suggestions`, {
      method: "POST",
      body: JSON.stringify({ occurrence_kind: kind, occurrence_id: occurrenceId }),
    }),
  /** The newest suggestion for one occurrence, or null when there is none. */
  getLatestSuggestion: (scanId: number, kind: SuggestionOccurrenceKind, occurrenceId: number) =>
    request<SuggestionRecord | null>(
      `/api/scans/${scanId}/occurrences/${kind}/${occurrenceId}/suggestion`,
      { cache: "no-store" },
    ),
  cancelSuggestion: (scanId: number, suggestionId: number) =>
    request<SuggestionRecord>(`/api/scans/${scanId}/suggestions/${suggestionId}/cancel`, {
      method: "POST",
    }),
  setSuggestionFeedback: (
    scanId: number,
    suggestionId: number,
    feedback: SuggestionFeedback | null,
  ) =>
    request<SuggestionRecord>(`/api/scans/${scanId}/suggestions/${suggestionId}/feedback`, {
      method: "POST",
      body: JSON.stringify({ feedback }),
    }),
  /**
   * Rendered page + DOM for the Page/DOM inspector. Serves the rendered
   * document persisted at scan time when present; otherwise re-renders the
   * one recorded page live (a fresh fetch, so it must not be cached).
   * Refuses running/failed/interrupted scans, protected reports, and targets
   * outside the scan's scope. Nothing is stored by this call.
   */
  /**
   * Absolute address of a saved copy's CSS (`SavedStyles.url`). Absolute,
   * because the copy carries the scanned site's `<base href>`, against which
   * a root-relative URL would point at the site instead of this app.
   */
  savedStylesUrl: (path: string) => new URL(path, window.location.origin).href,
  getPageInspection: (scanId: number, pageId: number, stateKey?: string | null) =>
    request<PageInspection>(
      `/api/scans/${scanId}/pages/${pageId}/inspect${
        stateKey ? `?state=${encodeURIComponent(stateKey)}` : ""
      }`,
      { cache: "no-store" },
    ),
  scopePreview: (url: string, wholeHost: boolean, startAt = "") => {
    const params = new URLSearchParams({ url });
    if (wholeHost) params.set("whole_host", "1");
    if (startAt.trim()) params.set("start_at", startAt.trim());
    return request<ScopePreview>(`/api/scope-preview?${params}`);
  },
  createScan: (payload: NewScanPayload) =>
    request<CreateScanResult>("/api/scans", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  /**
   * Create an authorized protected-scan draft. This request contains scope
   * and acknowledgement metadata only, never browser/session credentials.
   * The auditor completes 1FA/MFA later in the paired local companion.
   */
  createProtectedScan: (payload: ProtectedScanPayload) =>
    request<ProtectedScanCreateResponse>("/api/protected-scans", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  /**
   * An opaque identity partition for protected browser cache isolation.
   * Never persist this response; it is refreshed on mount, focus, and a
   * short bounded interval by ``useProtectedIdentityContext``.
   */
  getProtectedIdentityContext: () =>
    request<ProtectedIdentityContextResponse>("/api/protected-scans/identity-context", {
      cache: "no-store",
    }),
  /** Non-secret protected-scan status / retention metadata. */
  getProtectedScan: (id: number) =>
    request<ProtectedScanRecord>(`/api/protected-scans/${id}`),
  listProtectedScans: () => request<ProtectedScansResponse>("/api/protected-scans"),
  getProtectedIssueIndex: (scanId: number) =>
    request<ProtectedIssueIndexResponse>(`/api/protected-scans/${scanId}/issue-index`),
  /**
   * Protected reports retain only manual outcomes. The server never returns
   * or accepts a rationale, page link, evidence URL, or evidence note here.
   */
  getProtectedManualChecks: (scanId: number) =>
    request<ProtectedManualChecksResponse>(
      `/api/protected-scans/${scanId}/manual-checks`,
    ),
  updateProtectedManualCheck: (
    scanId: number,
    criterion: string,
    payload: { outcome: ManualOutcome },
  ) =>
    request(
      `/api/protected-scans/${scanId}/manual-checks/${encodeURIComponent(criterion)}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
    ),
  /**
   * Create one scan-bound companion enrollment. The code in the response is
   * intentionally available only from this POST response; the UI never
   * retrieves or copies it automatically.
   */
  createProtectedAgentEnrollment: (scanId: number, certificateFingerprint: string) =>
    request<ProtectedAgentEnrollmentResponse>(
      `/api/protected-scans/${scanId}/agent-enrollments`,
      {
        method: "POST",
        body: JSON.stringify({ certificate_fingerprint: certificateFingerprint }),
      },
    ),
  /** Safe re-run command for the already paired companion; never a pairing secret. */
  getProtectedCompanion: (scanId: number) =>
    request<ProtectedCompanionStatusResponse>(
      `/api/protected-scans/${scanId}/companion`,
    ),
  /** Ask a paired companion to open its headed browser for manual sign-in. */
  startProtectedCompanion: (scanId: number) =>
    request<ProtectedCompanionStartResponse>(
      `/api/protected-scans/${scanId}/companion-start`,
      { method: "POST" },
    ),
  /** Answers with the record alone. `getProtectedScan` has the counts too. */
  stopProtectedScan: (scanId: number) =>
    request<Omit<ProtectedScanRecord, "progress" | "left_out">>(
      `/api/protected-scans/${scanId}/stop`,
      { method: "POST" },
    ),
  /** Explicit, identity-protected download of the minimal redacted summary. */
  downloadProtectedRedactedExport,
  /** Name, size and draft state of each file the Export panel offers. */
  getExportOptions: (scanId: number, redact = false) =>
    request<ExportOptions>(`/api/scans/${scanId}/exports${redact ? "?redact=true" : ""}`),
  downloadExport,
  /**
   * Continue a report that is not finished, with its own settings (409 when
   * it has nothing left to scan, or another scan is running). A report whose
   * start address had a user name and password needs them again in
   * `signIn` (422 without them).
   */
  continueScan: (id: number, signIn?: ContinueScanSignIn, choices?: ContinueScanChoices) =>
    request<ContinueScanResult>(`/api/scans/${id}/continue`, {
      method: "POST",
      ...(signIn || choices ? { body: JSON.stringify({ ...choices, ...signIn }) } : {}),
    }),
  cancelScan: (id: number) =>
    request<{ ok: boolean; stopped: boolean }>(`/api/scans/${id}/cancel`, { method: "POST" }),
  /** Let a scan that waits at a bot check go on, and not wait at another. */
  skipBotChecks: (id: number) =>
    request<{ ok: boolean; skipped: boolean }>(`/api/scans/${id}/bot-check/skip`, { method: "POST" }),
  /** The scan running now and the scans waiting to start after it. */
  getScanQueue: () => request<ScanQueue>("/api/scan-queue"),
  /** Take a scan out of the line before it starts. 404 once it started. */
  cancelWaitingScan: (waitingId: number) =>
    request<{ ok: boolean; cancelled: number }>(`/api/scan-queue/${waitingId}/cancel`, { method: "POST" }),
  /**
   * Permanently delete a scan and its findings/pages/jobs. Backend refuses
   * (409) if the scan is currently running, caller must `cancelScan` first.
   * Idempotent at the UI layer because we invalidate ["scans"] after.
   */
  deleteScan: (id: number) =>
    request<{ ok: boolean; deleted_scan_id: number }>(`/api/scans/${id}`, {
      method: "DELETE",
    }),
  /**
   * Image-of-text findings grouped by `(classification, alt_adequacy)`.
   * Each group's findings share one remediation hint, same key the
   * `rules/remediation.yaml` rule book uses. Optional `status` filter
   * narrows to a single triage state.
   */
  getGroupedFindings: (scanId: number, status?: FindingStatus | "") => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    return request<GroupedFindingsResponse>(
      `/api/scans/${scanId}/findings/grouped?${params}`,
    );
  },
  listFindings: (scanId: number, filter: FindingsFilter) => {
    const params = new URLSearchParams();
    params.set("page", String(filter.page));
    params.set("page_size", String(filter.page_size));
    if (filter.severity) params.set("severity", filter.severity);
    if (filter.status) params.set("status", filter.status);
    if (filter.classification) params.set("classification", filter.classification);
    if (filter.q) params.set("q", filter.q);
    return request<FindingsPage>(`/api/scans/${scanId}/findings?${params}`);
  },
  /** One page of one group of the report's images (the Images tab). */
  /** One image of the report, and every page it appears on (up to 2,000). */
  getReportImage: (scanId: number, imageId: number) =>
    request<ReportImageDetail>(`/api/scans/${scanId}/images/${imageId}`),
  listReportImages: (scanId: number, filter: ReportImagesFilter) => {
    const params = new URLSearchParams();
    params.set("group", filter.group);
    if (filter.verdict) params.set("verdict", filter.verdict);
    if (filter.q) params.set("q", filter.q);
    params.set("limit", String(filter.limit));
    params.set("offset", String(filter.offset));
    return request<ReportImagesResponse>(`/api/scans/${scanId}/images?${params}`);
  },
  /**
   * Ask the local model about one image's alt text. A person's explicit
   * request; the server saves the answer and returns the image's new row.
   */
  checkImageAlt: (scanId: number, imageId: number) =>
    request<ReportImage>(`/api/scans/${scanId}/images/${imageId}/alt-check`, {
      method: "POST",
    }),
  /**
   * "Suggest alt text for all images": where it stands for this report.
   * Never cached by the browser: the card asks again every few seconds
   * while a run works.
   */
  getAltCheckAll: (scanId: number) =>
    request<AltCheckAllStatus>(`/api/scans/${scanId}/images/alt-check-all`, { cache: "no-store" }),
  /** Start it. A person's explicit request; the work goes on in the server. */
  startAltCheckAll: (scanId: number) =>
    request<AltCheckAllStatus>(`/api/scans/${scanId}/images/alt-check-all`, { method: "POST" }),
  /** Stop it. The suggestions written so far stay saved. */
  stopAltCheckAll: (scanId: number) =>
    request<AltCheckAllStatus>(`/api/scans/${scanId}/images/alt-check-all/cancel`, {
      method: "POST",
    }),
  downloadImagesZip,
  downloadScanPagesCsv,
  getFinding: (id: number) => request<FindingDetail>(`/api/findings/${id}`),
  setStatus: (id: number, status: FindingStatus, rationale?: string) =>
    request<{ status: FindingStatus }>(`/api/findings/${id}/status`, {
      method: "POST",
      body: JSON.stringify({ status, rationale }),
    }),
  getDiff: (currentId: number, compareToId: number) =>
    request<DiffReport>(
      `/api/scans/${currentId}/diff?compare_to=${compareToId}`,
    ),
  getComparison: (scanId: number, filter: {
    compare_to?: number;
    category?: ComparisonCategory | "";
    pipeline?: string;
    page?: number;
    page_size?: number;
  } = {}) => {
    // Settings > Rows per page, like every table in the app (10 by default).
    const params = new URLSearchParams({
      page: String(filter.page ?? 1),
      page_size: String(filter.page_size ?? 10),
    });
    if (filter.compare_to !== undefined) params.set("compare_to", String(filter.compare_to));
    if (filter.category) params.set("category", filter.category);
    if (filter.pipeline) params.set("pipeline", filter.pipeline);
    return request<ComparisonReport>(`/api/scans/${scanId}/comparison?${params}`);
  },
  /** Every compared issue group in one response: the page sorts and filters them. */
  getFullComparison: (scanId: number, compareTo?: number) =>
    api.getComparison(scanId, { compare_to: compareTo, page_size: COMPARISON_MAX_ROWS }),
  getSiteHistory: (scanId: number) =>
    request<SiteHistory>(`/api/scans/${scanId}/history`),
  /**
   * Per-scan WCAG DOM-engine roll-up: source-attributed coverage + counts
   * by SC, level, and impact. Empty arrays are valid when no selected engine
   * produced a retained finding.
   */
  getA11yRollup: (scanId: number) =>
    request<A11yRollup>(`/api/scans/${scanId}/a11y`),
  /**
   * Per-rule rollup, the actionable cut. Where `getA11yRollup`
   * groups by WCAG SC (the reporting axis), this groups by engine and
   * `rule_id` (the fixing axis): one CSS class fails contrast on
   * 800 pages → one group of 800, ready for one bulk-status decision.
   */
  getA11yByRule: (scanId: number, status?: FindingStatus | "") => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    return request<A11yByRuleResponse>(
      `/api/scans/${scanId}/a11y/by-rule?${params}`,
    );
  },
  /** One page of a rule's rows, by their ids. */
  getA11yByRuleFindings: (scanId: number, ids: number[]) => {
    const params = new URLSearchParams(ids.map((id) => ["ids", String(id)]));
    return request<{ findings: A11yRuleGroupFinding[] }>(
      `/api/scans/${scanId}/a11y/by-rule/findings?${params}`,
    );
  },
  /**
   * Drill-down list of individual axe violations for one WCAG SC.
   * Pass `null` (or omit) to get findings with no SC mapping,
   * axe's best-practice rules land there. The server treats an
   * empty-string query param as "SC IS NULL," so we have to
   * distinguish: undefined → no filter, null → best-practice only.
   *
   * ``status`` narrows to a single triage state; pass "" for
   * "all statuses." ``limit`` and ``offset`` say which rows.
   */
  getA11yFindings: (
    scanId: number,
    wcagSc: string | null | undefined,
    { status, limit, offset }: { status: FindingStatus | ""; limit: number; offset: number },
  ) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (wcagSc !== undefined) params.set("wcag_sc", wcagSc ?? "");
    if (status) params.set("status", status);
    return request<A11yDrillPage>(`/api/scans/${scanId}/a11y/findings?${params}`);
  },
  /**
   * Update an axe finding's triage status. Mirrors `setStatus` for the
   * image-of-text findings; same status enum, separate table.
   */
  setA11yStatus: (id: number, status: FindingStatus, rationale?: string) =>
    request<{ status: FindingStatus; updated: number; scan_id: number; page_id: number }>(
      `/api/a11y-findings/${id}/status`,
      {
        method: "POST",
        body: JSON.stringify({ status, rationale }),
      },
    ),
  /**
   * Bulk-update a set of image-of-text findings to the same status.
   * The natural call site is the grouped-by-issue view: every finding
   * in a group shares one fix, so one POST replaces N per-row calls.
   * Returns `{status, updated}`, the count is how many DB rows
   * changed (≤ length of finding_ids; ids that don't exist are dropped
   * silently in SQL).
   */
  bulkSetStatus: (findingIds: number[], status: FindingStatus, rationale?: string) =>
    request<{ status: FindingStatus; updated: number }>(
      "/api/findings/bulk-status",
      {
        method: "POST",
        body: JSON.stringify({ finding_ids: findingIds, status, rationale }),
      },
    ),
  bulkSetA11yStatus: (findingIds: number[], status: FindingStatus, rationale?: string) =>
    request<{ status: FindingStatus; updated: number }>(
      "/api/a11y-findings/bulk-status",
      {
        method: "POST",
        body: JSON.stringify({ finding_ids: findingIds, status, rationale }),
      },
    ),
  /**
   * Per-issue detail, Siteimprove-style "page 2".
   * Includes the IssueRow header data + every page that contributes
   * findings to this issue + the YAML-sourced description / fix /
   * verify content. The pages list is server-sorted; pass `sort` to
   * change the order.
   */
  getIssueDetail: (
    scanId: number,
    issueKey: string,
    sort: string = "occurrences_desc",
  ) => {
    const params = new URLSearchParams();
    params.set("sort", sort);
    return request<IssueDetail>(
      `/api/scans/${scanId}/issues/${encodeURIComponent(issueKey)}?${params}`,
    );
  },
  /**
   * Unified Issues table, one row per issue across both pipelines: every
   * row, which the screens filter and sort (routes/Issues.tsx). The route's
   * own filters are for the `axcess` command and AI agents.
   */
  listIssues: (scanId: number) => request<IssuesResponse>(`/api/scans/${scanId}/issues?numbers=false`),
  /**
   * Coverage & feature tracker data, what's shipped vs. planned across
   * every detection pipeline. Served from the same source of truth as
   * docs/coverage-tracker.md (coverage_status.py), so the page can't
   * drift from the code.
   */
  getTracking: () => request<TrackingData>("/api/tracking"),
  /** What Axcess checks for each WCAG criterion, built from its own code. */
  getCoverageChecks: (version: WcagVersion) =>
    request<CoverageChecks>(`/api/coverage/checks?version=${encodeURIComponent(version)}`),
  /**
   * What Axcess found, counted on request from this computer's completed
   * reports: across the most recent ones, or one report.
   */
  getCoverageFound: (scanId?: number) =>
    request<CoverageFound>(scanId ? `/api/coverage/found?scan_id=${scanId}` : "/api/coverage/found"),
};

/**
 * A document's first-page picture, for <img src=…> (has_thumbnail rows only):
 * ``small`` for the Documents table's 72 by 48 box, ``large`` for its own page.
 */
export const documentThumbnailUrl = (
  scanId: number,
  fileId: number,
  size: "small" | "large" = "large",
): string => `/api/scans/${scanId}/documents/${fileId}/thumbnail${size === "small" ? "?size=small" : ""}`;

/** Direct URL (bypass fetch) for image blobs, used in <img src=…>. */
export const blobUrl = (contentHash: string): string =>
  `/blobs/${contentHash}`;

/**
 * Fetch the Images tab's ZIP and hand it to the browser to save, the way
 * Export report does (downloadExport): a plain download link was ignored in
 * some windows (the developer's report, 2026-11-13), and fetching lets the
 * page say it is working and show an error in words.
 */
/**
 * Fetch one file and save it, then say what arrived: its name and size.
 *
 * ``fetch`` rather than a plain link, so a refusal or a server error reaches
 * the page as text (ApiError) instead of being saved as the file. Used by
 * every per-view download button (components/FileDownload.tsx).
 */
async function downloadFile(url: string, fallbackName: string): Promise<DownloadedFile> {
  const res = await fetch(url, { credentials: "same-origin", cache: "no-store" });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new ApiError(res.status, apiErrorMessage(res.status, body));
  }
  const blob = await res.blob();
  const filename = dispositionFilename(res.headers.get("Content-Disposition")) ?? fallbackName;
  saveBlob(blob, filename);
  return { filename, sizeBytes: blob.size };
}

/** What a download saved: the file name and its size in bytes. */
export interface DownloadedFile {
  filename: string;
  sizeBytes: number;
}

function downloadImagesZip(scanId: number): Promise<DownloadedFile> {
  return downloadFile(imagesZipUrl(scanId), `report-${scanId}-images.zip`);
}

/** Every page a report visited, as CSV, in the order the list is sorted by. */
function downloadScanPagesCsv(scanId: number, sort: ScanPagesSort): Promise<DownloadedFile> {
  return downloadFile(scanPagesCsvUrl(scanId, sort), `report-${scanId}-pages-visited.csv`);
}

/** Download URL for the Pages visited list as CSV (``pages_csv.py``). */
export const scanPagesCsvUrl = (scanId: number, sort: ScanPagesSort): string =>
  `/api/scans/${scanId}/pages/export.csv?${new URLSearchParams({ sort })}`;

/** Download URL for the Images tab's ZIP: pictures in folders by group and verdict, and a sheet. */
export const imagesZipUrl = (scanId: number): string => `/api/scans/${scanId}/images/export.zip`;

/**
 * Download URL for a scan export; incomplete reports require explicit draft
 * acknowledgement. ``redact`` asks for the redacted copy, with likely private
 * details replaced by "[redacted]" (best effort, export only).
 */
export const exportUrl = (
  scanId: number,
  format: string,
  acknowledgedDraft = false,
  redact = false,
): string => {
  const params = new URLSearchParams();
  if (acknowledgedDraft) params.set("draft", "acknowledged");
  if (redact) params.set("redact", "true");
  const query = params.toString();
  return `/api/scans/${scanId}/export/${format}${query ? `?${query}` : ""}`;
};

/** Start only Axcess's private, isolated service after a deliberate button press. */
export function startAiRuntime(): Promise<import("./types").AiRuntimeStartResponse> {
  return request("/api/ai/runtime/start", {
    method: "POST",
    body: JSON.stringify({ confirm: true }),
  });
}

export function getAiRuntime(): Promise<import("./types").AiRuntimeStatus> {
  return request("/api/ai/runtime", { cache: "no-store" });
}
