import { useEffect, useLayoutEffect, useRef } from "react";
import { useLocation, useNavigationType } from "react-router";
import { FRAMED } from "../lib/framed";

/**
 * Where the reader is, per history entry: a new page starts at the top, and
 * Back or Forward returns to where they were, both where the window was
 * scrolled and the link they followed.
 *
 * Every route used to start at the top, Back included: opening a report from
 * far down the Reports table and pressing Back put the reader at the top of
 * the table, to find their place again row by row, which costs most for
 * keyboard and screen reader users (W3C COGA, "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/: do not make people redo steps). The
 * browser's own restoration cannot do this for an app that draws its page
 * after the address changes, so it is turned off (`manual`) and done here:
 *
 * - A new page (a link, pushed, or an address opened) starts at the top, as
 *   before: opening a short page from a long one must not land the reader
 *   partway down it.
 * - Back and Forward (POP) return to the entry's saved offset, retried for
 *   a moment while the page's content arrives and grows tall enough.
 * - A replaced entry on the same page (a sort, a search, a row opened, kept
 *   in the URL) keeps the offset: the reader has not gone anywhere.
 *
 * Offsets are saved as the reader scrolls, under the entry's key, in
 * sessionStorage, so a reload returns to the same place too.
 *
 * Keyboard focus: AppShell moves it to the main content on every change of
 * page. After Back or Forward it goes on from there to the link the reader
 * followed, as a browser does for ordinary pages. Until 2026-12-23 it stayed
 * on the main content: after opening the eighth issue type and going Back,
 * it took 26 presses of Tab to be on that link again, and the first press
 * scrolled it out of view (SC 2.4.3 Focus Order, Level A). Rejected: the
 * table as the place to return to, which still leaves the row to find.
 *
 * It moves only while focus is on the main content or on nothing. A reader
 * who has already gone on is left alone, and so is a page that puts focus
 * somewhere itself. When the link is no longer there, focus stays on the
 * main content.
 */
export function useScrollRestoration(): void {
  const location = useLocation();
  const type = useNavigationType();
  // Every page opened by its address has the same key, "default", in the
  // panels of Compare reports too. Saved under that one name, a page started
  // where another one had been scrolled to, and Back returned to the wrong
  // place. Its address tells them apart.
  const key = location.key === "default" ? location.pathname + location.search + location.hash : location.key;
  const keyRef = useRef(key);
  const pathRef = useRef<string | null>(null);

  useEffect(() => {
    if ("scrollRestoration" in window.history) window.history.scrollRestoration = "manual";
    const onScroll = () => save(keyRef.current, window.scrollY);
    // On the window, so after the router's own handler: a link it follows is
    // one whose default it prevented. A link opened in a new tab is not.
    const onClick = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest<HTMLElement>("a[href]") : null;
      if (link && event.defaultPrevented) follow(keyRef.current, link);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("click", onClick);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("click", onClick);
    };
  }, []);

  useLayoutEffect(() => {
    const previousKey = keyRef.current;
    const previousPath = pathRef.current;
    keyRef.current = key;
    pathRef.current = location.pathname;
    const samePage = previousPath === location.pathname;

    // At the top, though this tab may have left the same address further down.
    if (previousPath === null && openedAfresh()) save(key, 0);
    if (type === "POP") {
      const saved = read(key);
      if (saved === null && !samePage) window.scrollTo({ top: 0, left: 0, behavior: "instant" });
      const stops = [saved === null ? undefined : restore(saved), refocus(key)];
      return () => stops.forEach((stop) => stop?.());
    }
    if (samePage) {
      // The view changed in place: carry the offset to the new entry.
      const offset = read(previousKey) ?? window.scrollY;
      save(key, offset);
      return;
    }
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [key, location.pathname, type]);
}

/** Whether the browser opened this page anew: not a reload, and not Back or Forward from another site. */
function openedAfresh(): boolean {
  const [visit] = performance.getEntriesByType("navigation") as PerformanceNavigationTiming[];
  return visit?.type === "navigate";
}

const STORE = "axcess-scroll";
const MAX_ENTRIES = 50;

function load(): Record<string, number> {
  try {
    return JSON.parse(window.sessionStorage.getItem(STORE) ?? "{}") as Record<string, number>;
  } catch {
    return {};
  }
}

function save(key: string, offset: number): void {
  try {
    const all = load();
    delete all[key];
    all[key] = Math.round(offset);
    const keys = Object.keys(all);
    for (const old of keys.slice(0, Math.max(0, keys.length - MAX_ENTRIES))) delete all[old];
    window.sessionStorage.setItem(STORE, JSON.stringify(all));
  } catch {
    // Storage off or full: Back starts at the top, as it did before.
  }
}

function read(key: string): number | null {
  const offset = load()[key];
  return typeof offset === "number" ? offset : null;
}

/**
 * Scroll to ``offset``, again every 50ms for up to 1.5s while the page is
 * not yet tall enough to reach it (its data still arriving). Returns the
 * cleanup that stops trying, for the effect.
 */
function restore(offset: number): () => void {
  let tries = 0;
  let timer: number | undefined;
  const attempt = () => {
    window.scrollTo({ top: offset, left: 0, behavior: "instant" });
    tries += 1;
    if (Math.abs(window.scrollY - offset) > 1 && tries < 30) timer = window.setTimeout(attempt, 50);
  };
  attempt();
  // A reader who scrolls on their own while it retries is not pulled back.
  const stop = () => window.clearTimeout(timer);
  window.addEventListener("wheel", stop, { once: true, passive: true });
  window.addEventListener("keydown", stop, { once: true });
  window.addEventListener("touchstart", stop, { once: true, passive: true });
  return () => {
    stop();
    window.removeEventListener("wheel", stop);
    window.removeEventListener("keydown", stop);
    window.removeEventListener("touchstart", stop);
  };
}

/**
 * The link followed from each entry: its address, and which of the links with
 * that address it was. In memory only, since a reload starts with the page.
 */
const followed = new Map<string, { href: string; nth: number }>();

function linksTo(href: string): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>(`#main a[href="${CSS.escape(href)}"]`)];
}

function follow(key: string, link: HTMLElement): void {
  const href = link.getAttribute("href") ?? "";
  const nth = linksTo(href).indexOf(link);
  followed.delete(key);
  // Not a link outside the main content, such as the navigation's: it stays
  // on the screen, so there is nothing to find again.
  if (nth >= 0) followed.set(key, { href, nth });
  for (const old of [...followed.keys()].slice(0, Math.max(0, followed.size - MAX_ENTRIES))) followed.delete(old);
}

/**
 * Focus the link followed from this entry once it is drawn: tried every 50ms
 * for up to 1.5s, the first time after AppShell has focused the main content
 * (one frame). Returns the cleanup that stops trying, for the effect.
 */
function refocus(key: string): (() => void) | undefined {
  const link = followed.get(key);
  if (!link) return undefined;
  let tries = 0;
  const timer = window.setInterval(() => {
    const at = document.activeElement;
    // A panel of Compare reports is sent back by a button on the page around
    // it, and focus stays on that button (AppShell does the same).
    const elsewhere = (FRAMED && !document.hasFocus()) || (at && at !== document.body && at.id !== "main");
    const target = elsewhere ? undefined : linksTo(link.href)[link.nth];
    // The window is already where it was.
    target?.focus({ preventScroll: true });
    tries += 1;
    if (elsewhere || target || tries >= 30) window.clearInterval(timer);
  }, 50);
  return () => window.clearInterval(timer);
}
