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
  const keyRef = useRef(location.key);
  const pathRef = useRef<string | null>(null);
  // The link pressed last, by which the reader may be leaving.
  const pressed = useRef<Followed | null>(null);

  useEffect(() => {
    if ("scrollRestoration" in window.history) window.history.scrollRestoration = "manual";
    const onScroll = () => save(keyRef.current, window.scrollY);
    const onClick = (event: MouseEvent) => {
      // Another tab or window opens then, and the reader is still on this page.
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      // Not a link outside the main content, such as the navigation's: it stays
      // on the screen, so there is nothing to find again.
      const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>("#main a[href]") : null;
      if (link) pressed.current = { address: link.href, nth: linksTo(link.href).indexOf(link) };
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
    keyRef.current = location.key;
    pathRef.current = location.pathname;
    const samePage = previousPath === location.pathname;

    if (type === "PUSH") {
      // The page left behind gets the link that leads here, or loses the one it
      // had: this time the reader left by a shortcut, Search or the navigation.
      const link = pressed.current;
      if (link?.address === window.location.href) followed.set(previousKey, link);
      else followed.delete(previousKey);
    }
    pressed.current = null;

    if (type === "POP") {
      const saved = read(location.key);
      if (saved === null && !samePage) window.scrollTo({ top: 0, left: 0, behavior: "instant" });
      const stops = [saved === null ? undefined : restore(saved), refocus(location.key)];
      return () => stops.forEach((stop) => stop?.());
    }
    if (samePage) {
      // The view changed in place: carry the offset to the new entry.
      const offset = read(previousKey) ?? window.scrollY;
      save(location.key, offset);
      return;
    }
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [location.key, location.pathname, type]);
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

/** A link: its address, and which of the links with that address it is. */
type Followed = { address: string; nth: number };

/** The link by which each entry was left. In memory only, since a reload starts with the page. */
const followed = new Map<string, Followed>();

function linksTo(address: string): HTMLAnchorElement[] {
  const links = document.querySelectorAll<HTMLAnchorElement>("#main a[href]");
  return [...links].filter((link) => link.href === address);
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
    const target = elsewhere ? undefined : linksTo(link.address)[link.nth];
    // The window is already where it was.
    target?.focus({ preventScroll: true });
    tries += 1;
    if (elsewhere || target || tries >= 30) window.clearInterval(timer);
  }, 50);
  return () => window.clearInterval(timer);
}
