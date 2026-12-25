import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, RotateCcw } from "lucide-react";
import { api } from "../api/client";
import { Button, Card, LinkButton, PageHeader, StatusMessage } from "../components/ui";
import { AiStatus, aiIsSetUp } from "../components/AiStatus";
import { useAiSetup } from "../hooks/useAiSetup";
import { cn } from "../lib/cn";
import { PRESETS, presetIsOn, presetOffValues, type Preferences } from "../lib/preferences";
import { SETTING_SECTIONS, type Option, type Setting } from "../lib/settingsCatalog";
import {
  resetPreferences,
  setPreference,
  updatePreferences,
  usePreferences,
} from "../hooks/usePreferences";

/**
 * Display and behaviour preferences for this computer.
 *
 * Every change applies the moment it is chosen: there is no Save button to
 * miss. The server is told of one setting only, "Command and AI agents", because
 * it is the server that keeps to it (``audit.web.program_access``); the rest stay
 * in this browser. Each setting is a native
 * radio group, so arrow keys move between its options and a screen reader
 * hears the group's name and description before the choice.
 */
export default function SettingsRoute() {
  const prefs = usePreferences();
  const aiSetup = useAiSetup();
  const programs = useProgramAccess();
  const terminal = useTerminalCommand();
  const [message, setMessage] = useState("");

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Settings"
        subtitle="Saved on this computer and applied right away."
        actions={
          <Button
            type="button"
            onClick={() => {
              resetPreferences();
              // Off is its default. A reset that left it on would tell
              // someone their settings are back while agents keep access.
              if (programs.access?.sign_in_reports) programs.change(false);
              setMessage("Settings reset to defaults.");
            }}
          >
            <RotateCcw className="h-4 w-4" aria-hidden />
            Reset to defaults
          </Button>
        }
      />
      {/* Always in the DOM so the first message is announced, not just shown. */}
      <StatusMessage className={cn("text-sm font-semibold text-fg", message ? "mb-4" : "sr-only")}>
        {message}
      </StatusMessage>

      <div className="space-y-5">
        <Card>
          {/* The explanation above and the presets on a row of their own, so all
              four sit on one line instead of wrapping beside the text. */}
          <div className="flex flex-col gap-3 px-5 py-5">
            <div className="min-w-0">
              <h2 className="section-title">Quick presets</h2>
              <p className="mt-0.5 max-w-measure text-xs text-fg-muted">
                Turn on a starting set of options, then fine-tune below. Select an active preset again to turn it off.
              </p>
            </div>
            <ul className="flex flex-wrap gap-2" aria-label="Quick presets">
              {PRESETS.map((preset) => {
                const on = presetIsOn(prefs, preset);
                return (
                  <li key={preset.id}>
                    {/* A toggle: aria-pressed says on or off, and the tick
                        and filled pill show it without relying on colour. */}
                    {/* eslint-disable-next-line react/forbid-elements -- Keep: a preset toggle pill (aria-pressed); there is no shared toggle-pill component */}
                    <button
                      type="button"
                      aria-pressed={on}
                      onClick={() => {
                        if (on) {
                          updatePreferences(presetOffValues(prefs, preset));
                          setMessage(`${preset.label} preset turned off. Its settings are back to their defaults.`);
                        } else {
                          updatePreferences(preset.values);
                          setMessage(`${preset.label} preset applied.`);
                        }
                      }}
                      className={cn(
                        "inline-flex min-h-target items-center gap-1.5 rounded-full border px-3.5 text-xs font-semibold transition-colors",
                        on
                          ? "border-umich-blue bg-umich-blue text-fg-inverse hover:bg-umich-blue-600"
                          : "btn-quiet border-edge text-fg",
                      )}
                    >
                      {on && <Check className="h-3.5 w-3.5" aria-hidden />}
                      {preset.label}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        </Card>

        {/* Desktop only. A link to its own page, not a row here: rows on
            this page apply at once and stay on this computer, while AI
            setup downloads gigabytes and needs a deliberate step. On/off
            stays on that same page, next to setup and removal. The card
            shows the shared AI state (components/AiStatus.tsx) and one link
            whose words follow it: "Set up AI features" before anything is
            downloaded, the same words as the first-launch page, otherwise
            "Change AI features" (developer, 2026-11-18: the card offered
            "Start AI service" and "Change AI features" side by side, with AI
            off and nothing downloaded). WCAG 2.2 SC 3.2.4 Consistent
            Identification, Level AA. */}
        {aiSetup && (
          <Card className="px-5 py-5">
            <h2 className="section-title">AI features</h2>
            <div className="mt-2">
              <AiStatus />
            </div>
            <LinkButton to="/settings/ai" className="mt-3">
              {aiIsSetUp(aiSetup) ? "Change AI features" : "Set up AI features"}
            </LinkButton>
          </Card>
        )}

        {SETTING_SECTIONS.map((section) => (
          <Card key={section.id} className="overflow-hidden">
            <section aria-labelledby={`settings-${section.id}`}>
              <h2
                id={`settings-${section.id}`}
                className="section-title px-5 pb-1 pt-5"
              >
                {section.title}
              </h2>
              <div className="divide-y divide-border">
                {section.settings.map((row) => (
                  <SettingRow
                    key={row.key}
                    row={row}
                    value={prefs[row.key]}
                    onChange={(value) => setPreference(row.key, value as Preferences[typeof row.key])}
                  />
                ))}
              </div>
            </section>
          </Card>
        ))}

        {/* Last, after how Axcess looks and behaves: most people never use
            the command. The same row as every other setting, with both
            answers in view, rather than a switch used only here (SC 3.2.4
            Consistent Identification, Level AA). The words name what the
            reports can hold and where an agent may send it before the choice,
            so the person decides knowing it (W3C COGA, "Making Content
            Usable", https://www.w3.org/TR/coga-usable/, paraphrased: help
            people understand the result of a choice before they make it).
            One choice for every such report, not one for each: the
            developer's decision, 2026-12-04. */}
        <Card className="overflow-hidden">
          <section aria-labelledby="settings-programs">
            <h2
              id="settings-programs"
              className="section-title px-5 pb-1 pt-5"
            >
              Command and AI agents
            </h2>
            {/* First: the command must be in the terminal before its reports
                matter. Installed app only (``available``): run from source,
                the command is already where the developer runs it. The same
                row and the same "Off"/"On" as the settings above (SC 3.2.4
                Consistent Identification, Level AA). What the server says
                after a change (where it went, to open a new terminal) is a
                polite status under the row, next to the choice it is about,
                not at the top of the page (SC 4.1.3 Status Messages, Level
                AA). Turning it off is the way to remove it: one control for
                one job (W3C COGA, "Making Content Usable",
                https://www.w3.org/TR/coga-usable/, paraphrased). Plan step
                12, 2026-12-10. */}
            {terminal.state?.available && (
              <>
                <SettingRow
                  row={{
                    ...TERMINAL_COMMAND,
                    description: [TERMINAL_COMMAND.description, terminal.state.does]
                      .filter(Boolean)
                      .join(" "),
                  }}
                  value={terminal.state.added ? "on" : "off"}
                  onChange={(value) => terminal.change(value === "on")}
                />
                <StatusMessage className="px-4 pb-3 text-xs text-fg [overflow-wrap:anywhere]">
                  {terminal.working
                    ? "Changing it. On a Mac, macOS may ask for your password."
                    : (terminal.state.note ?? "")}
                </StatusMessage>
              </>
            )}
            {terminal.problem && (
              <p role="alert" className="px-4 py-3 text-sm text-sev-critical">
                {terminal.problem}
              </p>
            )}
            {programs.access && (
              <SettingRow
                row={SIGN_IN_REPORTS}
                value={programs.access.sign_in_reports ? "on" : "off"}
                onChange={(value) => programs.change(value === "on")}
              />
            )}
            {programs.problem && (
              <p role="alert" className="px-4 py-3 text-sm text-sev-critical">
                {programs.problem}
              </p>
            )}
          </section>
        </Card>
      </div>
    </div>
  );
}

const SIGN_IN_REPORTS: Row = {
  label: "Reports made with a sign-in",
  description:
    "Choose if the axcess command and AI agents can use these reports. They can hold pages that only you can see, and an AI agent may send what it reads to the company that runs it. It covers scans after you sign in to a site or to Google, and scans of an address with a user name and password. Other programs on this computer that can open your files can still read the reports.",
  options: [
    { value: "off", label: "Don’t allow" },
    { value: "on", label: "Allow" },
  ],
};

const TERMINAL_COMMAND: Row = {
  label: "The axcess command in your terminal",
  description:
    "Lets you type axcess in a terminal to scan sites and work on reports, even when this window is closed, or give Axcess to an AI agent with axcess mcp.",
  options: [
    { value: "off", label: "Off" },
    { value: "on", label: "On" },
  ],
};

/** The server's answer, changed at once and put back if it fails, as in
 *  useProgramAccess. A refusal says why in the server's own words (a program
 *  of that name that Axcess did not make, a password not given). */
function useTerminalCommand() {
  const client = useQueryClient();
  const key = ["terminal-command"];
  const { data, isError } = useQuery({ queryKey: key, queryFn: api.getTerminalCommand });
  const mutation = useMutation({
    mutationFn: api.setTerminalCommand,
    onSuccess: (saved) => client.setQueryData(key, saved),
    onError: () => void client.invalidateQueries({ queryKey: key }),
  });
  return {
    state: mutation.isPending && data ? { ...data, added: mutation.variables } : data,
    working: mutation.isPending,
    change: mutation.mutate,
    problem: mutation.isError
      ? `Nothing was changed. ${mutation.error instanceof Error ? mutation.error.message : ""}`.trim()
      : isError
        ? "Axcess could not read this setting. Reload the page to try again."
        : null,
  };
}

/** The server's copy of the choice, changed at once and put back if it fails. */
function useProgramAccess() {
  const client = useQueryClient();
  const key = ["program-access"];
  const { data, isError } = useQuery({ queryKey: key, queryFn: api.getProgramAccess });
  const mutation = useMutation({
    mutationFn: (allowed: boolean) => api.setProgramAccess({ sign_in_reports: allowed }),
    onSuccess: (saved) => client.setQueryData(key, saved),
    // What the server really has, after a failure too: never show "Don't
    // allow" when it was not saved.
    onError: () => void client.invalidateQueries({ queryKey: key }),
  });
  return {
    access: mutation.isPending ? { sign_in_reports: mutation.variables } : data,
    change: mutation.mutate,
    problem: mutation.isError
      ? "Your choice was not saved. Try again."
      : isError
        ? "Axcess could not read this setting. Reload the page to try again."
        : null,
  };
}

/** What a row shows; a setting of this browser also has its key. */
type Row = Pick<Setting, "label" | "description" | "choicesBelow"> & { options: ReadonlyArray<Option<string>> };

function SettingRow({
  row,
  value,
  onChange,
}: {
  row: Row;
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div
      className={cn(
        "flex flex-col gap-3 px-5 py-4",
        // Five choices of two words each leave the words beside them a column
        // about 130px wide, so that row keeps them under its words on a wide
        // screen too. Not a drop-down list: every setting here shows all its
        // choices at once (SC 3.2.4 Consistent Identification, Level AA).
        !row.choicesBelow && "xl:flex-row xl:items-center xl:justify-between xl:gap-8",
      )}
    >
      <div className="min-w-0">
        <p id={`${id}-label`} className="text-sm font-semibold text-fg">
          {row.label}
        </p>
        {/* A word wider than the column, such as the file path in the
            terminal command's row, breaks to fit: at 320 px that path ran
            past the card and was cut off (seen 2026-12-10). Ordinary words
            never break, so the other rows look as before. SC 1.4.10
            Reflow, Level AA. */}
        <p id={`${id}-desc`} className="mt-0.5 max-w-measure text-xs text-fg-muted [overflow-wrap:anywhere]">
          {row.description}
        </p>
      </div>
      <div
        role="radiogroup"
        aria-labelledby={`${id}-label`}
        aria-describedby={`${id}-desc`}
        className="segments shrink-0 self-start xl:self-auto"
      >
        {row.options.map((option) => {
          const selected = option.value === value;
          return (
            <label
              key={option.value}
              className={cn(
                "segment cursor-pointer gap-0 whitespace-nowrap border px-3.5 text-xs",
                // Chosen is a raised white card with a border and a tick (the
                // tick is the shared `segment`'s, styles.css): a change of
                // shape, not only of colour. Quieter than the filled chip of a
                // tab, because this page has a dozen of these and each says
                // only how things are. Dark: lighter than its track, as a
                // raised thing is in that theme. It was the card's colour,
                // darker than the track, so the chosen one looked pressed in.
                selected
                  ? "border-border-strong bg-surface text-umich-blue shadow-sm dark:bg-surface-lifted dark:text-fg"
                  : "border-transparent text-fg-muted hover:bg-surface hover:text-fg",
                "has-[:focus-visible]:outline has-[:focus-visible]:outline-[3px] has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-umich-blue",
              )}
            >
              <input
                type="radio"
                name={id}
                value={option.value}
                checked={selected}
                onChange={() => onChange(option.value)}
                // Covers the whole option, invisible, like PillGroup: the
                // label is the radio's own 44 px hit area, in both directions
                // (min-w-target too: a two-character option such as "On" was
                // 41 px wide; SC 2.5.5 Target Size (Enhanced), Level AAA).
                className="absolute inset-0 m-0 h-full w-full cursor-[inherit] appearance-none rounded-2xs opacity-0"
              />
              {option.box !== undefined && (
                <span
                  aria-hidden
                  className="mr-1.5 shrink-0 rounded-[3px] border-[1.5px] border-current"
                  style={{ width: `${option.box}em`, height: `${option.box}em` }}
                />
              )}
              <span style={option.preview}>{option.label}</span>
            </label>
          );
        })}
      </div>
    </div>
  );
}
