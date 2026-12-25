import React from "react";
import ReactDOM from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App, { Screens } from "./App";
import ScreenProblem from "./components/ScreenProblem";
import { getPreferences } from "./hooks/usePreferences";
import { keepOpenReports } from "./hooks/reportRefresh";
import { applyPreferences } from "./lib/preferences";
import { installPaneHistory } from "./lib/framed";
import "./styles.css";

// Settings (theme, text size, contrast...) go onto <html> before the first
// render, so a dark-theme reader never sees a flash of the light one.
applyPreferences(getPreferences());

// Defaults for every query and every save in the app. These are the app's main
// data-fetching knobs, so they are worth stating rather than leaving to be
// inferred:
//
//   networkMode           Whether a request waits while the browser says that
//                         this computer is offline, so has no network at all. A
//                         server on this computer needs none: ask it anyway
//                         ("always"). By default the library holds every request
//                         back, and no screen can tell. Reports said "No reports
//                         yet", and a running scan never came to say that it
//                         waits for the connection.
//                         A server on another computer (docs/hosting.md) is out
//                         of reach then, so there the library's way stays: an
//                         open report stays open, and loads again when the
//                         network is back. With "always" the first failed
//                         refresh took the report's place, and the reader lost
//                         theirs.
//                         A save is sent at once everywhere, so that a failed
//                         one says so. Held back, "Save status" did nothing,
//                         said nothing, and the change was lost with the window
//                         (W3C COGA, "Making Content Usable", patterns "Provide
//                         Feedback" and "Avoid Data Loss and Timeouts",
//                         https://www.w3.org/TR/coga-usable/).
//   retry: 1              The API is local. A failure is usually a real error
//                         worth showing, not a flaky network worth hiding, so
//                         retry once and then surface it.
//   staleTime: 5_000      Report data is immutable once a scan completes; the
//                         5s window mainly stops sibling components mounting
//                         in the same tick from each fetching the same record.
//   refetchOnWindowFocus  Off. Alt-tabbing back to a long issue table should
//                         not reload it under the reader.
//
// Views that need fresher data than this set their own options. ScanDetail
// polls while a scan is running, and the protected identity context opts out
// of caching entirely.
const SERVER_ON_THIS_COMPUTER = ["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname);
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      networkMode: SERVER_ON_THIS_COMPUTER ? "always" : "online",
      retry: 1,
      staleTime: 5_000,
      refetchOnWindowFocus: false,
    },
    mutations: { networkMode: "always" },
  },
});
keepOpenReports(queryClient);

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root container");

// As a panel of Compare reports, this document keeps its own history, so the
// router must find it in place before it is created (lib/framed.ts says why).
// Outside a panel this does nothing.
installPaneHistory();

// A page opened by its address gets a key of its own, as each page the router
// opens has. The router calls them all "default", so their places were kept
// under one name (useScrollRestoration), those in the panels of Compare reports
// too, and Back went to the place of another page. The key is in history.state:
// it stays with the page through a reload, and through Back from another site.
// Before the router is created, which reads it.
const opened = window.history.state as { key?: string } | null;
if (!opened?.key) {
  window.history.replaceState({ ...opened, key: Math.random().toString(36).slice(2, 10) }, "");
}

// Match Vite's `base`, production bundle is served under /app/, dev is /.
const BASENAME = import.meta.env.PROD ? "/app" : "/";

// A data router with one route that matches every address and draws App,
// whose own <Routes> do the matching as before. Data mode is what lets a
// page hold a navigation and ask first (useBlocker): the page inspector asks
// before it is left with notes not saved yet (UnsavedReviewsGuard). One
// catch-all route is React Router's way to adopt it without moving the
// route table (https://reactrouter.com/upgrading/router-provider). It was a
// <BrowserRouter> until 2026-12-15. Created after installPaneHistory, so a
// Compare reports panel's router reads the panel's own history.
//
// App draws the shell, and the screens are its child route with an error
// screen of their own. So a screen that cannot be drawn leaves the menu in
// place (ScreenProblem.tsx). The outer error screen is for the shell itself.
const router = createBrowserRouter(
  [
    {
      element: <App />,
      errorElement: (
        <main id="main" tabIndex={-1} className="ax-page min-h-screen p-6">
          <ScreenProblem />
        </main>
      ),
      children: [{ path: "*", element: <Screens />, errorElement: <ScreenProblem /> }],
    },
  ],
  { basename: BASENAME },
);

ReactDOM.createRoot(root).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </React.StrictMode>,
);
