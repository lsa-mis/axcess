import {
  BROWSER_CHECKS,
  setBy,
  type BrowserCheck,
  type BrowserCheckKey,
  type CheckAnswer,
  type CheckControl,
  type CheckField,
  type CheckFields,
  type CheckSetting,
} from "../../lib/browserChecks";
import { ERRORS } from "./copy";

/**
 * The browser checks' settings on New scan, read from each check's own
 * description (`lib/browserChecks.ts`). Nothing here names a check but the
 * order below.
 *
 * The rules are the server's (`HasSettings` in `src/audit/check_settings.py`):
 * the first setting turns the check on, a name that begins with `skip_` says
 * the opposite of what its switch does, and the other settings count only
 * while the check is on.
 */

/**
 * The order on New scan and in its summary. A check that is not named here
 * comes after these. It differs from the reports' order (`BROWSER_CHECKS`),
 * which goes by how the checks are read there; here the two about the
 * keyboard come first, together.
 */
const FIRST: readonly BrowserCheckKey[] = ["keyboard", "focus", "markup", "forms", "responsive"];
const ORDER = [...new Set([...FIRST, ...(Object.keys(BROWSER_CHECKS) as BrowserCheckKey[])])];

const FIELDS: Record<string, CheckSetting> = Object.assign(
  {},
  ...Object.values(BROWSER_CHECKS).map((check) => check.settings),
);

/** What New scan starts with. */
export function checkDefaults(signedIn: boolean): CheckFields {
  return Object.fromEntries(
    Object.entries(FIELDS).map(([field, setting]) => [
      field,
      (signedIn ? setting.default_signed_in : undefined) ?? setting.default,
    ]),
  ) as CheckFields;
}

export function checksIn(group: "checks" | "local_ai"): BrowserCheckKey[] {
  return ORDER.filter((key) => (BROWSER_CHECKS[key].new_scan.group ?? "checks") === group);
}

/** Whether every control of the check is a switch. */
export function onlySwitches(key: BrowserCheckKey): boolean {
  return BROWSER_CHECKS[key].new_scan.controls.every((control) => "switch" in control);
}

function turnsOn(check: BrowserCheck): CheckField {
  return Object.keys(check.settings)[0] as CheckField;
}

/** What a switch shows for a setting, and the setting for what it shows. */
function otherWay(field: string, value: boolean): boolean {
  return field.startsWith("skip_") ? !value : value;
}

export function switchShows(settings: CheckFields, field: string): boolean {
  return otherWay(field, Boolean(settings[field as CheckField]));
}

export function switchTo(field: string, on: boolean): Partial<CheckFields> {
  return { [field]: otherWay(field, on) };
}

export function checkRuns(settings: CheckFields, key: BrowserCheckKey): boolean {
  return switchShows(settings, turnsOn(BROWSER_CHECKS[key]));
}

/** Whether a control has something to change: the first always, the others while the check is on. */
export function controlCounts(settings: CheckFields, key: BrowserCheckKey, control: CheckControl): boolean {
  return setBy(control).includes(turnsOn(BROWSER_CHECKS[key])) || checkRuns(settings, key);
}

/**
 * The checks' settings as a scan is sent them: what a check that is off would
 * do is put back to its default, so a choice whose control went away is
 * neither sent nor counted as a change ("Customized").
 */
export function checkFields(settings: CheckFields): CheckFields {
  const sent: Record<string, unknown> = {};
  for (const key of ORDER) {
    const check = BROWSER_CHECKS[key];
    const first = turnsOn(check);
    for (const [field, setting] of Object.entries(check.settings)) {
      const counts = field === first || checkRuns(settings, key);
      sent[field] = counts ? settings[field as CheckField] : setting.default;
    }
  }
  return sent as CheckFields;
}

/** The answer that the settings are, or undefined when no answer says them. */
export function chosenAnswer(settings: CheckFields, answers: readonly CheckAnswer[]): CheckAnswer | undefined {
  const now = checkFields(settings);
  return answers.find((answer) =>
    Object.entries(answer.sets).every(([field, value]) => now[field as CheckField] === value),
  );
}

export function numberLimits(field: string): { least: number; most: number } {
  const { least = 0, most = Number.MAX_SAFE_INTEGER } = FIELDS[field] ?? {};
  return { least, most };
}

/** Each number that would count, with its message when it cannot be used. */
export function checkNumberErrors(settings: CheckFields): { field: CheckField; message: string }[] {
  return ORDER.flatMap((key) =>
    BROWSER_CHECKS[key].new_scan.controls.flatMap((control) => {
      if (!("number" in control) || !controlCounts(settings, key, control)) return [];
      const field = control.number as CheckField;
      const { least, most } = numberLimits(field);
      const message = wholeNumberError(control.label, Number(settings[field]), least, most);
      return message ? [{ field, message }] : [];
    }),
  );
}

/** Each number's place in the page, for the error list's links, by its setting. */
export const NUMBER_IDS: Record<string, string> = Object.fromEntries(
  Object.values(BROWSER_CHECKS).flatMap((check) =>
    check.new_scan.controls.flatMap((control) =>
      "number" in control ? [[control.number, `scan-${control.number.replaceAll("_", "-")}`]] : [],
    ),
  ),
);

/** The numbers that are under a heading, so that an error opens it. */
export function numbersIn(group: "checks" | "local_ai"): CheckField[] {
  return checksIn(group).flatMap((key) =>
    BROWSER_CHECKS[key].new_scan.controls.flatMap((control) =>
      "number" in control ? [control.number as CheckField] : [],
    ),
  );
}

/** The checks' settings for a quick retry, which leaves some checks out. */
export function quickRetryFields(settings: CheckFields): CheckFields {
  const off = Object.assign(
    {},
    ...ORDER.filter((key) => BROWSER_CHECKS[key].new_scan.in_quick_retry === false).map((key) =>
      switchTo(turnsOn(BROWSER_CHECKS[key]), false),
    ),
  ) as Partial<CheckFields>;
  return checkFields({ ...settings, ...off });
}

/**
 * A message for a whole number out of its limits, or null when it can be used.
 * `mode` when the most is that kind of scan's own.
 */
export function wholeNumberError(
  label: string,
  value: number,
  least: number,
  most: number,
  mode?: "public" | "login",
): string | null {
  if (!Number.isFinite(value)) return ERRORS.limitEmpty(label, least, most);
  if (!Number.isInteger(value)) return ERRORS.limitWhole(label);
  if (value < least) return ERRORS.limitMin(label, least);
  if (value > most) return ERRORS.limitMax(label, most, mode);
  return null;
}
