import SearchSettings from "../SearchSettings";
import {
  ALL_PAGES,
  CLICK_THROUGH_COPY,
  GROUPS,
  NUMBERS,
  SEARCH_COPY,
  SIGN_IN_NOTES,
  SWITCHES,
} from "./copy";
import type { GroupProps } from "./groupProps";
import NumberField from "./NumberField";
import { isFixed, LIMIT_MIN, switchOn, switchPatch } from "./scanPolicy";
import SettingsGroup, { SwitchList } from "./SettingsGroup";
import SwitchRow from "./SwitchRow";

/**
 * Where the scan goes and how far: host, subdomains, robots, what it keeps
 * of each page, Click-Through and what its presses may send, search
 * discovery, then the limits (scan every page it finds, maximum pages,
 * maximum link depth).
 *
 * Click-Through moved here from Checks on 2026-12-25 (the developer:
 * "click through is not really a check but discovery"). It tests nothing
 * itself: it opens what a page keeps behind its controls, for the rule check
 * tool to check, and adds the pages those controls lead to. So it answers
 * this group's question, as site search does, and the two sit together: they
 * reach what ordinary links do not, and neither works with Fast scan. The
 * summary beside the form lists it under the same name (ScanSummaryCard; SC
 * 3.2.4 Consistent Identification, Level AA). W3C COGA "Making Content
 * Usable" (https://www.w3.org/TR/coga-usable/, paraphrased): group related
 * content, and put it where people look for it. Rejected: leaving it under
 * Checks, because most of what it opens is on the page being checked. A
 * reader who wants the scan to get past a button asks how far it goes, not
 * what it tests. Also rejected: moving only the sending switch, which shows
 * only while Click-Through is on: a switch in one group would then make
 * another appear or go in a group that may be closed (SC 3.2.2 On Input,
 * Level A, and COGA: keep controls predictable). The report's What was
 * checked still has a Click-Through row, as it has one for site search: it
 * says how much was opened.
 *
 * The limits joined this group on 2026-11-02, from "Limits and rule check
 * tool" (see ScanForm). They come last: first which pages are in reach, then
 * how many of them to visit. Each limit states its range in its own
 * description, and a value out of range is named beside the field as well
 * as in the alert at the top of the form, which opens this group so the
 * alert's link lands on a visible field (ScanForm, GROUP_FIELDS).
 */
