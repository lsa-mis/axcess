import type { ReactNode } from "react";
import { GROUPS, SWITCHES } from "./copy";
import type { GroupProps } from "./groupProps";
import { isFixed, switchOn, switchPatch } from "./scanPolicy";
import SettingsGroup, { SwitchList } from "./SettingsGroup";
import SwitchRow from "./SwitchRow";

function formatBytes(value: number | null): string {
  if (!value || value < 1) return "size unknown";
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GB`;
  return `${Math.round(value / 1024 ** 2)} MB`;
}

/**
 * The reviews that run on models already installed on this computer.
 *
 * Each switch says why it is unavailable instead of going quietly grey:
 * "not installed" and "turn on OCR first" are the two reasons, and both
 * are things the reviewer can act on.
 * AI off blocks only model reviews, not the browser motion check. Its hint
 * explains that distinction rather than disabling useful regular coverage
 * (repo plain-language rules; WCAG 2.2 SC 3.3.2 Labels or Instructions,
 * Level A).
 *
 * `imageAck` is the consent a sign-in scan needs to save images, right under
 * the switch that brings it. It was after the last group of the form, so
 * someone who turned the switch on heard the next switch, and met the required
 * box two groups later, or only when the scan did not start (heard with Orca,
 * 2026-12-08; moved at the developer's request). SC 2.4.3 Focus Order (Level
 * A); W3C COGA, "Making Content Usable" (paraphrased): group related content.
 */
export default function LocalAiGroup({
  settings,
  update,
  policy,
  capabilities,
  imageAck,
}: GroupProps & { imageAck?: ReactNode }) {
  const local = capabilities.local;
  const ocrOff = local?.ocr.available === false;
  const visionOff = local?.vision.available === false;
  const semanticOff = local?.semantic.available === false;
  const ocrOn = switchOn(settings, "ocr");

  return (
    <SettingsGroup id="local-ai" description={GROUPS.localAi.description}>
      <SwitchList>
        <SwitchRow
          checked={ocrOn}
          onChange={(on) => update(switchPatch(settings, "ocr", on))}
          disabled={ocrOff}
          label={SWITCHES.ocr.label}
          hint={
            ocrOff
              ? "Reading text inside images (Tesseract OCR) is not available on this computer."
              : // As many as the scan's Workers (2026-11-30): every check
                // but the local AI ones follows that one setting.
                `${SWITCHES.ocr.hint} Reads up to ${settings.workers} images at a time, one per worker.`
          }
        />
        {imageAck && <div className="px-2 py-2">{imageAck}</div>}
        <SwitchRow
          checked={switchOn(settings, "vision")}
          onChange={(on) => update(switchPatch(settings, "vision", on))}
          disabled={!ocrOn || visionOff}
          label={SWITCHES.vision.label}
          hint={
            !ocrOn
              ? "Turn on “Read text inside images” first. The vision model only looks at images where text was found."
              : local?.vision.available
                ? `${SWITCHES.vision.hint} ${local.vision.model} is installed (${formatBytes(local.vision.installed_size_bytes)}).`
                : (local?.vision.reason ?? "Checking whether the vision model is ready on this computer…")
          }
        />
        {!isFixed(policy, "skip_semantic") && (
          <SwitchRow
            checked={switchOn(settings, "semantic")}
            onChange={(on) => update(switchPatch(settings, "semantic", on))}
            disabled={semanticOff}
            label={SWITCHES.semantic.label}
            hint={
              local?.semantic.available
                ? `${SWITCHES.semantic.hint} It makes up to ${local.semantic.checks_per_page} checks per page.`
                : (local?.semantic.reason ?? "Checking whether the AI language models are ready on this computer…")
            }
          />
        )}
        {!isFixed(policy, "skip_visual") && (
          <SwitchRow
            checked={switchOn(settings, "motion")}
            onChange={(on) => update(switchPatch(settings, "motion", on))}
            label={SWITCHES.motion.label}
            hint={
              local?.ai_enabled === false
                ? `${SWITCHES.motion.hint} AI is off; only the regular browser checks run.`
                : local?.vision.available
                ? `${SWITCHES.motion.hint} Adds one vision model review per page.`
                : `${SWITCHES.motion.hint} The vision model review starts once the model is installed on this computer.`
            }
          />
        )}
      </SwitchList>
    </SettingsGroup>
  );
}
