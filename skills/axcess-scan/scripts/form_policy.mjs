#!/usr/bin/env node
// Runs the New scan form's own settings code, from the installed Axcess, so
// a scan started from chat sends exactly what the form would send.
//
// The form keeps its defaults, limits, validation, request bodies and words
// in plain TypeScript (scanPolicy.ts, copy.ts, userAgents.ts). This script
// bundles those files with the esbuild the web interface already installs,
// then calls their functions. No default, limit or label is copied here.
//
// A few rules live in the form's screen components instead: which checks a
// computer cannot run, what choosing a rule check tool does to a fast scan,
// and the sentences of the "What this scan will do" card. Those are mirrored
// below and marked "Mirrors:" with the file they come from.
// tests/ui/test_skill_form_parity.py compares this script with the real form.
//
// The axcess-report skill calls it too (`reading`), for the words the Issues
// page and the issue guidance use: "How sure", statuses, check names and the
// WCAG criterion line. Those come from lib/terms.ts and lib/labels.ts, like
// the form's.
//
// Usage:
//   node form_policy.mjs --frontend DIR describe --pathway public|sign-in
//   node form_policy.mjs --frontend DIR build     (request JSON on stdin)
//   node form_policy.mjs --frontend DIR words     (request JSON on stdin)
//   node form_policy.mjs --frontend DIR report    (request JSON on stdin)
//   node form_policy.mjs --frontend DIR reading   (request JSON on stdin)
// Prints one JSON object. Exit codes: 0 done, 2 bad input, 5 the form's code
// could not be loaded.

import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const EXIT = { done: 0, badInput: 2, unavailable: 5 };

/** The form's code is missing or has changed shape. */
class Unavailable extends Error {}

/** The request itself is wrong (not a setting's value, which is a field error). */
class BadInput extends Error {}

const ENTRY = [
  'export * as policy from "./src/components/newScan/scanPolicy";',
  'export * as copy from "./src/components/newScan/copy";',
  'export * as userAgents from "./src/components/newScan/userAgents";',
  'export * as terms from "./src/lib/terms";',
  'export * as labels from "./src/lib/labels";',
  'export * as scanProgress from "./src/lib/scanProgress";',
].join("\n");

// Every name this script calls. A missing one stops the script with a clear
// message, so a renamed export can never turn into a silently different scan.
const REQUIRED = {
  policy: [
    "policyFor",
    "applyPolicy",
    "isFixed",
    "isDefault",
    "validateScan",
    "publicPayload",
    "toLocalLoginPayload",
    "switchOn",
    "switchPatch",
    "checkInventory",
    "limitText",
    "LIMIT_MIN",
  ],
  copy: [
    "TAB_PUBLIC",
    "TAB_LOGIN",
    "GROUPS",
    "SWITCHES",
    "FORMS_CHOICE",
    "NUMBERS",
    "ALL_PAGES",
    "STANDARD",
    "WCAG_VERSION",
    "ENGINE",
    "USER_AGENT",
    "SIGN_IN_NOTES",
    "AUTHORIZATION",
    "IMAGE_ACK",
    "SUBMIT",
    "ERRORS",
    "SIGN_IN",
    "SUMMARY",
    "RAIL_LABELS",
    "CLICK_THROUGH_COPY",
  ],
  userAgents: [
    "USER_AGENT_PRESETS",
    "CHROME_USER_AGENT_CHOICE",
    "AXCESS_USER_AGENT_CHOICE",
    "CUSTOM_USER_AGENT_CHOICE",
    "presetFor",
  ],
  terms: [
    "CHECK_LABEL",
    "IMPACT_LABEL",
    "SCAN_END_LABEL",
    "scanStatusLabel",
    "FIX_BRIEF_REDACTION_LIMITS",
    "FIX_BRIEF_SCOPE_NOTE",
    "STATUS_LABEL",
    "REVIEW_TYPE_LABEL",
    "CHECK_METHOD_LABEL",
    "CHECK_METHOD_BLURB",
  ],
  labels: [
    "unvisitedPagesText",
    "REVIEW_LANES",
    "REVIEW_LANE_LABELS",
    "REVIEW_LANE_HELP",
    "FINDING_TYPE_LABELS",
    "CLICK_THROUGH_STATES_LABEL",
    "whereFoundText",
    "alsoWcagText",
  ],
  scanProgress: ["checkedShare", "checkedCountText", "formatScanEta"],
};

async function loadForm(frontendDir) {
  const packageJson = path.join(frontendDir, "package.json");
  if (!fs.existsSync(packageJson)) {
    throw new Unavailable(`There is no Axcess web interface code at ${frontendDir}.`);
  }
  let esbuild;
  try {
    esbuild = createRequire(packageJson)("esbuild");
  } catch {
    throw new Unavailable(
      "The web interface's packages are not installed, so the form's settings code cannot be read. Run the install step again.",
    );
  }
  let built;
  try {
    built = await esbuild.build({
      stdin: { contents: ENTRY, resolveDir: frontendDir, sourcefile: "form-policy-entry.ts", loader: "ts" },
      bundle: true,
      format: "esm",
      platform: "node",
      write: false,
      logLevel: "silent",
    });
  } catch (error) {
    const reason = String(error?.message ?? error).split("\n")[0];
    throw new Unavailable(`The form's settings code could not be read: ${reason}`);
  }
  const source = built.outputFiles[0].text;
  const form = await import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);
  for (const [space, names] of Object.entries(REQUIRED)) {
    for (const name of names) {
      if (!form[space] || !(name in form[space])) {
        throw new Unavailable(
          `This version of Axcess no longer has ${space}.${name} in its form code. The Axcess skills need an update before they can work with this version.`,
        );
      }
    }
  }
  return form;
}

