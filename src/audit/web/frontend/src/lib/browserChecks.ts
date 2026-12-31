/**
 * The browser checks' own facts: each one's name, what can be chosen about it,
 * and the controls New scan has for it.
 *
 * The server and this app read the same file for each check
 * (`src/audit/analyzer/<key>/check.json`; what each fact means:
 * `src/audit/browser_checks.py` and `src/audit/check_settings.py`, which
 * refuses a file that is not whole). A new check needs its two lines here, in
 * the server's order (`browser_checks.KEYS`). Every list of checks in this app
 * then has it, or does not compile until it says something about it, and New
 * scan has its controls (`components/newScan/CheckControls.tsx`).
 */
import focus from "../../../../analyzer/focus/check.json";
import forms from "../../../../analyzer/forms/check.json";
import keyboard from "../../../../analyzer/keyboard/check.json";
import markup from "../../../../analyzer/markup/check.json";
import responsive from "../../../../analyzer/responsive/check.json";
import visual from "../../../../analyzer/visual/check.json";

const CHECKS = { keyboard, responsive, focus, visual, forms, markup };

export type BrowserCheckKey = keyof typeof CHECKS;

/** On or off, a whole number, or one of a list of words. */
type Value = boolean | number | string;

export interface CheckSetting {
  stored_as?: string;
  default: Value;
  default_signed_in?: Value;
  least?: number;
  most?: number;
}

interface Words {
  label: string;
  hint?: string;
  /** Added to the hint in a sign-in scan. */
  hint_signed_in?: string;
}
export type CheckAnswer = Words & { value: string; sets: Record<string, Value> };
type SwitchControl = Words & { switch: string };
type NumberControl = Words & { number: string };
type QuestionControl = Words & { answers: CheckAnswer[] };
/** One control on New scan. Which kind it is shows by which of the three fields it has. */
export type CheckControl = SwitchControl | NumberControl | QuestionControl;

export interface BrowserCheck {
  /** Its interface name. */
  label: string;
  /** What can be chosen, by its name in the API. The first turns the check on or off. */
  settings: Record<string, CheckSetting>;
  new_scan: {
    /** "checks" (left out) or "local_ai". */
    group?: string;
    controls: CheckControl[];
    vision_model?: { hint: string; left_out: string };
    in_quick_retry?: boolean;
  };
  /** How many characters of an element's code each occurrence keeps, where it is cut short. */
  code_kept?: number;
}

type EachSettings = (typeof CHECKS)[BrowserCheckKey]["settings"];
type KeyOfAny<Union> = Union extends unknown ? keyof Union : never;
type DefaultOf<Union, Key extends PropertyKey> =
  Union extends Record<Key, { default: infer Default }> ? Default : never;

/** Every check's settings, as a scan is sent them and a report gives them back. */
export type CheckFields = { [Key in KeyOfAny<EachSettings>]: DefaultOf<EachSettings, Key> };
export type CheckField = keyof CheckFields;

/** Each check by its key, in the order that lists show them. */
export const BROWSER_CHECKS: Record<BrowserCheckKey, BrowserCheck> = CHECKS;

/** One value for each browser check, such as its label, in the order that lists show them. */
export function eachBrowserCheck<Result>(
  value: (check: BrowserCheck, key: BrowserCheckKey) => Result,
): Record<BrowserCheckKey, Result> {
  const keys = Object.keys(CHECKS) as BrowserCheckKey[];
  return Object.fromEntries(keys.map((key) => [key, value(BROWSER_CHECKS[key], key)])) as Record<
    BrowserCheckKey,
    Result
  >;
}

/** The settings that a control changes. */
export function setBy(control: CheckControl): string[] {
  if ("switch" in control) return [control.switch];
  if ("number" in control) return [control.number];
  return Object.keys(control.answers[0]?.sets ?? {});
}

/**
 * What New scan calls a setting: the words of its control, or of the one answer
 * that turns it on. A question about a whole check names no single setting: the
 * one that sends empty forms is "Check forms, and send empty ones to this site".
 */
function settingName(check: BrowserCheck, field: string): string {
  const control = check.new_scan.controls.find((each) => setBy(each).includes(field));
  const turnOn = control && "answers" in control ? control.answers.filter(({ sets }) => sets[field] === true) : [];
  return (turnOn.length === 1 ? turnOn[0]?.label : control?.label) ?? check.label;
}

/**
 * A name for each setting that a report stores: the check's own for the one
 * that turns it on, and New scan's words for another.
 */
export const STORED_SETTING_NAMES: Record<string, string> = Object.fromEntries(
  Object.values(BROWSER_CHECKS).flatMap((check) =>
    Object.entries(check.settings).map(([field, setting], place) => [
      setting.stored_as ?? field,
      place === 0 ? check.label : settingName(check, field),
    ]),
  ),
);