export default function CoverageGroup({ settings, update, policy, errors, fieldIds }: GroupProps) {
  const login = policy.mode === "login";
  const clickThroughOn = !settings.static_only && switchOn(settings, "click_through");
  const errorFor = (field: "max_pages" | "max_depth") => errors.find((error) => error.field === field)?.message;
  const offersAllPages = !isFixed(policy, "all_pages");
  const allPages = offersAllPages && settings.all_pages;

  return (
    <SettingsGroup
      id="coverage"
      variant="plain"
      legend={GROUPS.coverage.legend}
      description={GROUPS.coverage.description}
      note={policy.fixedNote}
    >
      <SwitchList>
        <SwitchRow
          checked={switchOn(settings, "whole_host")}
          onChange={(on) => update(switchPatch(settings, "whole_host", on))}
          label={login ? SWITCHES.whole_host_login.label : SWITCHES.whole_host.label}
          hint={login ? SWITCHES.whole_host_login.hint : SWITCHES.whole_host.hint}
        />
        {!isFixed(policy, "include_subdomain") && (
          <SwitchRow
            checked={switchOn(settings, "include_subdomain")}
            onChange={(on) => update(switchPatch(settings, "include_subdomain", on))}
            label={SWITCHES.include_subdomain.label}
            hint={SWITCHES.include_subdomain.hint}
          />
        )}
        {!isFixed(policy, "ignore_robots") && (
          <SwitchRow
            tone="warning"
            checked={switchOn(settings, "ignore_robots")}
            onChange={(on) => update(switchPatch(settings, "ignore_robots", on))}
            label={SWITCHES.ignore_robots.label}
            hint={SWITCHES.ignore_robots.hint}
          />
        )}
        {/* What the scan keeps of each page it covers belongs with what it
            covers; it is not a speed setting. Off by default: on means the
            rendered pages are not stored. */}
        <SwitchRow
          checked={switchOn(settings, "skip_rendered_storage")}
          onChange={(on) => update(switchPatch(settings, "skip_rendered_storage", on))}
          label={SWITCHES.skip_rendered_storage.label}
          hint={SWITCHES.skip_rendered_storage.hint}
        />
        {/* Only Fast scan disables Click-Through, and the server really turns
            it off then; the hint says why (SC 3.3.2 Labels or Instructions,
            Level A). */}
        <SwitchRow
          checked={switchOn(settings, "click_through")}
          onChange={(on) => update(switchPatch(settings, "click_through", on))}
          disabled={settings.static_only}
          label={SWITCHES.click_through.label}
          hint={
            settings.static_only
              ? CLICK_THROUGH_COPY.unavailableStatic
              : settings.let_buttons_send
                ? SWITCHES.click_through.hintSends
                : SWITCHES.click_through.hint
          }
        />
        {/* Let the pressed buttons send (2026-12-22, the developer's
            request): right under Click-Through, and only while it is on,
            as the Google switch is under the document check, because it
            changes only what those presses may do (W3C COGA "Making
            Content Usable", https://www.w3.org/TR/coga-usable/,
            paraphrased: group related content; SC 3.2.4 Consistent
            Identification, Level AA). Off by default and warning-toned:
            the site really acts on each press, so its hint says that, with
            examples, before the reader turns it on (SC 3.3.2 Labels or
            Instructions, Level A). Rejected: on for every scan, which would
            press real buttons on sites nobody meant to change; and a box
            to name the buttons (built and dropped, 2026-12-22), which reached more
            pages but asked the reader to know every button's name first. */}
        {clickThroughOn && (
          <SwitchRow
            tone="warning"
            checked={switchOn(settings, "let_buttons_send")}
            onChange={(on) => update(switchPatch(settings, "let_buttons_send", on))}
            label={SWITCHES.let_buttons_send.label}
            hint={
              login
                ? `${SWITCHES.let_buttons_send.hint} ${SIGN_IN_NOTES.letButtonsSend}`
                : SWITCHES.let_buttons_send.hint
            }
          />
        )}
        {/* Search discovery reaches pages only a search box links to, so it
            decides how much of the site is visited. It needs a browser; any
            rule check tool checks the results (axe, or Alfa since
            2026-11-23). The hint says what it needs and the alert names the
            setting to change (SC 3.3.2 Labels or Instructions, Level A). */}
        <div className="px-2 py-2">
          <SearchSettings
            value={settings.search}
            onChange={(search) => update({ search })}
            disabled={settings.static_only}
            needs={SEARCH_COPY.needs}
            disabledReason={SEARCH_COPY.unavailableStatic}
          />
        </div>
        {offersAllPages && (
          <SwitchRow
            tone="warning"
            checked={allPages}
            onChange={(on) => update({ all_pages: on })}
            label={ALL_PAGES.label}
            hint={ALL_PAGES.hint}
          />
        )}
      </SwitchList>
      <div className="grid gap-x-5 gap-y-4 sm:grid-cols-2">
        <NumberField
          id={fieldIds.max_pages}
          label={NUMBERS.max_pages.label}
          hint={allPages ? ALL_PAGES.maxPagesOff : NUMBERS.max_pages.hint(policy.caps.max_pages)}
          error={allPages ? undefined : errorFor("max_pages")}
          disabled={allPages}
          value={settings.max_pages}
          min={LIMIT_MIN}
          max={policy.caps.max_pages}
          step={1}
          onChange={(value) => update({ max_pages: value })}
          inputClassName="w-36"
        />
        <NumberField
          id={fieldIds.max_depth}
          label={NUMBERS.max_depth.label}
          hint={NUMBERS.max_depth.hint(policy.caps.max_depth)}
          error={errorFor("max_depth")}
          value={settings.max_depth}
          min={LIMIT_MIN}
          max={policy.caps.max_depth}
          step={1}
          onChange={(value) => update({ max_depth: value })}
          inputClassName="w-36"
        />
      </div>
    </SettingsGroup>
  );
}