function policyOf(form, pathway) {
  if (pathway !== "public" && pathway !== "sign-in") {
    throw new BadInput('The pathway must be "public" or "sign-in".');
  }
  return form.policy.policyFor(pathway === "sign-in" ? "login" : "public");
}

// Mirrors: LocalAiGroup.tsx and ChecksGroup.tsx. What this computer cannot
// run, in the form's words. `null` capabilities mean "not known yet", and
// nothing is refused on a guess.
function availability(form, capabilities) {
  const local = capabilities?.local ?? null;
  const alfa = capabilities?.alfa ?? null;
  const alfaOff = alfa?.available === false;
  return {
    ocr: {
      off: local?.ocr?.available === false,
      reason: "Reading text inside images (Tesseract OCR) is not available on this computer.",
    },
    vision: {
      off: local?.vision?.available === false,
      reason: local?.vision?.reason ?? "The vision model is not ready on this computer.",
    },
    semantic: {
      off: local?.semantic?.available === false,
      reason: local?.semantic?.reason ?? "The AI language models are not ready on this computer.",
    },
    alfa: {
      off: alfaOff,
      reason: `${form.terms.CHECK_LABEL.alfa} is not available: ${alfa?.reason ?? "not installed"}.`,
    },
  };
}

// Mirrors: LocalAiGroup.tsx, the motion switch's hint. Its screenshot
// review needs the vision model, and with AI off only the browser checks
// run, so the hint ends with which of these this computer will do. Without
// that ending it promises layout checks that may not run.
function motionHint(copy, local) {
  const hint = copy.SWITCHES.motion.hint;
  if (local?.ai_enabled === false) return `${hint} AI is off; only the regular browser checks run.`;
  if (local?.vision?.available) return `${hint} Adds one vision model review per page.`;
  return `${hint} The vision model review starts once the model is installed on this computer.`;
}

function formsChoice(settings) {
  // Mirrors: ChecksGroup.tsx, the form error check's three answers.
  return settings.skip_forms ? "off" : settings.send_empty_forms ? "send" : "page";
}

