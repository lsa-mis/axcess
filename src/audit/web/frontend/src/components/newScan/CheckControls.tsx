import {
  BROWSER_CHECKS,
  setBy,
  type BrowserCheckKey,
  type CheckControl,
  type CheckField,
} from "../../lib/browserChecks";
import { chosenAnswer, controlCounts, NUMBER_IDS, numberLimits, switchShows, switchTo } from "./checkSettings";
import type { GroupProps } from "./groupProps";
import NumberField from "./NumberField";
import PillGroup from "./PillGroup";
import { isFixed, switchOn } from "./scanPolicy";
import SwitchRow from "./SwitchRow";

/** A hint with what more it means in a sign-in scan, and nothing when there is neither. */
function inThisScan(words: { hint?: string; hint_signed_in?: string }, login: boolean): string | undefined {
  return [words.hint, login ? words.hint_signed_in : null].filter(Boolean).join(" ") || undefined;
}

/**
 * One browser check's controls, drawn from the check's own description
 * (`check.json`; `lib/browserChecks.ts` reads it).
 *
 * Why a description and not a component for each check (2026-12-31, the
 * developer's decision): a check added to Axcess then has its controls here
 * with no code for them, and every check's look and work the same, because
 * they are the same (WCAG 2.2 SC 3.2.4 Consistent Identification, Level AA).
 * Rejected: a check that brings its own interface code. Its accessibility
 * could not be promised, and the command and the agent tools, which are made
 * from the same description, could not offer it.
 *
 * Each kind is a control this form had already:
 * - on or off: `SwitchRow`, worded as what the check does (repo
 *   plain-language rules: a verb and an object);
 * - one of several answers: `PillGroup` as a column of native radios in a
 *   fieldset whose legend names the question (SC 1.3.1 Info and Relationships,
 *   Level A, technique H71). It sits in a padded row of its own, as a number's
 *   box does: a fieldset draws its top border around its legend, so the list's
 *   dividing line ran only to the right of the question's words, and its
 *   radios sat 8px left of the switches;
 * - a whole number: `NumberField`, whose hint ends with its limits as the page
 *   limit's does (SC 3.3.2 Labels or Instructions, Level A).
 *
 * The first control turns the check on. The others show only while it is on,
 * as the document check's do, since without the check they would do nothing.
 * They come right after it, so a reader who turns it on meets them next (SC
 * 2.4.3 Focus Order, Level A).
 */
export default function CheckControls({ check: key, ...props }: GroupProps & { check: BrowserCheckKey }) {
  const { controls } = BROWSER_CHECKS[key].new_scan;
  return controls
    .filter((control) => controlCounts(props.settings, key, control))
    .filter((control) => !setBy(control).some((field) => isFixed(props.policy, field as CheckField)))
    .map((control) => (
      <OneControl
        key={control.label}
        {...props}
        control={control}
        name={`${key}-${controls.indexOf(control)}`}
        // What a part that needs the vision model costs, only while the model
        // is on: the scan runs that part only then.
        cost={
          controls[0] === control && switchOn(props.settings, "vision")
            ? BROWSER_CHECKS[key].new_scan.vision_model?.hint
            : undefined
        }
      />
    ));
}

function OneControl({
  control,
  name,
  cost,
  settings,
  update,
  policy,
  errors,
}: GroupProps & { control: CheckControl; name: string; cost?: string }) {
  const login = policy.mode === "login";
  const hint = [inThisScan(control, login), cost].filter(Boolean).join(" ") || undefined;
  if ("switch" in control) {
    return (
      <SwitchRow
        checked={switchShows(settings, control.switch)}
        onChange={(on) => update(switchTo(control.switch, on))}
        label={control.label}
        hint={hint}
      />
    );
  }
  if ("number" in control) {
    const { least, most } = numberLimits(control.number);
    const limits = `Enter a whole number from ${least.toLocaleString()} to ${most.toLocaleString()}.`;
    return (
      <div className="px-2 py-3">
        <NumberField
          id={NUMBER_IDS[control.number]}
          label={control.label}
          hint={hint ? `${hint} ${limits}` : limits}
          error={errors.find((error) => error.field === control.number)?.message}
          value={Number(settings[control.number as CheckField])}
          min={least}
          max={most}
          step={1}
          onChange={(value) => update({ [control.number]: value })}
          inputClassName="w-36"
        />
      </div>
    );
  }
  return (
    <div className="px-2 py-3">
      <PillGroup
        name={name}
        layout="list"
        label={control.label}
        hint={hint}
        value={chosenAnswer(settings, control.answers)?.value ?? ""}
        onChange={(chosen) => update(control.answers.find((answer) => answer.value === chosen)?.sets ?? {})}
        options={control.answers.map((answer) => ({
          value: answer.value,
          label: answer.label,
          hint: inThisScan(answer, login),
        }))}
      />
    </div>
  );
}
