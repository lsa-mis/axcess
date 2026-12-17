import { useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router";
import { useQueries } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { api } from "../api/client";
import { cn } from "../lib/cn";
import { ScanTag } from "./ui";
import { useScanQuery } from "../hooks/useScanQuery";
import { imageName } from "./ImageParts";

/**
 * The topbar's orientation line for everything under a report, and the only
 * breadcrumb trail on any page.
 *
 * ``Reports › app.codegra.de › Report #40 › Contrast (Minimum) › 12 affected
 * pages › Dashboard | Sage Campus``: where you are in the app, which site,
 * which of its reports you are reading (one site can have several; see the
 * comment on the site's crumb below), and the path from the report down to
 * this page. On the report's own views, Issues,
 * Images, Documents and Compare reports, the trail ends at the report: the
 * lit tab already says which view, and "Issues" as a crumb, a tab and a
 * heading was the same word three times on one screen. Images joined the
 * rule on 2026-11-16 (the developer's catch): it was added as a tab without
 * it, and its trail ended "Report #65 › Images" under an "Images" tab and
 * heading.
 *
 * Everything here is derived from the URL, so the trail is complete on the
 * first paint of a route rather than appearing once data lands. The scan
 * query only upgrades the report crumb from "Report [scan 46]" to the site itself,
 * and it shares ``["scan", id]`` with the routes below, a cache hit, not a
 * second request.
 */
const VIEWS: Array<[RegExp, string]> = [
  [/^\/scans\/\d+\/issues\/[^/]+\/pages\/\d+\/screenshots\/?$/, "Issue screenshots"],
  [/^\/scans\/\d+\/issues\/[^/]+\/pages\/?$/, "Pages"],
  [/^\/scans\/\d+\/issues\/[^/]+\/?$/, "Issue evidence"],
  [/^\/scans\/\d+\/issues\/?$/, "Issues"],
  [/^\/scans\/\d+\/images\/\d+\/?$/, "Image"],
  [/^\/scans\/\d+\/images\/?$/, "Images"],
  [/^\/scans\/\d+\/compare\/?$/, "Compare reports"],
  [/^\/scans\/\d+\/compare\/changes\/?$/, "What changed"],
  [/^\/scans\/\d+\/documents\/\d+\/?$/, "Document"],
  [/^\/scans\/\d+\/documents\/?$/, "Documents"],
  [/^\/scans\/\d+\/pages\/\d+\/inspect\/?$/, "Page inspector"],
  [/^\/scans\/\d+\/pages\/\d+\/?$/, "Page details"],
  [/^\/scans\/\d+\/pages\/?$/, "Pages visited"],
  [/^\/scans\/\d+\/findings\/grouped\/?$/, "Images, grouped by issue type"],
  [/^\/scans\/\d+\/findings\/?$/, "Images"],
  [/^\/scans\/\d+\/a11y\/by-rule\/?$/, "Rule check issues by rule"],
  [/^\/scans\/\d+\/a11y\/?$/, "Rule check issues by WCAG criterion"],
  [/^\/scans\/\d+\/?$/, "Report"],
];

/**
 * ``url`` without any ``user:password@`` in its address. A start address may
 * carry credentials for the crawler, and they are never shown: not in a
 * label, a tooltip or a confirmation. Mirrors ``strip_userinfo`` in
 * scan_settings.py, which does the same as text for an unparseable address.
 */
export function withoutUserinfo(url: string): string {
  return url.replace(/^([A-Za-z][A-Za-z0-9+.-]*:\/\/)[^/?#]*@/, "$1");
}

/** Strip the scheme and trailing slash, the host and path are the identity. */
export function siteLabel(seedUrl: string): string {
  return withoutUserinfo(seedUrl).replace(/^https?:\/\//, "").replace(/\/+$/, "");
}

/**
 * What a crumb names, when it names one thing rather than a view.
 *
 * Every crumb says *which* thing it leads to: an issue type by its title, a
 * page by its title, an issue type's page list by how many pages it has. A view name
 * ("Page inspector", "Pages") says what kind of screen is behind the link,
 * which the reader could already see; it does not say which one, and two
 * different pages read the same. The label is resolved from data the routes
 * already load, and until it lands the crumb holds a placeholder.
 */
export type CrumbSubject =
  | { kind: "issue"; scanId: number; key: string }
  | { kind: "issuePages"; scanId: number; key: string }
  | { kind: "issuePageScreenshots"; scanId: number; key: string; pageId: number }
  | { kind: "page"; scanId: number; pageId: number; view: "inspect" | "evidence" }
  | { kind: "document"; scanId: number; fileId: number }
  | { kind: "image"; scanId: number; imageId: number };

/** One link in the trail. `subject` is set when the label should name that thing. */
export type Crumb = { label: string; to: string; subject?: CrumbSubject };

/** An in-app absolute path, or null. `<Link to>` follows a full URL off-site,
 *  which would let a crafted link put an attacker's destination inside the
 *  app's own breadcrumb, so only absolute in-app paths are honoured. */
function inAppPath(to: string | null): string | null {
  if (!to || !to.startsWith("/") || to.startsWith("//")) return null;
  return to;
}

/** Split an in-app path into its pathname and query, dropping any hash. */
function splitPath(to: string): { pathname: string; params: URLSearchParams } {
  const [beforeHash] = to.split("#");
  const [pathname, query = ""] = beforeHash.split("?");
  return { pathname, params: new URLSearchParams(query) };
}

/** The pathname alone, so two links to the same view with different filters count as one crumb. */
function samePath(a: string, b: string): boolean {
  return splitPath(a).pathname.replace(/\/+$/, "") === splitPath(b).pathname.replace(/\/+$/, "");
}

/** Routes that belong in the trail but have no report behind them yet. */
const STANDALONE: Array<[RegExp, string]> = [[/^\/scans\/new\/?$/, "New scan"]];

export function reportRouteMatch(
  pathname: string,
): { scanId: number | null; view: string } | null {
  // New scan sits under /scans but has no report yet, so it carries no middle
  // crumb. It still belongs in the topbar: the trail is where orientation
  // lives in this app, and a page that draws its own breadcrumb above the
  // title puts the same information in two different places depending on which
  // route you are standing in.
  const standalone = STANDALONE.find(([pattern]) => pattern.test(pathname))?.[1];
  if (standalone) return { scanId: null, view: standalone };

  const scanId = Number(pathname.match(/^\/scans\/(\d+)(?:\/|$)/)?.[1]);
  if (!Number.isFinite(scanId)) return null;
  const view = VIEWS.find(([pattern]) => pattern.test(pathname))?.[1];
  return view ? { scanId, view } : null;
}

/**
 * The issue key in any route scoped to one issue, decoded, or null.
 *
 * ``/scans/:id/issues/:key`` and everything under it (its pages, a page's
 * screenshots) all belong to one issue, and the trail says so: the issue is a
 * level of the hierarchy, not a view name. On the issue's own route the chip
 * is its title — the reader can already see they are looking at evidence, what
 * the trail has to tell them is *which* issue.
 */
function issueScopeKey(pathname: string): string | null {
  const key = pathname.match(/^\/scans\/\d+\/issues\/([^/]+)(?:\/|$)/)?.[1];
  return key ? decodeURIComponent(key) : null;
}

/** The file ID in a route scoped to one document of the Documents tab, or null. */
function documentScopeId(pathname: string): number | null {
  const id = pathname.match(/^\/scans\/\d+\/documents\/(\d+)(?:\/|$)/)?.[1];
  return id ? Number(id) : null;
}

/** The image ID in a route scoped to one image of the Images tab, or null. */
function imageScopeId(pathname: string): number | null {
  const id = pathname.match(/^\/scans\/\d+\/images\/(\d+)(?:\/|$)/)?.[1];
  return id ? Number(id) : null;
}

/** The thing a route itself names, from its path alone. */
function subjectFor(pathname: string): CrumbSubject | undefined {
  const document = pathname.match(/^\/scans\/(\d+)\/documents\/(\d+)\/?$/);
  if (document) return { kind: "document", scanId: Number(document[1]), fileId: Number(document[2]) };
  const image = pathname.match(/^\/scans\/(\d+)\/images\/(\d+)\/?$/);
  if (image) return { kind: "image", scanId: Number(image[1]), imageId: Number(image[2]) };
  const page = pathname.match(/^\/scans\/(\d+)\/pages\/(\d+)(\/inspect)?\/?$/);
  if (page) {
    return {
      kind: "page",
      scanId: Number(page[1]),
      pageId: Number(page[2]),
      view: page[3] ? "inspect" : "evidence",
    };
  }
  const issue = pathname.match(
    /^\/scans\/(\d+)\/issues\/([^/]+)(?:\/(pages)(?:\/(\d+)\/screenshots)?)?\/?$/,
  );
  if (!issue) return undefined;
  const scanId = Number(issue[1]);
  const key = decodeURIComponent(issue[2]);
  if (issue[4]) return { kind: "issuePageScreenshots", scanId, key, pageId: Number(issue[4]) };
  if (issue[3]) return { kind: "issuePages", scanId, key };
  return { kind: "issue", scanId, key };
}

/** What a subject reads as before its data has loaded. */
function placeholderFor(subject: CrumbSubject): string {
  switch (subject.kind) {
    case "issue":
      return subject.key;
    case "issuePages":
      return "Affected pages";
    case "issuePageScreenshots":
      return `Screenshots on page ${subject.pageId}`;
    case "page":
      return subject.view === "inspect"
        ? `Page ${subject.pageId}`
        : `Page details for page ${subject.pageId}`;
    case "document":
      return "Document";
    case "image":
      return "Image";
  }
}

/** Deepest chain of `?back=` links the trail will unwind before giving up. */
const MAX_DEPTH = 12;

/**
 * Every crumb between the report and a location, root first, then the
 * location itself as the last entry.
 *
 * The trail used to read a single `?origin=&back=` pair and stop, so any
 * drill-down deeper than one step lost its middle: Issues › issue › its pages
 * › the inspector showed as ``Pages with this issue › Page inspector`` with
 * no way back to the issue or the list. Now the chain is unwound: `back` is
 * itself an in-app path, and if it carries its own `?origin=&back=` that is
 * where *it* was opened from, and so on up to the report. Every step the
 * reader actually took is a crumb, however deep they went.
 *
 * Two more sources fill any gap a link did not carry. A route scoped to one
 * issue proves its parents from the path alone (the issue list, then the
 * issue), so a bookmark or deep link lands with the whole trail. And the
 * inspector's `?contextTo=` names the issue or finding it is outlining, so a
 * page opened straight from the issue list still shows the issue between the
 * list and the page. Anything already in the chain is not added twice.
 */
function trailFor(
  pathname: string,
  params: URLSearchParams,
  depth = 0,
  seen: string[] = [],
): Crumb[] {
  const match = reportRouteMatch(pathname);
  const scanId = match?.scanId ?? null;
  const chain: Crumb[] = [];
  const add = (crumb: Crumb) => {
    if (!chain.some((existing) => samePath(existing.to, crumb.to))) chain.push(crumb);
  };

  // 1. The view this one was opened from, and everything it was opened from.
  const originLabel = params.get("origin");
  const back = inAppPath(params.get("back"));
  if (originLabel && back && depth < MAX_DEPTH && !seen.includes(back)) {
    const parent = splitPath(back);
    const parentTrail = trailFor(parent.pathname, parent.params, depth + 1, [...seen, back]);
    if (parentTrail.length > 0) {
      // The link that opened this view named it; that name wins over the
      // generic view name, but a crumb with a subject still resolves to it.
      const last = parentTrail[parentTrail.length - 1];
      parentTrail[parentTrail.length - 1] = { ...last, label: originLabel, to: back };
      parentTrail.forEach(add);
    } else {
      add({ label: originLabel, to: back });
    }
  }

  // 2. What the path proves: an issue-scoped route sits under the list and the issue.
  const issueKey = issueScopeKey(pathname);
  const onIssueItself = match?.view === "Issue evidence";
  if (issueKey && scanId != null) {
    add({ label: "Issues", to: `/scans/${scanId}/issues` });
    if (!onIssueItself) {
      add({
        label: issueKey,
        to: `/scans/${scanId}/issues/${encodeURIComponent(issueKey)}`,
        subject: { kind: "issue", scanId, key: issueKey },
      });
    }
  }

  // 2b. A document's page sits under the Documents tab, and an image's page
  // under the Images tab, as an issue type's record sits under Issues, so a
  // bookmark still shows the way back.
  if (documentScopeId(pathname) != null && scanId != null) {
    add({ label: "Documents", to: `/scans/${scanId}/documents` });
  }
  if (imageScopeId(pathname) != null && scanId != null) {
    add({ label: "Images", to: `/scans/${scanId}/images` });
  }

  // 3. What the inspector is outlining, when the chain did not pass through it.
  const contextTo = inAppPath(params.get("contextTo"));
  const contextLabel = params.get("context");
  if (contextTo && contextLabel && depth < MAX_DEPTH && !seen.includes(contextTo)) {
    const context = splitPath(contextTo);
    const contextKey = issueScopeKey(context.pathname);
    const contextScan = reportRouteMatch(context.pathname)?.scanId ?? null;
    add(
      contextKey && contextScan != null
        ? {
            label: contextKey,
            to: contextTo,
            subject: { kind: "issue", scanId: contextScan, key: contextKey },
          }
        : { label: contextLabel, to: contextTo },
    );
  }

  // 4. This location itself, named by what it shows when it shows one thing.
  if (match) {
    const query = params.toString();
    const subject = subjectFor(pathname);
    add({
      label: subject ? placeholderFor(subject) : match.view,
      to: `${pathname}${query ? `?${query}` : ""}`,
      subject,
    });
  }
  return chain;
}

/** A page's title, or its address when it has none. */
function pageName(title: string | null | undefined, url: string | null | undefined): string | null {
  const trimmed = title?.trim();
  if (trimmed) return trimmed;
  return url ? siteLabel(url) : null;
}

/**
 * The names of the things a list of subjects points to, once loaded: an
 * issue type's title, a page's title (or address), a document's file name,
 * an image's name. The same requests, with the same keys, as the routes that
 * show them, so on those routes each is read from cache. The trail names its
 * crumbs with it, and the window title its own subject (useTitleSubjectName):
 * one lookup, so the two cannot name one thing differently.
 */
function useSubjectNames(
  subjects: CrumbSubject[],
  enabled: boolean,
): (subject: CrumbSubject) => string | null {
  // Every issue the trail passes through, for its title, page count, and the
  // titles of its pages. Same key and sort the issue routes use, so this is a
  // cache hit rather than a second request. Usually one issue.
  const issueKeys = [
    ...new Map(
      subjects
        .flatMap((subject) =>
          subject.kind === "page" || subject.kind === "image" || subject.kind === "document"
            ? []
            : [[`${subject.scanId}:${subject.key}`, subject] as const],
        ),
    ).values(),
  ];
  const issueQueries = useQueries({
    queries: issueKeys.map((subject) => ({
      queryKey: ["issue-detail", subject.scanId, subject.key, "occurrences_desc"],
      queryFn: () => api.getIssueDetail(subject.scanId, subject.key, "occurrences_desc"),
      enabled,
    })),
  });
  // Pages the trail names directly. The same key the page evidence and
  // inspector routes load, so on those routes this is read from cache.
  const pageKeys = [
    ...new Map(
      subjects
        .filter((subject) => subject.kind === "page")
        .map((subject) => [`${subject.scanId}:${subject.pageId}`, subject] as const),
    ).values(),
  ];
  const pageQueries = useQueries({
    queries: pageKeys.map((subject) => ({
      queryKey: ["page-evidence", subject.scanId, subject.pageId],
      queryFn: () => api.getPageEvidence(subject.scanId, subject.pageId),
      enabled,
    })),
  });
  // Documents the trail names: the same key the document's own page loads,
  // so on that page this is read from cache.
  const documentKeys = [
    ...new Map(
      subjects.flatMap((subject) =>
        subject.kind === "document" ? [[`${subject.scanId}:${subject.fileId}`, subject] as const] : [],
      ),
    ).values(),
  ];
  const documentQueries = useQueries({
    queries: documentKeys.map((subject) => ({
      queryKey: ["scan-document", subject.scanId, subject.fileId],
      queryFn: () => api.getScanDocument(subject.scanId, subject.fileId),
      enabled,
      retry: false,
    })),
  });
  // Images the trail names: the same key the image's own page loads, so on
  // that page this is read from cache.
  const imageKeys = [
    ...new Map(
      subjects.flatMap((subject) =>
        subject.kind === "image" ? [[`${subject.scanId}:${subject.imageId}`, subject] as const] : [],
      ),
    ).values(),
  ];
  const imageQueries = useQueries({
    queries: imageKeys.map((subject) => ({
      queryKey: ["report-image", subject.scanId, subject.imageId],
      queryFn: () => api.getReportImage(subject.scanId, subject.imageId),
      enabled,
      retry: false,
    })),
  });
  const issueDetail = (scanId: number, key: string) =>
    issueQueries[issueKeys.findIndex((s) => s.scanId === scanId && s.key === key)]?.data;
  const pageEvidence = (scanId: number, pageId: number) =>
    pageQueries[pageKeys.findIndex((s) => s.scanId === scanId && s.pageId === pageId)]?.data;

  const nameOf = (subject: CrumbSubject): string | null => {
    switch (subject.kind) {
      case "issue":
        return issueDetail(subject.scanId, subject.key)?.row.title ?? null;
      case "issuePages": {
        const count = issueDetail(subject.scanId, subject.key)?.row.page_count;
        return count == null ? null : `${count} affected page${count === 1 ? "" : "s"}`;
      }
      case "issuePageScreenshots": {
        const page = issueDetail(subject.scanId, subject.key)?.pages.find(
          (candidate) => candidate.page_id === subject.pageId,
        );
        const name = pageName(page?.page_title, page?.page_url);
        return name ? `Screenshots on ${name}` : null;
      }
      case "document":
        return (
          documentQueries[
            documentKeys.findIndex((s) => s.scanId === subject.scanId && s.fileId === subject.fileId)
          ]?.data?.file.name ?? null
        );
      case "page": {
        const page = pageEvidence(subject.scanId, subject.pageId)?.page;
        const name = pageName(page?.title, page?.url_normalized);
        if (!name) return null;
        return subject.view === "inspect" ? name : `Page details for ${name}`;
      }
      case "image": {
        const found =
          imageQueries[imageKeys.findIndex((s) => s.scanId === subject.scanId && s.imageId === subject.imageId)]
            ?.data?.image;
        return found ? imageName(found) : null;
      }
    }
  };
  return nameOf;
}

/**
 * The name of the one thing an address shows, for the window title, or null
 * (elsewhere, and until it has loaded). AppShell puts it first: "Images have
 * no alt text for screen readers, Issue evidence · Axcess" (an issue type's
 * three pages: its evidence, its pages, its screenshots), "permit-form.pdf,
 * Document · Axcess", "offer-2.png, Image · Axcess", "Gallery, Page details ·
 * Axcess", "Gallery, Page inspector · Axcess". Each item's window was the
 * kind alone, alike for every document, image or page, so two windows or two
 * places in the history could not be told apart (the developer's choices of
 * 2026-12-09: issue types in round 2, the rest in round 3). SC 2.4.2 Page
 * Titled (Level A). A page is named by its title alone, as in the inspector's
 * crumb: the kind follows in the window title.
 */
export function useTitleSubjectName(pathname: string): string | null {
  const subject = subjectFor(pathname);
  const own: CrumbSubject | null = !subject
    ? null
    : subject.kind === "issuePages" || subject.kind === "issuePageScreenshots"
      ? { kind: "issue", scanId: subject.scanId, key: subject.key }
      : subject.kind === "page"
        ? { ...subject, view: "inspect" }
        : subject;
  const nameOf = useSubjectNames(own ? [own] : [], own != null);
  return own ? nameOf(own) : null;
}

/**
 * The trail for the current location, with every crumb that names one thing
 * carrying that thing's name once it has loaded.
 */
export function useReportTrail(): {
  match: ReturnType<typeof reportRouteMatch>;
  trail: Crumb[];
} {
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const match = reportRouteMatch(pathname);
  const trail = trailFor(pathname, params);
  const subjects = trail.flatMap((crumb) => (crumb.subject ? [crumb.subject] : []));
  const nameOf = useSubjectNames(subjects, match != null);
  // Until a name lands the placeholder (or the link's own label) holds the
  // place, so the trail is never empty and never jumps in length twice.
  const labelled = trail.map((crumb) => {
    if (!crumb.subject) return crumb;
    const name = nameOf(crumb.subject);
    return name ? { ...crumb, label: name } : crumb;
  });
  return { match, trail: labelled };
}

/** The report's own views: its URL, the issue table, Images, Compare reports and Documents. */
function isReportView(pathname: string): boolean {
  return /^\/scans\/\d+(?:\/issues|\/images|\/compare|\/documents)?\/?$/.test(pathname);
}

/**
 * Split the trail into the report crumb's target and the crumbs after it.
 *
 * The report and its issue table are one crumb: the report opens on Issues,
 * so a crumb for the list would be the report a second time. Any link that
 * carried the list as its origin (filters and all) becomes where the report
 * crumb points, so the way back still lands on the table the reader left.
 * On the report's own views nothing follows the report crumb at all.
 */
function reportTrail(
  trail: Crumb[],
  pathname: string,
  scanId: number,
): { reportTo: string; crumbs: Crumb[] } {
  const listPath = `/scans/${scanId}/issues`;
  const isReport = (crumb: Crumb) =>
    samePath(crumb.to, listPath) || samePath(crumb.to, `/scans/${scanId}`);
  const list = trail.find((crumb) => samePath(crumb.to, listPath));
  return {
    reportTo: list?.to ?? listPath,
    crumbs: isReportView(pathname) ? [] : trail.filter((crumb) => !isReport(crumb)),
  };
}

/**
 * The trail, or with ``compact`` only the step up from here.
 *
 * Compact is for a phone's top bar (below 640 px), where the whole trail
 * does not fit: at 320 px it showed "Reports › accessi… R" and cut off
 * everything after it, so the part that says where the reader is was lost.
 * The step up is the part of the trail a reader on a phone uses, as a back
 * link with an arrow ("‹ Text is cut off when the page is zoomed"); where
 * they are is the page's heading just below. This follows the U.S. Web
 * Design System's breadcrumb on small screens, which shows only the parent
 * (https://designsystem.digital.gov/components/breadcrumb/). Its name says
 * where it goes, "Back to …", the visible words and screen-reader-only text
 * before them (WCAG technique C7; SC 2.4.4 Link Purpose (In Context), Level
 * A). Still a "Breadcrumb" navigation landmark, so it is found where the
 * trail is found on a wider screen (SC 3.2.3 Consistent Navigation, Level
 * AA). Rejected: the trail on two lines, which made the bar two lines tall.
 * From the report itself the step up is Reports, not the site over it: both
 * open the Reports page, and a site's address does not fit beside the menu
 * button and New scan at 320 px.
 */
export default function ReportCrumb({ compact = false }: { compact?: boolean }) {
  const { match, trail } = useReportTrail();
  const { pathname } = useLocation();
  // The same shared report-summary query the gate and the route use, so
  // the breadcrumb reads the site name from cache. It previously kept its
  // own `["scan", id]` entry, which meant a second request for the same
  // record on every report page, and one that was not partitioned by
  // proxy identity.
  const scanQuery = useScanQuery(typeof match?.scanId === "number" ? match.scanId : 0);
  const listRef = useRef<HTMLOListElement | null>(null);
  const [cap, setCap] = useState<number | null>(null);
  const trailText = trail.map((crumb) => crumb.label).join("\n") + (scanQuery.data?.seed_url ?? "");
  useLongestFirstCap(listRef, trailText, setCap);
  if (!match) return null;

  const seedUrl = scanQuery.data?.seed_url;
  // A route with no report yet (New scan) has no report crumb: the trail is
  // Reports and then the page itself.
  const report =
    match.scanId == null
      ? null
      : {
          ...reportTrail(trail, pathname, match.scanId),
          // Blank until the scan loads, and then its crumb is left out.
          site: seedUrl ? siteLabel(seedUrl) : "",
          // Reports, searched for this site and with its scans open, the
          // same address as searching and opening it there by hand.
          siteTo: `/scans?${new URLSearchParams({
            q: siteLabel(scanQuery.data?.site_url ?? ""),
            open: withoutUserinfo(scanQuery.data?.site_url ?? ""),
          })}`,
          id: match.scanId,
        };
  const crumbs = report ? report.crumbs : trail;
  const ancestors = crumbs.slice(0, -1);
  const current = crumbs[crumbs.length - 1];

  if (compact) {
    const parent = ancestors[ancestors.length - 1];
    const up =
      parent
        ? { to: parent.to, label: <span className="truncate">{parent.label}</span>, title: parent.label }
        : report && current
          ? {
              to: report.reportTo,
              label: <CompactReportName site={report.site} id={report.id} />,
              title: report.site ? `Report #${report.id} · ${report.site}` : `Report #${report.id}`,
            }
          : // Never cut, as in the whole trail below: the top bar keeps room for
            // it, with wider text spacing too (AppShell).
            { to: "/scans", label: <span className="whitespace-nowrap">Reports</span>, title: "Reports" };
    return (
      <nav aria-label="Breadcrumb" className="min-w-0 text-sm">
        <ol className="-m-[3px] flex min-w-0 overflow-hidden p-[3px]">
          <li className="flex min-w-0">
            <Link
              to={up.to}
              title={up.title}
              className="report-link flex min-h-target min-w-0 items-center gap-1 py-2 pr-2 font-semibold"
            >
              <ChevronLeft aria-hidden className="h-4 w-4 shrink-0" />
              <span className="sr-only">Back to </span>
              {up.label}
            </Link>
          </li>
        </ol>
      </nav>
    );
  }

  // WAI-ARIA breadcrumb pattern: a navigation landmark named "Breadcrumb"
  // around an ordered list, one item per crumb, the separators drawn inside
  // the items (and hidden from assistive tech) so the list's length is the
  // trail's, and the last item plain text marked ``aria-current="page"``.
  // It used to be a filled chip, which looked like a button you could press.
  return (
    <nav aria-label="Breadcrumb" className="min-w-0 text-sm">
      {/* The list clips (overflow-hidden) so a cut crumb cannot spill, and
          its links are a full target tall, so a focus ring drawn outside a
          link was cut off at the list's edges: only its sides showed.
          3px of padding, the ring's width, gives the ring room inside the
          clip, and the same negative margin keeps the trail where it was
          (SC 2.4.7 Focus Visible, and 2.4.13 Focus Appearance, Level AAA:
          the whole ring must show). The width budget below leaves the
          padding out. */}
      <ol ref={listRef} className="-m-[3px] flex min-w-0 items-center gap-x-1 overflow-hidden p-[3px]">
        <Crumb to="/scans" first>
          {/* The root is never cut: it is short, and it is not measured. */}
          <span className="whitespace-nowrap">Reports</span>
        </Crumb>
        {/* The site, then the report's number: two crumbs, two places.

            A report belongs to a site, and Reports lists it that way: a row
            for the site, its reports under it. A trail shows that order, from
            the widest place to the one you are in, not the order things were
            opened in (NN/g, "Breadcrumbs: 11 Design Guidelines for Desktop
            and Mobile", https://www.nngroup.com/articles/breadcrumbs/,
            paraphrased). The developer's order, 2026-12-17: "Reports ›
            rossweb.bus.umich.edu/ross-it › Report #100 › Container…".

            From 2026-12-15 it was one crumb, "Report #100
            rossweb.bus.umich.edu/ross-it", because the number and the site
            led to one place, and two links side by side to one place are two
            stops for a keyboard that do the same thing (WCAG technique H2).
            That still holds, so the site's crumb has a place of its own:
            Reports with that site's reports open. A crumb is a link to a page
            above this one, and one with no page would be left out (the same
            NN/g article, paraphrased).

            Both look like every other crumb. The number was on a grey tag,
            to set it apart from the site in the same crumb; the arrow on each
            side does that now, and an underline says it is a link (SC 1.4.1
            Use of Color, Level A; SC 3.2.4 Consistent Identification, Level
            AA). It is never cut: it tells two reports of one site apart. The
            site can be cut, like any long crumb. */}
        {report?.site && (
          <Crumb to={report.siteTo} title={report.site}>
            <CrumbText cap={cap}>{report.site}</CrumbText>
          </Crumb>
        )}
        {report &&
          (current ? (
            <Crumb to={report.reportTo}>
              <span className="whitespace-nowrap">Report #{report.id}</span>
            </Crumb>
          ) : (
            <Current title={`Report #${report.id}`}>
              <span className="whitespace-nowrap">Report #{report.id}</span>
            </Current>
          ))}
        {ancestors.map((ancestor) => (
          <Crumb key={`${ancestor.label}-${ancestor.to}`} to={ancestor.to} title={ancestor.label}>
            <CrumbText cap={cap}>{ancestor.label}</CrumbText>
          </Crumb>
        ))}
        {current && (
          <Current title={current.label}>
            <CrumbText cap={cap}>{current.label}</CrumbText>
          </Current>
        )}
      </ol>
    </nav>
  );
}

/**
 * The report in the phone's back link: "‹ Report #3 shop.example" when the
 * site's whole name fits, else "‹ Report #3".
 *
 * At 320 px the link has room for little more than the number. Cut like a
 * long crumb, the site shrank to a stub and the number was cut off too: "‹ _
 * Report #" (round 3 of the screen reader pass). The number is what tells two
 * reports of one site apart, so it always shows whole, and the site shows
 * whole or not at all (the developer's answer of 2026-12-09; SC 1.4.10
 * Reflow, Level AA). Done in CSS, with no measuring: the box is one line tall
 * (24px: the number's tag is 23px) and wraps, and the number comes first, so
 * when the site does not fit beside it, the site moves to the hidden second
 * line. There it is still read, in its place after the number ("Back to
 * Report #3 shop.example"), and the name still contains the visible words (SC
 * 2.5.3 Label in Name, Level A). The number comes first here, though the full
 * trail names the site first (since 2026-12-17, as two crumbs): this is one
 * link to the report, and the number is the part that must always show. The
 * space before the site is kept with `whitespace-pre`: Chromium dropped a
 * plain one ("Back tolocalhost", heard 2026-12-09). Rejected: measuring the
 * width in a script, which needs a second drawing and a resize listener for
 * the same result.
 */
function CompactReportName({ site, id }: { site: string; id: number }) {
  return (
    <span className="flex h-6 min-w-0 flex-wrap items-center overflow-hidden">
      <ScanTag id={id} />
      {site && (
        <span className="min-w-0 max-w-full truncate">
          <span className="whitespace-pre"> </span>
          {site}
        </span>
      )}
    </span>
  );
}

/**
 * One line, and when it is full, the longest crumbs are cut first.
 *
 * The trail never wraps or scrolls. When it fits, nothing is cut. When it
 * does not, one shared width cap is found (by water-filling) that makes the
 * line fit exactly: every crumb shorter than the cap is left whole, and only
 * crumbs longer than it are cut to it, with an ellipsis. So a short crumb
 * such as a site's address keeps every character while a long title gives
 * up the width, and two long titles are cut to the same length.
 *
 * Cutting a short crumb to save a few pixels removes most of what it says;
 * cutting the longest one removes the least. "Reports" is never cut. A cut
 * crumb keeps its whole name in the DOM, so a screen reader reads it in
 * full, and in ``title`` for a pointer hover.
 */
function useLongestFirstCap(
  listRef: React.RefObject<HTMLOListElement | null>,
  trailText: string,
  setCap: (cap: number | null) => void,
): void {
  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const fit = () => {
      const items = [...list.children] as HTMLElement[];
      const texts = [...list.querySelectorAll<HTMLElement>("[data-crumb-text]")];
      if (items.length === 0 || texts.length === 0) return;
      // scrollWidth is a text's full width even while the cap cuts it.
      const natural = texts.map((text) => text.scrollWidth);
      const shown = texts.reduce((sum, text) => sum + text.getBoundingClientRect().width, 0);
      const first = items[0].getBoundingClientRect();
      const last = items[items.length - 1].getBoundingClientRect();
      // Everything that is not measured text: "Reports", separators,
      // padding, gaps, and the report's number. It does not change with the cap.
      const fixed = last.right - first.left - shown;
      // clientWidth counts the list's padding (room for focus rings), which
      // the crumbs cannot use.
      const style = getComputedStyle(list);
      const padding = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
      const budget = list.clientWidth - padding - fixed - 1;
      if (natural.reduce((sum, width) => sum + width, 0) <= budget) {
        setCap(null);
        return;
      }
      const sorted = [...natural].sort((a, b) => a - b);
      let remaining = budget;
      let cap = 0;
      for (let index = 0; index < sorted.length; index += 1) {
        const share = remaining / (sorted.length - index);
        if (sorted[index] > share) {
          cap = share;
          break;
        }
        remaining -= sorted[index];
      }
      setCap(Math.max(MIN_CAP_PX, Math.floor(cap)));
    };
    fit();
    // The line's width changes with the window, zoom, and text spacing, and a
    // late web font changes every text's width.
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(fit);
    observer?.observe(list);
    // Each crumb as well: wider text spacing, set in Settings or by the
    // reader's own style sheet, widens the crumbs and leaves the line as it
    // is, so the last crumb was cut off with no dots (SC 1.4.12 Text Spacing,
    // Level AA). A cap that has settled changes no width, so this ends.
    for (const crumb of Array.from(list.children)) observer?.observe(crumb);
    void document.fonts?.ready.then(fit);
    return () => observer?.disconnect();
  }, [listRef, trailText, setCap]);
}

/** Below this a cut crumb no longer says anything; the list clips instead. */
const MIN_CAP_PX = 64;

const CRUMB_TEXT = "min-w-0 px-2 py-2 font-semibold";

function Crumb({
  to,
  children,
  title,
  first = false,
  className,
}: {
  to: string;
  children: React.ReactNode;
  title?: string;
  first?: boolean;
  className?: string;
}) {
  return (
    <li className="flex shrink-0 items-center">
      {!first && <Separator />}
      <Link
        to={to}
        title={title}
        className={cn("report-link flex min-h-target items-center", CRUMB_TEXT, className)}
      >
        {children}
      </Link>
    </li>
  );
}

/** Where you are: plain text, not a link and not a chip. */
function Current({ children, title }: { children: React.ReactNode; title: string }) {
  return (
    <li className="flex shrink-0 items-center">
      <Separator />
      <span
        aria-current="page"
        title={title}
        className={cn("flex min-h-target items-center text-fg", CRUMB_TEXT)}
      >
        {children}
      </span>
    </li>
  );
}

/** One measured, cuttable crumb label. */
function CrumbText({
  children,
  cap,
  className,
}: {
  children: string;
  cap: number | null;
  className?: string;
}) {
  return (
    <span data-crumb-text className={cn("truncate", className)} style={cap == null ? undefined : { maxWidth: cap }}>
      {children}
    </span>
  );
}

function Separator() {
  return <ChevronRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-border-strong" />;
}