/** Every setting this skill can change, in the form's four groups and order. */
function catalog(form, policy, capabilities) {
  const { copy, userAgents } = form;
  const { switchOn } = form.policy;
  const login = policy.mode === "login";
  const caps = policy.caps;
  const defaults = policy.defaults;
  const can = availability(form, capabilities);

  const toggle = (key, group, words, extra = {}) => ({
    key,
    kind: "switch",
    group,
    label: words.label,
    hint: words.hint,
    default: switchOn(defaults, key),
    ...extra,
  });
  const unavailable = (state) => (state.off ? { available: false, unavailable_reason: state.reason } : {});

  return [
    {
      key: "max_pages",
      kind: "number",
      group: "coverage",
      label: copy.NUMBERS.max_pages.label,
      hint: copy.NUMBERS.max_pages.hint(caps.max_pages),
      // The form shows this in place of the hint while "Scan every page it finds" is on.
      all_pages_note: copy.ALL_PAGES.maxPagesOff,
      default: defaults.max_pages,
      min: form.policy.LIMIT_MIN,
      max: caps.max_pages,
      whole: true,
    },
    {
      key: "all_pages",
      kind: "switch",
      group: "coverage",
      label: copy.ALL_PAGES.label,
      hint: copy.ALL_PAGES.hint,
      default: Boolean(defaults.all_pages),
    },
    {
      key: "max_depth",
      kind: "number",
      group: "coverage",
      label: copy.NUMBERS.max_depth.label,
      hint: copy.NUMBERS.max_depth.hint(caps.max_depth),
      default: defaults.max_depth,
      min: form.policy.LIMIT_MIN,
      max: caps.max_depth,
      whole: true,
    },
    toggle("whole_host", "coverage", login ? copy.SWITCHES.whole_host_login : copy.SWITCHES.whole_host),
    toggle("include_subdomain", "coverage", copy.SWITCHES.include_subdomain),
    toggle("ignore_robots", "coverage", copy.SWITCHES.ignore_robots),
    toggle("skip_rendered_storage", "coverage", copy.SWITCHES.skip_rendered_storage, {
      // Mirrors: CoverageGroup.tsx, the hint it shows during a fast scan, when the switch is off.
      fast_scan_note: "A fast scan has no saved copies to keep.",
    }),
    {
      key: "axe_level",
      kind: "choice",
      group: "checks",
      label: copy.STANDARD.label,
      hint: copy.STANDARD.hint(defaults.wcag_version),
      default: defaults.axe_level,
      choices: ["A", "AA", "AAA"].map((value) => ({ value, label: `Level ${value}` })),
    },
    {
      key: "wcag_version",
      kind: "choice",
      group: "checks",
      label: copy.WCAG_VERSION.label,
      hint: copy.WCAG_VERSION.hint,
      default: defaults.wcag_version,
      choices: ["2.1", "2.2"].map((value) => ({ value, label: `WCAG ${value}` })),
    },
    {
      key: "scan_engine",
      kind: "choice",
      group: "checks",
      label: copy.ENGINE.label,
      default: defaults.scan_engine,
      choices: ["axe", "alfa", "both"].map((value) => ({
        value,
        label: copy.ENGINE[value].label,
        hint: copy.ENGINE[value].hint,
        ...(value === "axe" ? {} : unavailable(can.alfa)),
      })),
    },
    toggle("click_through", "checks", copy.SWITCHES.click_through),
    toggle("keyboard", "checks", copy.SWITCHES.keyboard),
    toggle("focus", "checks", copy.SWITCHES.focus),
    toggle("markup", "checks", copy.SWITCHES.markup),
    {
      key: "forms",
      kind: "choice",
      group: "checks",
      label: copy.SWITCHES.forms.label,
      hint: copy.SWITCHES.forms.hint,
      ...(login ? { sign_in_note: copy.SIGN_IN_NOTES.forms } : {}),
      default: formsChoice(defaults),
      choices: [
        { value: "off", label: copy.FORMS_CHOICE.off.label },
        { value: "page", label: copy.FORMS_CHOICE.page.label, hint: copy.FORMS_CHOICE.page.hint },
        {
          value: "send",
          label: copy.FORMS_CHOICE.send.label,
          hint: copy.FORMS_CHOICE.send.hint,
          ...(login ? { sign_in_note: copy.SIGN_IN_NOTES.sendForms } : {}),
        },
      ],
    },
    toggle("responsive", "checks", copy.SWITCHES.responsive),
    // Mirrors: ChecksGroup.tsx, which adds the Google Drive note to the
    // public hint while the scan follows robots.txt. Here the settings are
    // the tab's defaults, so the note is added when the default follows it.
    toggle("documents", "checks", {
      label: copy.SWITCHES.documents.label,
      hint: login
        ? copy.SWITCHES.documents.hintSignedIn
        : defaults.ignore_robots
          ? copy.SWITCHES.documents.hint
          : `${copy.SWITCHES.documents.hint} ${copy.SWITCHES.documents.driveRobotsNote}`,
    }),
    toggle("ocr", "localAi", copy.SWITCHES.ocr, unavailable(can.ocr)),
    toggle("vision", "localAi", copy.SWITCHES.vision, { needs: "ocr", ...unavailable(can.vision) }),
    toggle("semantic", "localAi", copy.SWITCHES.semantic, unavailable(can.semantic)),
    toggle("motion", "localAi", {
      label: copy.SWITCHES.motion.label,
      hint: motionHint(copy, capabilities?.local ?? null),
    }),
    toggle("static_only", "speed", copy.SWITCHES.static_only, login ? { sign_in_note: copy.SIGN_IN_NOTES.staticOnly } : {}),
    toggle("show_browser", "speed", copy.SWITCHES.show_browser),
    {
      key: "rps",
      kind: "number",
      group: "speed",
      label: copy.NUMBERS.rps.label,
      hint: copy.NUMBERS.rps.hint,
      default: defaults.rps,
      // Mirrors: SpeedGroup.tsx, the number field's own limits.
      min: 0.1,
      max: caps.rps,
      whole: false,
    },
    {
      key: "workers",
      kind: "number",
      group: "speed",
      label: copy.NUMBERS.workers.label,
      hint: login ? copy.NUMBERS.workers_login.hint : copy.NUMBERS.workers.hint,
      alfa_note: copy.NUMBERS.workers_alfa.note,
      default: defaults.workers,
      min: 1,
      max: caps.workers,
      whole: true,
    },
    {
      key: "user_agent_choice",
      kind: "choice",
      group: "speed",
      label: copy.USER_AGENT.label,
      hint: copy.USER_AGENT.hint,
      ...(login ? { sign_in_note: copy.SIGN_IN_NOTES.userAgent } : {}),
      default: defaults.user_agent_choice,
      choices: [
        { value: userAgents.CHROME_USER_AGENT_CHOICE, label: copy.USER_AGENT.chromeOption, hint: copy.USER_AGENT.sendsChrome },
        { value: userAgents.AXCESS_USER_AGENT_CHOICE, label: copy.USER_AGENT.axcessOption, hint: copy.USER_AGENT.sendsAxcess },
        ...userAgents.USER_AGENT_PRESETS.map((preset) => ({
          value: preset.id,
          label: preset.label,
          ...(preset.phone ? { hint: copy.USER_AGENT.phone } : {}),
        })),
      ],
    },
  ];
}

// The form's own switches (scanPolicy.ts SwitchKey) that this skill offers.
const SWITCHES_VIA_PATCH = new Set([
  "whole_host",
  "include_subdomain",
  "ignore_robots",
  "skip_rendered_storage",
  "click_through",
  "keyboard",
  "focus",
  "markup",
  "responsive",
  "documents",
  "ocr",
  "vision",
  "semantic",
  "motion",
  "static_only",
  "show_browser",
]);

