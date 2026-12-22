import { AppWindow, BookOpenCheck, FileText } from "lucide-react";
import {
  ALL_DOCUMENTS,
  CHECK_SECTIONS,
  CLICK_THROUGH_COPY,
  ENGINE,
  FORMS_CHOICE,
  GROUPS,
  NUMBERS,
  SIGN_IN_NOTES,
  STANDARD,
  SWITCHES,
  WCAG_VERSION,
} from "./copy";
import { CHECK_LABEL } from "../../lib/terms";
import type { GroupProps } from "./groupProps";
import NumberField from "./NumberField";
import PillGroup from "./PillGroup";
import { isFixed, LIMIT_MIN, switchOn, switchPatch } from "./scanPolicy";
import SettingsGroup, { SwitchList } from "./SettingsGroup";
import SwitchRow from "./SwitchRow";

/**
 * What each page is tested for and with what: the standard (level and WCAG
 * version), the rule check tool, Click-Through, and the browser checks that
 * need a rendered page.
 *
 * Fast scan leaves the browser checks switchable since 2026-12-07 (the
 * developer's choice: the form tells the truth). Fast scan still opens a
 * page in the browser when the page needs scripts to show its content, and
 * the server runs every switched-on browser check there; the form used to
 * grey these switches out and the summary called them off, which was not
 * what the scan did (SC 3.3.2 Labels or Instructions, Level A; the repo's
 * plain-language rule 5, keep text accurate to the code). Click-Through
 * and site search stay off with Fast scan: the server really turns them off.
 *
 * The rule check tool joined this group on 2026-11-02, from "Limits and
 * rule check tool" (see ScanForm): which tool checks the pages is part of
 * what Axcess tests on each page, this group's own description. It sits
 * under the standard it checks against, before the switches that add
 * checks of their own.
 *
 * Since 2026-11-23 (the developer's request, "make Alfa the same logic as
 * axe"), Alfa checks the crawler's own browser tab, in public and sign-in
 * scans alike, so it checks the page states Click-Through opens just as axe
 * does: choosing Alfa no longer turns Click-Through off. Until then Alfa
 * alone disabled the switch, because Alfa opened its own browser and saw
 * each page only as it loaded. Only Fast scan disables it now, and its hint
 * says why (SC 3.3.2 Labels or Instructions, Level A).
 *
 * Any rule check tool works with Fast scan since 2026-12-07 (the
 * developer's choice). Axe and Alfa then behave alike: each checks the
 * pages Fast scan opens in the browser and skips the ones it reads as plain
 * HTML. Until then Alfa opened its own browser for those pages, so Fast scan
 * refused axe, and choosing axe here turned Fast scan off: one control
 * silently changing another, which COGA "Making Content Usable" asks to
 * avoid (https://www.w3.org/TR/coga-usable/, paraphrased: keep controls
 * predictable) and SC 3.2.2 On Input (Level A) covers.
 *
 * Three named parts since 2026-12-18 (the developer's request), each a
 * `section` SettingsGroup with a heading (why, and the look, are on
 * SettingsGroup): Standard (the level, the WCAG version and the rule check
 * tool), Checks on each web page, and Documents (the document check and
 * the three settings that only matter while it is on). The order of the
 * settings is the one they had, but for the form error question, which
 * moved to the end of its part: it is the one question with three answers
 * among on/off switches, and in the middle it broke their run.
 * Rejected: Documents as a fifth disclosure beside Checks, one more row to
 * open where the developer cut the rows from five to four (2026-11-02,
 * ScanForm), for a part Android's guidelines would keep on the same screen
 * below 15 settings.
 */
