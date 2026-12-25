/**
 * The browser checks' own facts: each one's name, its setting and its New scan field.
 *
 * The server and this app read the same file for each check
 * (`src/audit/analyzer/<key>/check.json`; what each fact means: `CheckInfo` in
 * `src/audit/browser_checks.py`). A new check needs its two lines here, in the
 * server's order (`browser_checks.KEYS`). Every list of checks in this app
 * then has it, or does not compile until it says something about it.
 */
import focus from "../../../../analyzer/focus/check.json";
import forms from "../../../../analyzer/forms/check.json";
import keyboard from "../../../../analyzer/keyboard/check.json";
import markup from "../../../../analyzer/markup/check.json";
import responsive from "../../../../analyzer/responsive/check.json";
import visual from "../../../../analyzer/visual/check.json";

const CHECKS = { keyboard, responsive, focus, visual, forms, markup };

export type BrowserCheckKey = keyof typeof CHECKS;

interface BrowserCheck {
  /** Its interface name. */
  label: string;
  /** Its on/off setting, as each report stores it. */
  setting: string;
  /** How many characters of an element's code each occurrence keeps, where it is cut short. */
  code_kept?: number;
}

/** One value for each browser check, such as its label, in the order that lists show them. */
export function eachBrowserCheck<Value>(
  value: (check: BrowserCheck, key: BrowserCheckKey) => Value,
): Record<BrowserCheckKey, Value> {
  const keys = Object.keys(CHECKS) as BrowserCheckKey[];
  return Object.fromEntries(keys.map((key) => [key, value(CHECKS[key], key)])) as Record<BrowserCheckKey, Value>;
}
