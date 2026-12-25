import { Select } from "../ui";
import { BROWSER_WINDOW, GROUPS, NUMBERS, SIGN_IN_NOTES, SWITCHES, USER_AGENT } from "./copy";
import type { GroupProps } from "./groupProps";
import NumberField from "./NumberField";
import PillGroup from "./PillGroup";
import { browserWindow, browserWindowPatch, isFixed, switchOn, switchPatch } from "./scanPolicy";
import SettingsGroup, { SwitchList } from "./SettingsGroup";
import SwitchRow from "./SwitchRow";
import TextField from "./TextField";
import {
  AXCESS_USER_AGENT_CHOICE,
  CHROME_USER_AGENT_CHOICE,
  CUSTOM_USER_AGENT_CHOICE,
  presetFor,
  USER_AGENT_PRESETS,
} from "./userAgents";

// Chrome on this computer first, as the default; Axcess's own name next,
// for a site owner who wants the scanner told apart in their logs; then the
// other browsers and "Type your own" (2026-11-16).
const USER_AGENT_OPTIONS = [
  { value: CHROME_USER_AGENT_CHOICE, label: USER_AGENT.chromeOption },
  { value: AXCESS_USER_AGENT_CHOICE, label: USER_AGENT.axcessOption },
  ...USER_AGENT_PRESETS.map((preset) => ({ value: preset.id, label: preset.label })),
  { value: CUSTOM_USER_AGENT_CHOICE, label: USER_AGENT.customOption },
];

/**
 * How hard the crawler works and whether you can watch it. Fast crawl lives
 * here rather than under Coverage because it is a speed trade, and it is the
 * one switch that can make the form refuse to start: the conflict with
 * axe-core is shown on the switch itself, not only in the alert at the end.
 *
 * It renders inside the "Speed and browser window" disclosure, which already
 * shows its name, so the fieldset is `plain` and its legend is for a screen
 * reader only.
 *
 * "Scanning browser window" is one choice of three: Hidden (headless, the
 * default), Shown, or Open but minimized (2026-12-14). It replaced the
 * "Show the scanning browser window" switch when "Open but minimized" was
 * added. Rejected: a second switch, "Keep the window minimized", under the
 * first, which was the first request. Both switches would have decided
 * whether a window is on screen, and "shown, but minimized" and "not shown"
 * would have been two settings for what looks like one result; the
 * developer chose the single control (2026-12-14). W3C COGA, "Making
 * Content Usable" (https://www.w3.org/TR/coga-usable/), paraphrased: one
 * way to do one thing, and no two controls for one function; SC 3.2.4
 * Consistent Identification, Level AA. It is the shared `PillGroup` in its
 * `list` layout: native radios in a fieldset with a legend (H71), arrow
 * keys between choices, and each choice's hint as its description, because
 * the three need a sentence each to tell apart, which segments on one line
 * cannot hold. The hint says what each choice costs, and what differs
 * behind a sign-in. Offered on both forms: the developer chose to offer
 * "Open but minimized" for public scans too (2026-12-14). Since
 * 2026-12-22 a public scan, too, has one window with a tab per worker
 * (the developer's decision, after windows per page and per worker), so its
 * pages share cookies, which a Hidden scan's do not. Both windowed choices'
 * hints say so on the public form: the results can differ, and the person
 * choosing should know. They also say the scan waits at a bot check, since
 * that needs them to be there.
 *
 * The browser the site sees (user agent) is last, after the choice about
 * the browser window: it is a browser setting too, and it is the one most
 * people never change. One shared `Select` lists Axcess's own name first
 * (the default), then current browsers by name and device, then "Type your
 * own…", which shows a text box under it. Rejected: a text box with a list
 * of suggestions (`<input list>` and `<datalist>`), which would put "type or
 * pick" into one control, but screen readers announce its suggestions
 * unevenly, and each suggestion would be a 120-character string, not a
 * name. Rejected too: a radio group, which is ten rows for a setting that is
 * usually left alone (W3C COGA, "Making Content Usable": keep the page
 * simple, paraphrased; https://www.w3.org/TR/coga-usable/).
 *
 * The exact string a choice sends is shown under it, so a developer can
 * check it without opening developer tools; it is text, not a control.
 * A sign-in scan pins the choice to Axcess's own name (LOGIN_POLICY), so
 * the control is not shown there.
 */
