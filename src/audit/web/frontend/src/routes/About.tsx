import { ExternalLink, Info } from "lucide-react";
import BrandMark from "../components/BrandMark";
import { desktopAppVersion, isDesktopApp } from "../hooks/useSwipeNavigation";
import { CLICK_THROUGH } from "../lib/labels";
import { OPENS_NEW_WINDOW } from "../lib/terms";

/**
 * One outbound resource. ``display`` is the short address printed on the
 * card, so a reader can see where a link goes before following it; the
 * ``href`` is the full URL.
 */
interface Resource {
  title: string;
  description: string;
  href: string;
  display: string;
}

const SITE = "https://lsa-mis.github.io/axcess";
const REPO = "https://github.com/lsa-mis/axcess";

const RESOURCES: Resource[] = [
  {
    title: "Axcess website",
    description: "Overview of the product, who it's for, and how an audit runs from scan to report.",
    href: `${SITE}/`,
    display: "lsa-mis.github.io/axcess",
  },
  {
    title: "How it works",
    description: "The crawl, the detection layers, and how occurrences are grouped into issue types.",
    href: `${SITE}/how-it-works/`,
    display: "/axcess/how-it-works",
  },
  {
    title: "Product roadmap",
    description:
      "What Axcess checks for each WCAG 2.2 criterion today, what's planned, and what you still check yourself.",
    href: `${REPO}/blob/main/docs/coverage-tracker.md`,
    display: "docs/coverage-tracker.md",
  },
  {
    title: "Documentation",
    description: "Setup, desktop app, hosting, architecture, and every detection method in detail.",
    href: `${REPO}/tree/main/docs`,
    display: "github.com/lsa-mis/axcess/docs",
  },
  {
    title: "Privacy and data",
    description:
      "What's stored on this computer, what's never uploaded, and how protected scans are handled.",
    href: `${SITE}/privacy/`,
    display: "/axcess/privacy",
  },
  {
    title: "GitHub repository",
    description: "Source code, issues, and release notes. Contributions welcome.",
    href: REPO,
    display: "github.com/lsa-mis/axcess",
  },
  {
    title: "Download desktop builds",
    description: "The latest macOS and Windows preview builds.",
    href: `${SITE}/get-started/`,
    display: "/axcess/get-started",
  },
  {
    title: "FAQ",
    description: `Common questions, plus a glossary of terms like ${CLICK_THROUGH} and ACT rule.`,
    href: `${SITE}/faq/`,
    display: "/axcess/faq",
  },
];

/**
 * What Axcess is, what its results mean, and where to read more.
 *
 * Every link here leaves the app, so each card says so in its accessible
 * name and none of them carries anything about the current scan: they are
 * static public pages, opened only when someone clicks one.
 */
export default function AboutRoute() {
  // The desktop app shows its own build number, which goes up with every
  // release; the browser shows the version the web bundle was built from.
  const build = isDesktopApp()
    ? `Desktop preview ${desktopAppVersion() ?? __APP_VERSION__}`
    : `Preview ${__APP_VERSION__}`;
  return (
    <div className="space-y-8">
      <header className="flex items-start gap-4">
        <BrandMark className="mt-0.5 h-14 w-14 text-umich-blue" />
        <div className="min-w-0 max-w-4xl">
          <h1 className="page-title">About Axcess</h1>
          <p className="mt-2 text-lg text-fg">
            A local-first accessibility evidence workbench for expert web audits.
          </p>
          <p className="mt-3 max-w-measure text-sm leading-6 text-fg-muted">
            Scan a public or login-protected website, watch each test run, review a clear
            issue table, and export a report backed by source-level evidence. Each result
            keeps the detection method that found it (axe-core, Siteimprove Alfa, keyboard,
            responsive and focus probes, image-of-text OCR, {CLICK_THROUGH}), so no
            engine&rsquo;s verdict is hidden inside another&rsquo;s.
          </p>
          <ul className="mt-4 flex flex-wrap gap-2" aria-label="At a glance">
            {["WCAG 2.2 A/AA evidence", "Local by default", "MIT license", build].map(
              (fact) => (
                <li
                  key={fact}
                  className="rounded-full border border-edge bg-surface px-3 py-1 text-xs font-semibold text-fg shadow-sm"
                >
                  {fact}
                </li>
              ),
            )}
          </ul>
        </div>
      </header>

      <div
        role="note"
        className="flex items-start gap-3 rounded-xs border border-edge bg-umich-blue/10 px-5 py-4 text-sm leading-6 text-fg"
      >
        <Info className="mt-1 h-4 w-4 shrink-0 text-fg-muted" aria-hidden />
        {/* Its three ideas side by side, so the note fills its box: the
            developer's request (2026-12-23), because at the reading width
            (``max-w-measure``) one paragraph filled only the left half.
            Rejected: that paragraph across the whole box. Its lines were 133
            characters long, and SC 1.4.8 Visual Presentation (Level AAA) has
            at most 80, a rule this app keeps on every screen
            (tests/ui/test_wcag_aaa.py). Side by side, no line is over 80, and
            each idea is a chunk of its own, as W3C COGA's "Making Content
            Usable" asks (https://www.w3.org/TR/coga-usable/, paraphrased). In
            a narrower window they go under each other, in the same order. */}
        <div className="flex min-w-0 flex-1 flex-wrap justify-between gap-x-8 gap-y-1">
          <p>
            <strong>Evidence, not a verdict.</strong>
          </p>
          <p className="max-w-measure flex-[1_1_28em]">
            Automated and AI-assisted results do not prove WCAG conformance, legal compliance, or
            the accessibility of a whole website.
          </p>
          <p className="max-w-max flex-[1_1_12em]">They are evidence for an expert to review.</p>
        </div>
      </div>

      <section aria-labelledby="about-learn-more">
        <h2 id="about-learn-more" className="section-title mb-4">
          Learn more
        </h2>
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-5">
          {RESOURCES.map((resource) => (
            <li key={resource.href}>
              <ResourceCard resource={resource} />
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

/**
 * The whole card is the click target, but the link itself is only the title:
 * its ``after:`` overlay stretches the hit area over the card, so the
 * accessible name stays the short title rather than the title, description
 * and address run together.
 */
function ResourceCard({ resource }: { resource: Resource }) {
  return (
    <div className="ax-panel relative flex h-full flex-col p-4 transition-[transform,box-shadow] duration-200 ease-[var(--ease)] motion-safe:hover:-translate-y-0.5 focus-within:ring-2 focus-within:ring-umich-blue hover:shadow-card-hover">
      <h3 className="flex items-start justify-between gap-3 text-sm font-semibold text-fg">
        <a
          href={resource.href}
          target="_blank"
          rel="noopener noreferrer"
          className="no-underline outline-none after:absolute after:inset-0 after:content-[''] hover:underline hover:underline-offset-2"
        >
          {resource.title}
          <span className="sr-only"> ({OPENS_NEW_WINDOW})</span>
        </a>
        <ExternalLink className="h-4 w-4 shrink-0 text-fg-muted" aria-hidden />
      </h3>
      <p className="mt-2 flex-1 text-sm leading-6 text-fg-muted">{resource.description}</p>
      {/* Wraps, never cut: it is here to say where the link goes, and at
          320px "github.com/lsa-mis/axcess/docs" lost its end. */}
      <p className="mt-3 font-mono text-xs text-fg-muted [overflow-wrap:anywhere]">{resource.display}</p>
    </div>
  );
}