function asSwitch(value) {
  if (typeof value === "boolean") return value;
  const text = String(value).trim().toLowerCase();
  if (["on", "true", "yes", "1"].includes(text)) return true;
  if (["off", "false", "no", "0"].includes(text)) return false;
  return null;
}

function asNumber(value) {
  if (typeof value === "number") return value;
  const text = String(value).trim().replace(/,/g, "");
  return text === "" ? Number.NaN : Number(text);
}

/**
 * One change the person asked for: a patch to the settings, or the reason it
 * cannot be made. Values arrive as text from the command line.
 */
function applyChange(form, policy, settings, descriptors, key, raw, can) {
  const { copy, userAgents } = form;
  const refuse = (message) => ({ error: { field: key, message } });
  const formOnly = (name) =>
    refuse(`This skill does not handle "${name}". Use the New scan form in Axcess for that setting.`);

  if (key === "google" || key === "google_sign_in") return formOnly(copy.SWITCHES.google_sign_in.label);
  if (key === "search") return formOnly("Search box");
  if (key === "user_agent") return formOnly(copy.USER_AGENT.customLabel);

  const descriptor = descriptors.find((item) => item.key === key);
  if (!descriptor) {
    return refuse(`"${key}" is not a setting of the New scan form. Run the settings command to list them.`);
  }

  if (descriptor.kind === "switch") {
    const on = asSwitch(raw);
    if (on === null) return refuse(`${descriptor.label}: say on or off.`);
    if (key === "all_pages") return { patch: { all_pages: on } };
    if (!SWITCHES_VIA_PATCH.has(key)) return refuse(`"${key}" cannot be changed here.`);
    if (on && key === "ocr" && can.ocr.off) return refuse(can.ocr.reason);
    if (on && key === "vision") {
      // Mirrors: LocalAiGroup.tsx, where the switch is disabled in both cases.
      if (!form.policy.switchOn(settings, "ocr")) {
        return refuse(
          `Turn on "${copy.SWITCHES.ocr.label}" first. The vision model only looks at images where text was found.`,
        );
      }
      if (can.vision.off) return refuse(can.vision.reason);
    }
    if (on && key === "semantic" && can.semantic.off) return refuse(can.semantic.reason);
    if (on && key === "click_through" && settings.static_only) {
      return refuse(copy.CLICK_THROUGH_COPY.unavailableStatic);
    }
    return { patch: form.policy.switchPatch(settings, key, on) };
  }

  if (descriptor.kind === "number") {
    const value = asNumber(raw);
    if (!Number.isFinite(value)) return refuse(`${descriptor.label} must be a number.`);
    if (key === "max_pages" || key === "max_depth") return { patch: { [key]: value } }; // validateScan names the range
    if (descriptor.whole && !Number.isInteger(value)) return refuse(`${descriptor.label} must be a whole number.`);
    if (value < descriptor.min || value > descriptor.max) {
      return refuse(`${descriptor.label} must be from ${descriptor.min} to ${descriptor.max}.`);
    }
    return { patch: { [key]: value } };
  }

  const value = String(raw).trim();
  if (key === "user_agent_choice" && value === userAgents.CUSTOM_USER_AGENT_CHOICE) {
    return formOnly(copy.USER_AGENT.customLabel);
  }
  const choice = descriptor.choices.find((item) => item.value.toLowerCase() === value.toLowerCase());
  if (!choice) {
    const allowed = descriptor.choices.map((item) => item.value).join(", ");
    return refuse(`${descriptor.label}: choose one of ${allowed}.`);
  }
  if (choice.available === false) return refuse(choice.unavailable_reason);
  if (key === "forms") {
    // Mirrors: ChecksGroup.tsx, the radio group's onChange.
    return { patch: { skip_forms: choice.value === "off", send_empty_forms: choice.value === "send" } };
  }
  if (key === "scan_engine") {
    // Mirrors: ChecksGroup.tsx. A fast scan can only run Alfa, so choosing
    // another tool turns the fast scan off.
    const patch = { scan_engine: choice.value };
    if (choice.value !== "alfa" && settings.static_only) patch.static_only = false;
    return { patch };
  }
  return { patch: { [key]: choice.value } };
}

function currentValue(form, settings, descriptor) {
  if (descriptor.key === "forms") return formsChoice(settings);
  if (descriptor.key === "all_pages") return Boolean(settings.all_pages);
  if (descriptor.kind === "switch") return form.policy.switchOn(settings, descriptor.key);
  return settings[descriptor.key];
}

