import CheckControls from "./CheckControls";
import { checksIn } from "./checkSettings";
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
 * AI off blocks only model reviews, not the browser motion check, so that
 * switch stays usable. What its one model review needs and costs is in the
 * check's own words (`vision_model` in analyzer/visual/check.json).
 */
export default function LocalAiGroup(props: GroupProps) {
  const { settings, update, policy, capabilities } = props;
  const local = capabilities.local;
  const ocrOff = local?.ocr.available === false;
  const visionOff = local?.vision.available === false;
  const semanticOff = local?.semantic.available === false;
  const ocrOn = switchOn(settings, "ocr");

  return (
    <SettingsGroup variant="plain" id="local-ai" legend={GROUPS.localAi.legend} description={GROUPS.localAi.description}>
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
        {checksIn("local_ai").map((key) => (
          <CheckControls key={key} check={key} {...props} />
        ))}
      </SwitchList>
    </SettingsGroup>
  );
}