export default function SpeedGroup({ settings, update, policy, errors, fieldIds }: GroupProps) {
  const login = policy.mode === "login";
  const userAgentError = errors.find((error) => error.field === "user_agent")?.message;
  const preset = presetFor(settings.user_agent_choice);

  return (
    <SettingsGroup
      id="speed"
      variant="plain"
      legend={GROUPS.speed.legend}
      description={GROUPS.speed.description}
    >
      <div className="grid gap-x-5 gap-y-4 sm:grid-cols-2">
        <NumberField
          label={NUMBERS.rps.label}
          hint={NUMBERS.rps.hint}
          value={settings.rps}
          min={0.1}
          max={policy.caps.rps}
          step={0.1}
          onChange={(value) => update({ rps: value })}
          inputClassName="w-36"
        />
        {/* One name on both forms, "Pages at once (workers)": to the person
            it is the same choice, how many pages are worked on at the same
            time. A scan does that with browser tabs, or in a hidden public
            scan with a fresh session per page, but that is how it
            works, not what the person decides. It used to be "Signed-in
            tabs" here, a second name for one setting (W3C COGA, "Making
            Content Usable": use the same word for the same thing,
            paraphrased; https://www.w3.org/TR/coga-usable/; and SC 3.2.4
            Consistent Identification, Level AA). The hint differs, because
            the numbers and the sign-out limit do. */}
        <NumberField
          label={NUMBERS.workers.label}
          // The memory note joins the hint while Alfa is chosen: each
          // worker runs its own Alfa (copy.ts, workers_alfa).
          hint={`${login ? NUMBERS.workers_login.hint : NUMBERS.workers.hint}${
            settings.scan_engine === "alfa" || settings.scan_engine === "both"
              ? ` ${NUMBERS.workers_alfa.note}`
              : ""
          }`}
          value={settings.workers}
          min={1}
          max={policy.caps.workers}
          onChange={(value) => update({ workers: value })}
          inputClassName="w-36"
        />
      </div>
      <SwitchList>
        {!isFixed(policy, "static_only") && (
          <SwitchRow
            id={fieldIds.static_only}
            tone="warning"
            checked={switchOn(settings, "static_only")}
            onChange={(on) => update(switchPatch(settings, "static_only", on))}
            label={SWITCHES.static_only.label}
            hint={login ? `${SWITCHES.static_only.hint} ${SIGN_IN_NOTES.staticOnly}` : SWITCHES.static_only.hint}
          />
        )}
      </SwitchList>
      {!isFixed(policy, "show_browser") && (
        <PillGroup
          name="browser-window"
          layout="list"
          label={BROWSER_WINDOW.label}
          value={browserWindow(settings)}
          onChange={(choice) => update(browserWindowPatch(choice))}
          options={[
            {
              value: "hidden",
              label: BROWSER_WINDOW.hidden.label,
              hint: login
                ? `${BROWSER_WINDOW.hidden.hint} ${BROWSER_WINDOW.hidden.loginNote}`
                : BROWSER_WINDOW.hidden.hint,
            },
            {
              value: "shown",
              label: BROWSER_WINDOW.shown.label,
              hint: login ? BROWSER_WINDOW.shown.hint : `${BROWSER_WINDOW.shown.hint} ${BROWSER_WINDOW.shown.publicNote}`,
            },
            {
              value: "minimized",
              label: BROWSER_WINDOW.minimized.label,
              hint: `${BROWSER_WINDOW.minimized.hint} ${
                login ? BROWSER_WINDOW.minimized.loginNote : BROWSER_WINDOW.minimized.publicNote
              }`,
            },
          ]}
        />
      )}
      {!isFixed(policy, "user_agent_choice") && (
        <div className="flex min-w-0 flex-col gap-3">
          <Select
            id="scan-user-agent-choice"
            label={USER_AGENT.label}
            stacked
            hint={login ? `${USER_AGENT.hint} ${SIGN_IN_NOTES.userAgent}` : USER_AGENT.hint}
            value={settings.user_agent_choice}
            onChange={(value) => update({ user_agent_choice: value })}
            options={USER_AGENT_OPTIONS}
          />
          {settings.user_agent_choice === CUSTOM_USER_AGENT_CHOICE ? (
            <TextField
              id={fieldIds.user_agent}
              label={USER_AGENT.customLabel}
              hint={USER_AGENT.customHint}
              value={settings.user_agent}
              onChange={(value) => update({ user_agent: value })}
              error={userAgentError}
            />
          ) : preset ? (
            <div className="flex flex-col gap-1 text-xs text-fg-muted">
              <p>
                {USER_AGENT.sends} <code className="break-all font-mono text-fg">{preset.value}</code>
              </p>
              {preset.phone && <p>{USER_AGENT.phone}</p>}
            </div>
          ) : (
            <p className="text-xs text-fg-muted">
              {settings.user_agent_choice === AXCESS_USER_AGENT_CHOICE ? USER_AGENT.sendsAxcess : USER_AGENT.sendsChrome}
            </p>
          )}
        </div>
      )}
    </SettingsGroup>
  );
}
