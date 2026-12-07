/**
 * Turning a stored finding target into something a person can go and look at.
 *
 * Two shapes reach the UI. Browser-based probes (axe, keyboard, focus,
 * responsive) store a CSS selector. Alfa stores a JSON descriptor of the node
 * it judged, most often a text node, e.g.
 * ``{"type":"text","data":"Free and open source"}``, because ACT rules are
 * evaluated against a serialized page, not a live DOM.
 *
 * The JSON shape is unreadable in a UI and, worse, un-followable: a reader
 * given `{"type":"text","data":"…"}` has no way to find the thing on the real
 * page. So for text targets we build a **text fragment** URL
 * (``#:~:text=…``), which Chrome, Edge and Safari resolve by scrolling the
 * live page to that exact text and highlighting it. That is the closest thing
 * to "point at it" available for findings that have no screenshot: Alfa
 * findings in reports made before 23 November 2026, when Alfa checked each
 * page in its own browser and the crawler never had the element on screen,
 * and any finding whose element could not be photographed. Since then Alfa
 * snapshots the crawler's own tab, so its findings get screenshots like
 * axe's (``analyzer/alfa_worker.py``).
 */
export interface FindingLocation {
  /** The literal text Alfa judged, or null when the target is an element. */
  text: string | null;
  /** A URL that scrolls the live page to this exact text, when we can build one. */
  deepLink: string | null;
}

/** Text fragments match a literal substring; a long one is fragile (any stray
 *  whitespace difference breaks the match) so we anchor on a generous prefix. */
const FRAGMENT_MAX = 100;

/**
 * The text a finding judged, and a link to it on the live page. It no longer
 * returns a label or the raw locator: locators left every screen
 * (2026-11-10; see ElementCode in components/ui.tsx), and an element is
 * shown by its code instead.
 */
export function findingLocation(pageUrl: string, targetSelector: string): FindingLocation {
  const text = textTargetOf(targetSelector);
  return {
    text,
    deepLink: text ? textFragmentUrl(pageUrl, text) : null,
  };
}

/** The literal text Alfa judged, or null when the target is a CSS selector. */
function textTargetOf(targetSelector: string): string | null {
  const trimmed = targetSelector.trim();
  if (!trimmed.startsWith("{")) return null;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      (parsed as { type?: unknown }).type === "text" &&
      typeof (parsed as { data?: unknown }).data === "string"
    ) {
      const data = (parsed as { data: string }).data.trim();
      return data.length > 0 ? data : null;
    }
  } catch {
    // A target that does not parse is just a selector we cannot deep-link.
  }
  return null;
}

export function textFragmentUrl(pageUrl: string, text: string): string | null {
  // Collapse runs of whitespace: the stored text keeps the source's line
  // breaks and indentation, which never match the rendered text node.
  const normalized = text.replace(/\s+/g, " ").trim().slice(0, FRAGMENT_MAX);
  if (normalized.length < 4) return null;
  try {
    const url = new URL(pageUrl);
    // Strip any existing fragment, a directive must be the whole hash.
    url.hash = "";
    return `${url.toString()}#:~:text=${encodeURIComponent(normalized)}`;
  } catch {
    return null;
  }
}