// Mirrors: ScanSummaryCard.tsx, the "What this scan will do" card.
function summarize(form, policy, settings, capabilities, preview) {
  const { copy, userAgents, terms } = form;
  const { checkInventory, isDefault, isFixed, limitText, switchOn } = form.policy;
  const login = policy.mode === "login";
  const can = availability(form, capabilities);

  const engine =
    settings.scan_engine === "both"
      ? "Rule checks (axe and Alfa)"
      : settings.scan_engine === "alfa"
        ? terms.CHECK_LABEL.alfa
        : terms.CHECK_LABEL.axe;

  const scope = [
    {
      label: login ? copy.RAIL_LABELS.whole_host_login : copy.RAIL_LABELS.whole_host,
      on: switchOn(settings, "whole_host"),
    },
  ];
  if (!isFixed(policy, "include_subdomain")) {
    scope.push({ label: copy.RAIL_LABELS.include_subdomain, on: switchOn(settings, "include_subdomain") });
  }
  const inventory = checkInventory(settings, policy);
  const checks = [
    { label: copy.RAIL_LABELS.click_through, on: switchOn(settings, "click_through") && !settings.static_only },
    ...inventory.map((item) => ({ label: copy.RAIL_LABELS[item.key], on: item.on })),
  ];

  const pagesLine =
    settings.all_pages && !isFixed(policy, "all_pages")
      ? `Every page it finds, ${limitText(settings.max_depth)} clicks deep`
      : `Up to ${limitText(settings.max_pages)} pages, ${limitText(settings.max_depth)} clicks deep`;
  const preset = userAgents.presetFor(settings.user_agent_choice);
  const pages = [
    pagesLine,
    settings.ignore_robots ? "Ignores robots.txt" : "Follows robots.txt",
    switchOn(settings, "include_subdomain") ? "Includes subdomains" : null,
    settings.static_only ? copy.SUMMARY.htmlOnly : null,
    settings.user_agent_choice === userAgents.CUSTOM_USER_AGENT_CHOICE
      ? copy.SUMMARY.userAgentCustom
      : settings.user_agent_choice === userAgents.AXCESS_USER_AGENT_CHOICE
        ? copy.SUMMARY.userAgentAxcess
        : preset
          ? copy.SUMMARY.userAgent(preset.label)
          : null,
  ].filter(Boolean);

  const skipsStorage = settings.skip_rendered_storage && !settings.static_only;
  const notIncluded = [
    login ? copy.SUMMARY.noOtherSites : copy.SUMMARY.noSignIn,
    ...scope.filter((line) => !line.on).map((line) => line.label),
    ...checks.filter((line) => !line.on).map((line) => line.label),
    ...(skipsStorage ? [copy.SUMMARY.noRenderedCopies] : []),
    ...(skipsStorage && !settings.skip_interaction ? [copy.SUMMARY.noSavedStates] : []),
    ...(skipsStorage && login ? [copy.SUMMARY.noScreenshots] : []),
  ];

  const usesLocalModels = inventory.some((item) => item.on && item.group === "localAi" && item.key !== "ocr");
  const notes = [];
  if (can.alfa.off && settings.scan_engine !== "axe") {
    notes.push(
      `${terms.CHECK_LABEL.alfa} is not available, so this scan uses ${terms.CHECK_LABEL.axe}. Reason: ${capabilities?.alfa?.reason ?? "not installed"}.`,
    );
  }
  // The form adds this to the Workers hint while Alfa is chosen (SpeedGroup.tsx,
  // copy.ts workers_alfa); a summary read in chat needs it too.
  if (!can.alfa.off && settings.scan_engine !== "axe") notes.push(copy.NUMBERS.workers_alfa.note);
  // The form shows this in the switch's hint; a summary read in chat needs it too.
  if (can.ocr.off && switchOn(settings, "ocr")) notes.push(can.ocr.reason);
  if (login) notes.push(copy.SUMMARY.loginPrivacy);
  if (usesLocalModels) notes.push(copy.SUMMARY.localModels);

  let website = null;
  if (preview && !preview.error && preview.host) {
    website = {
      scope: preview.whole_host ? `Every page on ${preview.host}` : `${preview.host}${preview.path_prefix}`,
      note: `${preview.whole_host ? "Whole website" : "This section only"}${login ? ", after you sign in" : ", public pages"}`,
    };
  }

  return {
    title: copy.SUMMARY.title,
    state: isDefault(settings, policy) ? copy.SUMMARY.defaultState : copy.SUMMARY.customized,
    labels: {
      website: copy.SUMMARY.site,
      pages: copy.SUMMARY.coverage,
      standard: copy.SUMMARY.standard,
      checks: copy.SUMMARY.checks,
      not_included: copy.SUMMARY.notIncluded,
    },
    website,
    pages,
    standard: `WCAG ${settings.wcag_version} Level ${settings.axe_level}, checked with ${engine}`,
    checks: checks.filter((line) => line.on).map((line) => line.label),
    not_included: notIncluded.length ? notIncluded : [copy.SUMMARY.nothingLeftOut],
    notes,
    footnote: copy.SUMMARY.footnote,
  };
}

