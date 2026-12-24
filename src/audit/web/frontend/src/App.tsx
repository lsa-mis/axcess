/**
 * The route table.
 *
 * Every route is `lazy`, so a screen's code is fetched when it is first
 * visited rather than in the entry bundle. The one Suspense boundary around
 * the whole table is deliberate: a per-route boundary would replace the
 * shell chrome on each navigation, and the shell is what makes a report
 * feel like one place.
 *
 * Report routes are wrapped in ProtectedReportGate. The gate resolves
 * whether a report is protected before its children mount, and sends
 * protected reports to their own workflow, which has permission-aware
 * navigation and no export controls. The protected routes themselves are
 * not wrapped: they are that workflow, and wrapping them would redirect
 * them to themselves.
 *
 * The redirects at the bottom keep links people already have working.
 * Review, manual-checks and handoff were separate screens before the
 * Issues table absorbed them; /scans/protected/new was a separate form
 * before protected scans became a mode of the one New scan form. They are
 * cheap to keep and the alternative is a 404 on a bookmark.
 */
import { lazy, Suspense, useDeferredValue, type ReactNode } from "react";
import { Navigate, Outlet, Route, Routes, useLocation, useParams } from "react-router";
import AppShell from "./components/AppShell";
import ProtectedReportGate from "./components/ProtectedReportGate";
import AiWelcomeGate from "./components/AiWelcomeGate";
import StatusReasonDialog from "./components/StatusReasonDialog";
import { StatusMessage } from "./components/ui";

const A11yRoute = lazy(() => import("./routes/A11y"));
const A11yByRuleRoute = lazy(() => import("./routes/A11yByRule"));
const IssueDetailRoute = lazy(() => import("./routes/IssueDetail"));
const IssuePagesRoute = lazy(() => import("./routes/IssuePages"));
const IssuePageScreenshotsRoute = lazy(() => import("./routes/IssuePageScreenshots"));
const IssuesRoute = lazy(() => import("./routes/Issues"));
const ImagesRoute = lazy(() => import("./routes/Images"));
// One image of the Images tab: its facts and every page it appears on.
const ImageDetailRoute = lazy(() => import("./routes/ImageDetail"));
const ScansRoute = lazy(() => import("./routes/Scans"));
const ScanDetailRoute = lazy(() => import("./routes/ScanDetail"));
const NewScanRoute = lazy(() => import("./routes/NewScan"));
const ProtectedCompanionRoute = lazy(() => import("./routes/ProtectedCompanion"));
const ProtectedManualChecksRoute = lazy(() => import("./routes/ProtectedManualChecks"));
const ProtectedIssueIndexRoute = lazy(() => import("./routes/ProtectedIssueIndex"));
const FindingsRoute = lazy(() => import("./routes/Findings"));
const GroupedFindingsRoute = lazy(() => import("./routes/GroupedFindings"));
const FindingDetailRoute = lazy(() => import("./routes/FindingDetail"));
// Compare reports, two reports side by side; What changed, the comparison
// table it links to (both say why they are two pages).
const CompareReportsRoute = lazy(() => import("./routes/CompareReports"));
const WhatChangedRoute = lazy(() => import("./routes/Compare"));
const TrackingRoute = lazy(() => import("./routes/Tracking"));
const CoverageRoute = lazy(() => import("./routes/Coverage"));
const PageEvidenceRoute = lazy(() => import("./routes/PageEvidence"));
// Every page a report visited; the summary's "Pages visited" links here.
const PagesVisitedRoute = lazy(() => import("./routes/PagesVisited"));
// The files a report's pages link to, the report's third tab.
const DocumentsRoute = lazy(() => import("./routes/Documents"));
const DocumentDetailRoute = lazy(() => import("./routes/DocumentDetail"));
const InspectorRoute = lazy(() => import("./routes/Inspector"));
const AboutRoute = lazy(() => import("./routes/About"));
const SettingsRoute = lazy(() => import("./routes/Settings"));
const AiSetupRoute = lazy(() => import("./routes/AiSetup"));
const AiWelcomeRoute = lazy(() => import("./routes/AiWelcome"));
const NotFoundRoute = lazy(() => import("./routes/NotFound"));