export default function ChecksGroup({ settings, update, policy, capabilities, errors, fieldIds }: GroupProps) {
  const login = policy.mode === "login";
  const documentsOn = !isFixed(policy, "skip_documents") && switchOn(settings, "documents");
  const alfaOff = capabilities.alfa?.available === false;
  const alfaReason = alfaOff
    ? `${CHECK_LABEL.alfa} is not available: ${capabilities.alfa?.reason ?? "not installed"}.`
    : undefined;
  const clickThroughOn = !settings.static_only && switchOn(settings, "click_through");
  const clickThroughBlocked = settings.static_only ? CLICK_THROUGH_COPY.unavailableStatic : null;

  return (
    <SettingsGroup variant="plain" id="checks" legend={GROUPS.checks.legend} description={GROUPS.checks.description}>
      {/* The parts sit 32px apart, twice the 16px between the settings
          inside one, so the space itself shows where a part ends (Gestalt
          proximity: NN/g, "Proximity Principle in Visual Design",
          https://www.nngroup.com/articles/gestalt-proximity/, paraphrased:
          things close together are read as one group). */}
      <div className="flex flex-col gap-8">
        <SettingsGroup
          variant="section"
          id="checks-standard"
          legend={CHECK_SECTIONS.standard}
          icon={<BookOpenCheck className="h-4 w-4" />}
        >
          <div className="grid gap-5 sm:grid-cols-2">
            <PillGroup
              name="axe-level"
              label={STANDARD.label}
              hint={STANDARD.hint(settings.wcag_version)}
              value={settings.axe_level}
              onChange={(axe_level) => update({ axe_level })}
              options={[
                { value: "A", label: "Level A" },
                { value: "AA", label: "Level AA" },
                { value: "AAA", label: "Level AAA" },
              ]}
            />
            <PillGroup
              name="wcag-version"
              label={WCAG_VERSION.label}
              hint={WCAG_VERSION.hint}
              value={settings.wcag_version}
              onChange={(wcag_version) => update({ wcag_version })}
              options={[
                { value: "2.1", label: "2.1" },
                { value: "2.2", label: "2.2" },
              ]}
            />
          </div>

          <PillGroup
            name="scan-engine"
            label={ENGINE.label}
            hint={alfaReason}
            value={settings.scan_engine}
            onChange={(scan_engine) => update({ scan_engine })}
            options={[
              { value: "axe", label: ENGINE.axe.label, hint: ENGINE.axe.hint },
              { value: "alfa", label: ENGINE.alfa.label, hint: ENGINE.alfa.hint, disabled: alfaOff },
              { value: "both", label: ENGINE.both.label, hint: ENGINE.both.hint, disabled: alfaOff },
            ]}
          />
        </SettingsGroup>

        <SettingsGroup
          variant="section"
          id="checks-pages"
          legend={CHECK_SECTIONS.pages}
          icon={<AppWindow className="h-4 w-4" />}
        >
          <SwitchList>
            <SwitchRow
              checked={switchOn(settings, "click_through")}
              onChange={(on) => update(switchPatch(settings, "click_through", on))}
              disabled={clickThroughBlocked !== null}
              label={SWITCHES.click_through.label}
              hint={
                clickThroughBlocked ??
                (settings.let_buttons_send ? SWITCHES.click_through.hintSends : SWITCHES.click_through.hint)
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
            <SwitchRow
              checked={switchOn(settings, "keyboard")}
              onChange={(on) => update(switchPatch(settings, "keyboard", on))}
              label={SWITCHES.keyboard.label}
              hint={SWITCHES.keyboard.hint}
            />
            {!isFixed(policy, "skip_focus") && (
              <SwitchRow
                checked={switchOn(settings, "focus")}
                onChange={(on) => update(switchPatch(settings, "focus", on))}
                label={SWITCHES.focus.label}
                hint={SWITCHES.focus.hint}
              />
            )}
            {/* The page code check, after focus: like the switches above it, one
                switch per check that needs a browser, worded as what it checks
                (repo plain-language rules: a verb and an object). Its hint says
                it only reads the page, because the switches around it change
                or press the page and a reader deciding whether to turn one off
                needs to know which do (W3C COGA "Making Content Usable",
                https://www.w3.org/TR/coga-usable/, paraphrased: say what will
                happen). Offered in a sign-in scan too (2026-11-16): the two
                forms offer the same settings. */}
            {!isFixed(policy, "skip_markup") && (
              <SwitchRow
                checked={switchOn(settings, "markup")}
                onChange={(on) => update(switchPatch(settings, "markup", on))}
                label={SWITCHES.markup.label}
                hint={SWITCHES.markup.hint}
              />
            )}
            <SwitchRow
              checked={switchOn(settings, "responsive")}
              onChange={(on) => update(switchPatch(settings, "responsive", on))}
              label={SWITCHES.responsive.label}
              hint={SWITCHES.responsive.hint}
            />
            {/* One question with three answers, in place of the old on/off
                switch: don't check forms, check them without sending anything
                (the default for public websites), or check them and send empty
                ones to the site. The developer asked for the sending choice to
                replace the switch (2026-11-04). Rejected: the sending switch
                alone, which either sends by default on every public site or
                loses the safe check by default; and a second switch under this
                one, enabled only when it is on, which splits one decision
                across two controls whose meanings depend on each other (W3C
                COGA "Making Content Usable": one way to do one thing,
                https://www.w3.org/TR/coga-usable/). Native radios in a
                fieldset whose legend names the question (SC 1.3.1 Info and
                Relationships, Level A, technique H71), each answer's risk in
                its own hint (SC 3.3.2 Labels or Instructions, Level A). Offered
                in a sign-in scan too since 2026-11-16 (the developer's decision:
                the two forms offer the same settings), off by default there
                (LOGIN_DEFAULTS), and its hints add that a form is pressed, or
                sent, as the person signed in (SIGN_IN_NOTES). */}
            {/* In a padded row of its own, as the document limit's box is:
                the question is the one fieldset in this list, and a
                fieldset draws its top border around its legend, so the
                list's dividing line ran only to the right of the question's
                words, and its radios sat 8px left of the switches. */}
            {!isFixed(policy, "skip_forms") && (
              <div className="px-2 py-3">
                <PillGroup
                  name="form-check"
                  layout="list"
                  label={SWITCHES.forms.label}
                  hint={login ? `${SWITCHES.forms.hint} ${SIGN_IN_NOTES.forms}` : SWITCHES.forms.hint}
                  value={settings.skip_forms ? "off" : settings.send_empty_forms ? "send" : "page"}
                  onChange={(choice) =>
                    update({ skip_forms: choice === "off", send_empty_forms: choice === "send" })
                  }
                  options={[
                    { value: "off", label: FORMS_CHOICE.off.label },
                    { value: "page", label: FORMS_CHOICE.page.label, hint: FORMS_CHOICE.page.hint },
                    {
                      value: "send",
                      label: FORMS_CHOICE.send.label,
                      hint: login ? `${FORMS_CHOICE.send.hint} ${SIGN_IN_NOTES.sendForms}` : FORMS_CHOICE.send.hint,
                    },
                  ]}
                />
              </div>
            )}
          </SwitchList>
        </SettingsGroup>

        {!isFixed(policy, "skip_documents") && (
          <SettingsGroup
            variant="section"
            id="checks-documents"
            legend={CHECK_SECTIONS.documents}
            icon={<FileText className="h-4 w-4" />}
          >
            <SwitchList>
              {/* The document check, first in Documents: the part above checks
                  the pages; this one checks the files they link to (the report's
                  Documents tab), so it has a part of its own after them. On by
                  default (the developer's request, 2026-11-14). Not disabled in
                  Fast scan: finding a page's links needs no browser. Its hint says
                  what is downloaded and kept, and that files on other sites are
                  downloaded too, since this is the one check that reaches beyond
                  the scanned site (AGENTS.md, Interface language rule 4: never
                  drop a privacy fact). In a sign-in scan its own hint replaces
                  that one: there the files download through the person's
                  signed-in browser, also from other sites, and another site they
                  are signed in to sees that as them (2026-11-30; until then it
                  wrongly said other sites' files were not downloaded). In a
                  public scan that follows robots.txt, a line says Google Drive
                  files will not be downloaded (Google's robots.txt asks scanners
                  not to), so the reader learns it before scanning, not from the
                  report (the developer's request, 2026-11-16). */}
              <SwitchRow
                checked={switchOn(settings, "documents")}
                onChange={(on) => update(switchPatch(settings, "documents", on))}
                label={SWITCHES.documents.label}
                hint={
                  login
                    ? SWITCHES.documents.hintSignedIn
                    : settings.ignore_robots
                      ? SWITCHES.documents.hint
                      : `${SWITCHES.documents.hint} ${SWITCHES.documents.driveRobotsNote}`
                }
              />
              {/* Sign in to Google for Google files (the developer's request,
                  2026-11-26): right under the document check, and only while it
                  is on, because it changes only how that check downloads Google
                  files and reads their dates; with the check off it would do
                  nothing (W3C COGA "Making Content Usable",
                  https://www.w3.org/TR/coga-usable/, paraphrased: group related
                  content). Not indented: the vision model switch under OCR is a
                  dependent switch at the same level, and one pattern is kept for
                  both (SC 3.2.4 Consistent Identification, Level AA). Its own
                  switch, not a choice inside the document switch: on/off of the
                  check and opening a Google window are two decisions, and
                  folding them into one control would make "check documents"
                  mean "and sign in" (one control, one job). In a sign-in scan it
                  works too since 2026-11-26 (the developer's decision: "one flow,
                  two separate browsers, one after another"), in the same place
                  and with the same behaviour, so the two forms offer the same
                  settings (the developer's rule, 2026-11-16; SC 3.2.4 Consistent
                  Identification, Level AA). Its sign-in hint says the Google
                  window is a second, separate one, opened after the site
                  sign-in, and that the site's pages are checked without it, so
                  the reader knows which window is for what before they start
                  (SC 3.3.2 Labels or Instructions, Level A). It changes nothing
                  about the page checks or their browser: the Google browser is
                  the document check's own (audit/linked_files/google_session.py). */}
              {documentsOn && (
                <SwitchRow
                  checked={switchOn(settings, "google")}
                  onChange={(on) => update(switchPatch(settings, "google", on))}
                  label={SWITCHES.google_sign_in.label}
                  hint={login ? SWITCHES.google_sign_in.hintSignInScan : SWITCHES.google_sign_in.hint}
                />
              )}
              {/* How many documents the check downloads (2026-12-18, the
                  developer's request; it was always 200): under the document
                  check, and only while it is on, as the Google switch above, since
                  without the check it would do nothing. The same pair of controls
                  as the page limit in "Where the scan goes": a warning-toned
                  switch for no limit, then the number, off while there is no
                  limit, with words to match ("Download every document it finds",
                  "Maximum documents to download"; SC 3.2.4 Consistent
                  Identification, Level AA). Rejected: a "No limit" choice inside
                  the number box (a 0 or an empty box meaning no limit), which a
                  reader cannot see and a screen reader does not say (SC 3.3.2
                  Labels or Instructions, Level A). The box's hint says every
                  document found is still listed, so the limit is not mistaken for
                  a limit on the report (AGENTS.md, Interface language rule 4). The
                  box sits in the list's own row, with the same padding as the
                  site search settings in "Where the scan goes". */}
              {documentsOn && (
                <SwitchRow
                  tone="warning"
                  checked={settings.all_documents}
                  onChange={(on) => update({ all_documents: on })}
                  label={ALL_DOCUMENTS.label}
                  hint={ALL_DOCUMENTS.hint}
                />
              )}
              {documentsOn && (
                <div className="px-2 py-3">
                  <NumberField
                    id={fieldIds.max_documents}
                    label={NUMBERS.max_documents.label}
                    hint={
                      settings.all_documents
                        ? ALL_DOCUMENTS.maxDocumentsOff
                        : NUMBERS.max_documents.hint(policy.caps.max_documents)
                    }
                    error={
                      settings.all_documents
                        ? undefined
                        : errors.find((error) => error.field === "max_documents")?.message
                    }
                    disabled={settings.all_documents}
                    value={settings.max_documents}
                    min={LIMIT_MIN}
                    max={policy.caps.max_documents}
                    step={1}
                    onChange={(value) => update({ max_documents: value })}
                    inputClassName="w-36"
                  />
                </div>
              )}
            </SwitchList>
          </SettingsGroup>
        )}
      </div>
    </SettingsGroup>
  );
}