function describe(form, request) {
  const { copy } = form;
  const policy = policyOf(form, request.pathway);
  const login = policy.mode === "login";
  return {
    ok: true,
    pathway: request.pathway,
    tab: login ? copy.TAB_LOGIN : copy.TAB_PUBLIC,
    route: login ? "/api/local-login-scans" : "/api/scans",
    website_address: { label: policy.urlLabel, help: policy.urlHelp, example: policy.urlPlaceholder },
    start: { label: policy.submitLabel, note: policy.submitNote },
    groups: copy.GROUPS,
    settings: catalog(form, policy, request.capabilities ?? null),
    ...(login
      ? {
          authorization: copy.AUTHORIZATION,
          image_confirmation: copy.IMAGE_ACK,
        }
      : {}),
    form_only: [copy.SWITCHES.google_sign_in.label, "Search box", copy.USER_AGENT.customLabel],
  };
}

function build(form, request) {
  const { copy } = form;
  const policy = policyOf(form, request.pathway);
  const login = policy.mode === "login";
  const capabilities = request.capabilities ?? null;
  const can = availability(form, capabilities);
  const descriptors = catalog(form, policy, capabilities);
  if (typeof request.url !== "string") throw new BadInput("The request needs a website address in url.");

  let settings = form.policy.applyPolicy({ ...policy.defaults, url: request.url }, policy);
  const errors = [];
  for (const change of request.changes ?? []) {
    if (!Array.isArray(change) || change.length !== 2) {
      throw new BadInput("Each change is a pair: [setting, value].");
    }
    const [key, raw] = change;
    const result = applyChange(form, policy, settings, descriptors, String(key), raw, can);
    if (result.error) errors.push(result.error);
    else settings = form.policy.applyPolicy({ ...settings, ...result.patch }, policy);
  }

  const authorized = request.authorized === true;
  const imageAck = request.image_ack === true;
  errors.push(...form.policy.validateScan(settings, policy, { authorized, imageAck }));

  const preview = request.scope_preview ?? null;
  if (preview?.error) errors.push({ field: "url", message: String(preview.error) });

  const body = login
    ? form.policy.toLocalLoginPayload(settings, { imageAck })
    : form.policy.publicPayload(settings);
  const address = login ? body.seed_url : body.url;

  const changed = descriptors
    .map((descriptor) => ({ descriptor, to: currentValue(form, settings, descriptor) }))
    .filter(({ descriptor, to }) => to !== descriptor.default)
    .map(({ descriptor, to }) => ({ key: descriptor.key, label: descriptor.label, from: descriptor.default, to }));

  return {
    ok: errors.length === 0,
    pathway: request.pathway,
    route: login ? "/api/local-login-scans" : "/api/scans",
    errors,
    // What the form asks the server before it shows the Website line.
    scope_query: { url: address, whole_host: Boolean(settings.whole_host) },
    // No body while anything is wrong. The form's sign-in body always says
    // the scan is authorized, because the form builds it only after its
    // checkbox is ticked; here that check is `errors`, so a body must never
    // leave this script without it.
    body: errors.length === 0 ? body : null,
    changed,
    summary: summarize(form, policy, settings, capabilities, preview),
    ...(login
      ? {
          confirmations: {
            authorization: { ...copy.AUTHORIZATION, given: authorized },
            // Mirrors: scanPolicy.ts validateScan, which asks for it only
            // while the image text switch is on.
            images: {
              label: copy.IMAGE_ACK.label,
              hint: settings.skip_vlm ? copy.IMAGE_ACK.hintOcr : copy.IMAGE_ACK.hintVision,
              needed: !settings.skip_ocr,
              given: imageAck,
            },
          },
        }
      : {}),
  };
}

// Mirrors: ReportSummary.tsx (ReportScanNote, "How this scan ran") for the
// facts, and the Issues table for each row's words. The numbers and names
// arrive already chosen by axcess_scan.py, which never passes element code.
// Mirrors: the Issues table's "WCAG criterion" cell (IssueTableRow in
// routes/Issues.tsx) and its ConformanceBadge.tsx: the criterion with its
// level, or with "Best practice" when the scan's standard does not require
// it (Axcess's "BP", such as a WCAG 2.2 criterion in a WCAG 2.1 scan), or
// "Best practice" alone when the rule has no criterion. Without that word
// a criterion reads as one the standard requires.
function criterionText(row) {
  if (!row.wcag_sc) return "Best practice";
  const name = row.wcag_name ? ` ${row.wcag_name}` : "";
  const level = ["A", "AA", "AAA"].includes(row.conformance)
    ? `, Level ${row.conformance}`
    : row.conformance === "BP"
      ? ", Best practice"
      : "";
  return `WCAG ${row.wcag_sc}${name}${level}`;
}