/** Every screen, by address. A child route of App (main.tsx says why). */
export function Screens() {
  return (
        <Routes>
        {/* The Dashboard (routes/Dashboard.tsx) is hidden for now: Reports
            is the landing page and leads with the most recent scan. */}
        <Route path="/" element={<Navigate replace to="/scans" />} />
        <Route path="/scans" element={<ScansRoute />} />
        <Route path="/scans/new" element={<NewScanRoute />} />
        <Route path="/scans/protected/new" element={<LegacyProtectedNewRedirect />} />
        <Route path="/scans/:scanId/protected" element={<ProtectedCompanionRoute />} />
        <Route path="/scans/:scanId/protected/manual-checks" element={<ProtectedManualChecksRoute />} />
        <Route path="/scans/:scanId/protected/issues" element={<ProtectedIssueIndexRoute />} />
        <Route path="/scans/:scanId" element={<ProtectedReportGate><ScanDetailRoute /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/review" element={<ProtectedReportGate><LegacyReportRedirect /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/manual-checks" element={<ProtectedReportGate><LegacyReportRedirect /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/handoff" element={<ProtectedReportGate><LegacyReportRedirect /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/pages" element={<ProtectedReportGate><PagesVisitedRoute /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/pages/:pageId" element={<ProtectedReportGate><PageEvidenceRoute /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/pages/:pageId/inspect" element={<ProtectedReportGate><InspectorRoute /></ProtectedReportGate>} />
        <Route path="/scans/:scanId/issues" element={<ProtectedReportGate><IssuesRoute /></ProtectedReportGate>} />
        <Route
          path="/scans/:scanId/issues/:issueKey"
          element={<ProtectedReportGate><IssueDetailRoute /></ProtectedReportGate>}
        />
        <Route
          path="/scans/:scanId/issues/:issueKey/pages"
          element={<ProtectedReportGate><IssuePagesRoute /></ProtectedReportGate>}
        />
        <Route
          path="/scans/:scanId/issues/:issueKey/pages/:pageId/screenshots"
          element={<ProtectedReportGate><IssuePageScreenshotsRoute /></ProtectedReportGate>}
        />
        <Route path="/scans/:scanId/findings" element={<ProtectedReportGate><FindingsRoute /></ProtectedReportGate>} />
        <Route
          path="/scans/:scanId/findings/grouped"
          element={<ProtectedReportGate><GroupedFindingsRoute /></ProtectedReportGate>}
        />
        <Route path="/scans/:scanId/a11y" element={<ProtectedReportGate><A11yRoute /></ProtectedReportGate>} />
        <Route
          path="/scans/:scanId/a11y/by-rule"
          element={<ProtectedReportGate><A11yByRuleRoute /></ProtectedReportGate>}
        />
        <Route path="/scans/:scanId/images" element={<ProtectedReportGate><ImagesRoute /></ProtectedReportGate>} />
        <Route
          path="/scans/:scanId/images/:imageId"
          element={<ProtectedReportGate><ImageDetailRoute /></ProtectedReportGate>}
        />
        <Route path="/scans/:scanId/compare" element={<ProtectedReportGate><CompareReportsRoute /></ProtectedReportGate>} />
        <Route
          path="/scans/:scanId/compare/changes"
          element={<ProtectedReportGate><WhatChangedRoute /></ProtectedReportGate>}
        />
        <Route path="/scans/:scanId/documents" element={<ProtectedReportGate><DocumentsRoute /></ProtectedReportGate>} />
        <Route
          path="/scans/:scanId/documents/:fileId"
          element={<ProtectedReportGate><DocumentDetailRoute /></ProtectedReportGate>}
        />
        <Route path="/scans/:scanId/diff" element={<LegacyDiffRedirect />} />
        <Route path="/findings/:findingId" element={<FindingDetailRoute />} />
        <Route path="/tracking" element={<TrackingRoute />} />
        <Route path="/coverage" element={<CoverageRoute view="checks" />} />
        <Route path="/coverage/found" element={<CoverageRoute view="found" />} />
        <Route path="/about" element={<AboutRoute />} />
        <Route path="/settings" element={<SettingsRoute />} />
        <Route path="/settings/ai" element={<AiSetupRoute />} />
        <Route path="/welcome/ai" element={<AiWelcomeRoute />} />
        <Route path="*" element={<NotFoundRoute />} />
        </Routes>
  );
}

const loadingPage = <StatusMessage className="py-8 text-sm text-fg-muted">Loading page…</StatusMessage>;

/**
 * Shows the first screen in a window as soon as its code is here.
 *
 * A screen opened by its address (Axcess starting, a reload, a new tab, a
 * panel of Compare reports) has no code yet. Left to Suspense alone, React
 * showed "Loading page…" and then held the screen back until that message had
 * been up for 300 ms, though the code takes about 10 ms from a server on this
 * computer. A value that starts out false and is then deferred draws the same
 * message as ordinary content first, and React replaces ordinary content when
 * the screen is ready, however soon that is. A slow server still gets the
 * message for as long as the code takes.
 *
 * Links inside Axcess never waited: the router keeps the old screen up until
 * the new one is ready. Report screens wait for their record too, and
 * ProtectedReportGate does the same for them. Rejected: drawing nothing until
 * the code is here, which leaves an empty window on a slow server (W3C COGA,
 * "Making Content Usable", https://www.w3.org/TR/coga-usable/, paraphrased:
 * give people feedback on what is happening).
 */
function FirstScreen({ children }: { children: ReactNode }) {
  const mayOpen = useDeferredValue(true, false);
  return mayOpen ? children : loadingPage;
}

export default function App() {
  return (
    <AppShell>
      <AiWelcomeGate>
      <Suspense fallback={loadingPage}>
        <FirstScreen>
          <Outlet />
        </FirstScreen>
      </Suspense>
      </AiWelcomeGate>
      {/* Opens over whichever screen is about to save a status (its comment
          says why there is one, and here). */}
      <StatusReasonDialog />
    </AppShell>
  );
}

function LegacyReportRedirect() {
  const { scanId } = useParams<{ scanId: string }>();
  return <Navigate replace to={`/scans/${scanId}/issues`} />;
}

/**
 * "Verify changes" became Compare reports, and on 2026-10-29 its table moved
 * to What changed; a saved link keeps its baseline and lands on that table.
 */
function LegacyDiffRedirect() {
  const { scanId } = useParams<{ scanId: string }>();
  const { search } = useLocation();
  const compareTo = new URLSearchParams(search).get("compare_to");
  return <Navigate replace to={`/scans/${scanId}/compare/changes${compareTo ? `?compare_to=${encodeURIComponent(compareTo)}` : ""}`} />;
}

function LegacyProtectedNewRedirect() {
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  params.set("mode", "login");
  return <Navigate replace to={`/scans/new?${params.toString()}`} />;
}
