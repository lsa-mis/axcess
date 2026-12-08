import { useCallback, useEffect, useRef, useState } from "react";

/** Long enough for a screen reader to take the message; nobody reads it here. */
const KEPT_MS = 5_000;

/**
 * The text of a message that is only heard: it is there while it is news,
 * then gone.
 *
 * Use it for a visually hidden live region that says what just happened
 * ("Reports page loaded", "Sidebar hidden"). Left on the page, such a text is
 * heard again at the wrong time. Closing Search or the keyboard shortcuts put
 * the page back for screen readers, and Orca read every old message as if it
 * had just happened: "Reports page loaded", "Sorted by Scanned, newest
 * first.", "Sidebar shown" (heard 2026-12-08). Someone reading down the page
 * met them too, as sentences nobody can see. WCAG 2.2 SC 4.1.3 Status
 * Messages (Level AA) asks that the message can be presented when it happens;
 * it does not ask for it to stay.
 *
 * Not for a message people can see: that one stays until it no longer holds
 * (SC 2.2.1 Timing Adjustable, Level A), in a plain `StatusMessage`.
 */
export function useBriefMessage(): [string, (text: string) => void] {
  const [message, setMessage] = useState("");
  const timer = useRef<number | undefined>(undefined);
  const say = useCallback((text: string) => {
    window.clearTimeout(timer.current);
    setMessage(text);
    timer.current = window.setTimeout(() => setMessage(""), KEPT_MS);
  }, []);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return [message, say];
}