function report(form, request) {
  const { copy, labels, terms } = form;
  const scan = request.scan;
  if (!scan || typeof scan !== "object" || !scan.coverage) {
    throw new BadInput("The request needs the scan's details in scan.");
  }
  const coverage = scan.coverage;
  const count = (value) => Number(value ?? 0).toLocaleString();
  const pages = (value) => `${count(value)} ${value === 1 ? "page" : "pages"}`;
  const ended = terms.SCAN_END_LABEL[coverage.ended] ?? String(coverage.ended);

  const facts = [
    [
      "How it ended",
      coverage.ended === "page_limit" && coverage.page_limit != null
        ? `${ended} of ${pages(coverage.page_limit)}`
        : ended,
    ],
    ["Pages found", coverage.pages_found != null ? count(coverage.pages_found) : "Not recorded"],
    ["Pages visited", count(coverage.pages_visited)],
  ];
  if (coverage.ended !== "running") {
    const unvisited = labels.unvisitedPagesText(coverage.unvisited ?? null);
    if (unvisited !== null) facts.push(["Found but not visited", unvisited]);
  }
  facts.push(["Pages that could not be loaded", count(scan.error_count)]);
  facts.push([labels.CLICK_THROUGH_STATES_LABEL, count(scan.dom_state_count)]);
  facts.push([copy.NUMBERS.max_pages.label, coverage.page_limit != null ? count(coverage.page_limit) : "No limit"]);
  facts.push([
    copy.NUMBERS.max_depth.label,
    coverage.depth_limit != null ? count(coverage.depth_limit) : "Not recorded",
  ]);
  if (scan.failure_reason) facts.push(["Why it failed", String(scan.failure_reason)]);
  if (scan.scan_note) facts.push(["Note from Axcess", String(scan.scan_note)]);

  const rows = (request.rows ?? []).map((row) => ({
    name: String(row.name ?? ""),
    criterion: criterionText(row),
    // The interface names four impact ratings (IMPACT_LABEL). An issue type
    // with another value, or none, gets no impact words: an image issue type
    // carries a level such as "info" that the interface never shows as an
    // impact, and no label is made up for it here.
    impact: terms.IMPACT_LABEL[row.impact] ?? null,
    how_sure: labels.REVIEW_LANE_LABELS[row.review_lane] ?? String(row.review_lane ?? ""),
    where: (row.finding_types ?? []).map((kind) => labels.FINDING_TYPE_LABELS[kind] ?? kind).join(", "),
    occurrences: Number(row.occurrence_count ?? 0),
    pages: Number(row.page_count ?? 0),
  }));

  // Mirrors: ScanProgress.tsx, the progress card's status line and its
  // "Time left" line. The percent, the counts and the estimate are worded by
  // the interface's own code (lib/scanProgress.ts).
  let progress = null;
  if (scan.progress && typeof scan.progress === "object") {
    const share = form.scanProgress.checkedShare(scan.progress, coverage.page_limit);
    progress = {
      percent: share.percent,
      says:
        scan.progress.stage === "preparing_report"
          ? "All pages are checked. Preparing the report."
          : `${share.percent}% checked: ${form.scanProgress.checkedCountText(share)}. ${count(scan.progress.leased)} being checked now.`,
      time_left: form.scanProgress.formatScanEta(scan.progress.eta),
    };
  }

  // The count is by "How sure", the Issues table's own grouping, in its
  // order (REVIEW_LANES). Every issue type has one, so the lines add up to
  // the total. A count by impact could not: see ``impact`` above.
  const counted = new Map((request.by_how_sure ?? []).map((item) => [String(item.lane ?? ""), item]));
  const lanes = [
    ...labels.REVIEW_LANES.filter((lane) => counted.has(lane)),
    ...[...counted.keys()].filter((lane) => !labels.REVIEW_LANES.includes(lane)),
  ];

  return {
    ok: true,
    status: terms.scanStatusLabel(scan.status, Boolean(scan.can_continue)),
    how_it_ran: facts,
    progress,
    by_how_sure: lanes.map((lane) => ({
      how_sure: labels.REVIEW_LANE_LABELS[lane] ?? lane,
      issue_types: Number(counted.get(lane).issue_types ?? 0),
      occurrences: Number(counted.get(lane).occurrences ?? 0),
    })),
    rows,
    footnote: copy.SUMMARY.footnote,
  };
}

// Mirrors: IssueEvidence.tsx, LANES: the line under "What it is" in the
// issue guidance, for each "How sure" value. The guidance takes two of them
// from labels.ts (REVIEW_LANE_HELP) and writes these two itself.
const LANE_MEANING_IN_GUIDANCE = {
  expert_review:
    "Axcess is not sure this is a real problem. Do not report it until a person checks it and records the decision.",
  informational:
    "This check found no problem. Axcess keeps this record so you can see what it looked at. " +
    "It is for information only, and you cannot change it.",
};

// The words of the Issues page and the issue guidance, for the axcess-report
// skill: each row's criterion line ("WCAG 1.4.3 Contrast (Minimum), Level
// AA", and "also ..." for the other criteria its rule maps to), "How sure",
// impact and where it was found, each report's status, and the names of the
// "How sure" values, statuses, checks and coverage methods. The skill passes
// only rows that hold no text from a page (see ROW_FIELDS in
// axcess_report.py).
function reading(form, request) {
  const { labels, terms } = form;
  const number = (value) => Number(value ?? 0);
  const rows = (request.rows ?? []).map((row) => ({
    criterion: criterionText(row),
    also: labels.alsoWcagText(Array.isArray(row.also_wcag) ? row.also_wcag : [], true),
    impact: terms.IMPACT_LABEL[row.impact] ?? null,
    how_sure: labels.REVIEW_LANE_LABELS[row.review_lane] ?? String(row.review_lane ?? ""),
    where: (row.finding_types ?? []).map((kind) => labels.FINDING_TYPE_LABELS[kind] ?? kind).join(", "),
    where_found: labels.whereFoundText(number(row.occurrence_count), number(row.click_through_occurrence_count)),
  }));
  const lanes = {};
  for (const lane of labels.REVIEW_LANES) {
    lanes[lane] = {
      label: terms.REVIEW_TYPE_LABEL[lane] ?? lane,
      meaning: LANE_MEANING_IN_GUIDANCE[lane] ?? labels.REVIEW_LANE_HELP[lane] ?? "",
    };
  }
  return {
    ok: true,
    rows,
    // The Reports list's status for each report (scanStatusLabel).
    scan_statuses: (request.scans ?? []).map((item) =>
      terms.scanStatusLabel(item.status, Boolean(item.can_continue)),
    ),
    lanes,
    // In the order the interface lists them.
    statuses: Object.entries(terms.STATUS_LABEL).map(([status, label]) => ({ status, label })),
    checks: { ...terms.CHECK_LABEL },
    methods: { ...terms.CHECK_METHOD_LABEL },
    method_notes: { ...terms.CHECK_METHOD_BLURB },
  };
}

