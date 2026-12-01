// Types for hidden_at_load.js, the one rule for "hidden" that the page
// inspector and the server both run. See that file for what each cause means.

export type HiddenCause =
  | "display-none"
  | "closed-details"
  | "visibility-hidden"
  | "clipped"
  | "off-screen"
  | "transparent"
  | "tiny";

export interface HiddenAtLoad {
  /** A person cannot see it on the page as it loaded. */
  hidden: boolean;
  /** A screen reader can still read it. */
  screenReader: boolean;
  /** Every cause found, in the order the rule checks them. */
  causes: HiddenCause[];
}

export function hiddenAtLoad(el: Element): HiddenAtLoad;

/** Run ``measure`` with transitions and animations off for ``selector``'s elements. */
export function withoutMotion<T>(doc: Document, selector: string, measure: () => T): T;

/** Each cause's technical term, for the brackets after the plain sentence. */
export const HIDDEN_CAUSE_TERMS: Record<HiddenCause, string>;