// Mirrors: LocalLoginScan.tsx, the sign-in card's words for each state.
function words(form, request) {
  if (request.kind === "fix_brief") {
    return {
      ok: true,
      limits: form.terms.FIX_BRIEF_REDACTION_LIMITS,
      scope: form.terms.FIX_BRIEF_SCOPE_NOTE,
    };
  }
  const card = form.copy.SIGN_IN;
  const minutes = Number.isFinite(request.keep_minutes) ? request.keep_minutes : 30;
  const state = String(request.state ?? "");
  const waiting = state === "opening_browser" || state === "awaiting_authentication";
  const base = {
    ok: true,
    state,
    // "You have a sign-in in progress for ..." is only true while one waits.
    site: waiting && request.site ? card.site(request.site) : null,
    buttons: { start: card.start, reopen: card.reopen, cancel: card.cancel },
  };
  if (state === "opening_browser") return { ...base, ...card.opening, notes: [] };
  if (state === "awaiting_authentication") {
    return request.window_open
      ? { ...base, ...card.open, notes: [card.keepOpen(minutes)] }
      : { ...base, ...card.closed, notes: [card.limit, card.keep(minutes)] };
  }
  if (state === "already_waiting") return { ...base, title: null, detail: card.alreadyWaiting, notes: [] };
  if (state === "cancelled") return { ...base, title: null, detail: card.ended.cancelled, notes: [] };
  if (state === "expired") return { ...base, title: null, detail: card.ended.expired(minutes), notes: [] };
  if (state === "failed") return { ...base, title: null, detail: card.ended.failed, notes: [] };
  if (state === "gone") return { ...base, title: null, detail: card.ended.gone, notes: [] };
  throw new BadInput(`"${state}" is not a sign-in state this skill knows.`);
}

function parseArgs(argv) {
  const args = { frontend: null, command: null, pathway: null };
  for (let index = 0; index < argv.length; index += 1) {
    const item = argv[index];
    if (item === "--frontend") args.frontend = argv[(index += 1)];
    else if (item === "--pathway") args.pathway = argv[(index += 1)];
    else if (!args.command) args.command = item;
    else throw new BadInput(`Unexpected argument: ${item}`);
  }
  if (!args.frontend) throw new BadInput("Pass --frontend with the path to the web interface code.");
  if (!["describe", "build", "words", "report", "reading"].includes(args.command ?? "")) {
    throw new BadInput("The command must be describe, build, words, report or reading.");
  }
  return args;
}

function readRequest() {
  const text = fs.readFileSync(0, "utf8").trim();
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    throw new BadInput("The request on standard input is not valid JSON.");
  }
}

function finish(code, payload) {
  process.stdout.write(`${JSON.stringify(payload, null, 2)}\n`);
  process.exitCode = code;
}

async function main() {
  try {
    const args = parseArgs(process.argv.slice(2));
    const form = await loadForm(path.resolve(args.frontend));
    if (args.command === "describe") {
      const request = process.stdin.isTTY ? {} : readRequest();
      finish(EXIT.done, describe(form, { ...request, pathway: args.pathway ?? request.pathway }));
      return;
    }
    const request = readRequest();
    if (args.command === "words") {
      finish(EXIT.done, words(form, request));
      return;
    }
    if (args.command === "report") {
      finish(EXIT.done, report(form, request));
      return;
    }
    if (args.command === "reading") {
      finish(EXIT.done, reading(form, request));
      return;
    }
    const result = build(form, { ...request, pathway: args.pathway ?? request.pathway });
    finish(result.ok ? EXIT.done : EXIT.badInput, result);
  } catch (error) {
    if (error instanceof Unavailable) {
      finish(EXIT.unavailable, { ok: false, error: "form_code_unavailable", message: error.message });
    } else if (error instanceof BadInput) {
      finish(EXIT.badInput, { ok: false, error: "bad_input", message: error.message });
    } else {
      finish(EXIT.unavailable, {
        ok: false,
        error: "form_code_failed",
        message: `The form's settings code stopped with an error: ${String(error?.message ?? error)}`,
      });
    }
  }
}

await main();
