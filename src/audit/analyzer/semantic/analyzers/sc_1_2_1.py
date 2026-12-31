"""SC 1.2.1, Audio-only (Prerecorded): transcript presence analyzer.

Scoped to ``<audio>`` elements, the unambiguous "audio-only prerecorded"
case that requires a text transcript. ``<video>`` is intentionally left to a
human (a video with sound falls under 1.2.2/1.2.3/1.2.5, and the DOM can't
tell us whether a video is silent). The analyzer judges whether a transcript
or text alternative is reachable from the page; it can't read the audio, so
it reasons over nearby links + surrounding text.

Same shape as the other semantic analyzers: extract, one bounded prompt,
parse JSON to SemanticFinding rows, fail graceful.
"""

from __future__ import annotations

from typing import Any

from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.semantic.base import (
    AnalysisContext,
    PromptedAnalyzer,
    SemanticFinding,
    hash_target,
    normalize_confidence,
    str_or_default,
)
from audit.analyzer.semantic.budget import violations_schema
from audit.analyzer.semantic.extractor import MediaRecord, extract_media
from audit.logging import get_logger
from audit.protected.redaction import redact_page_link

log = get_logger(__name__)

PROMPT_NAME = "sc_1_2_1_audio_transcript.txt"

MAX_MEDIA_PER_CALL = 40

# How much of an audio's address the model is given. It is cut after its secrets are
# hidden, because only the "@" behind a password tells that it is one.
_SRC_LIMIT = 200

_HELP_URL = "https://www.w3.org/WAI/WCAG22/Understanding/audio-only-and-video-only-prerecorded.html"


class AudioTranscriptAnalyzer(PromptedAnalyzer):
    """LLM-driven SC 1.2.1 analyzer (prerecorded audio transcript presence)."""

    criterion_sc = "1.2.1"
    prompt_name = PROMPT_NAME

    async def analyze(self, ctx: AnalysisContext) -> list[SemanticFinding]:
        # Only audio elements, see module docstring for why video is excluded.
        audio = [m for m in extract_media(ctx.body) if m.kind == "audio"]
        if not audio:
            return []

        chunk = audio[:MAX_MEDIA_PER_CALL]
        if len(audio) > MAX_MEDIA_PER_CALL:
            log.info(
                "sc_1_2_1.audio_truncated",
                page_url=ctx.page_url,
                total=len(audio),
                kept=MAX_MEDIA_PER_CALL,
            )

        prompt = self._render_prompt(chunk)
        try:
            # The fixed answer shape (budget.violations_schema, 2026-11-19).
            raw = await self._provider.generate_json(
                prompt, model=self._model, json_schema=violations_schema(len(chunk))
            )
        except OllamaError as exc:
            ctx.unanswered.add(self.criterion_sc)
            log.warning("sc_1_2_1.llm_failed", page_url=ctx.page_url, error=str(exc))
            return []

        return list(self._parse_response(raw, chunk))

    def _render_prompt(self, media: list[MediaRecord]) -> str:
        return self._prompt_template.format(elements=_format_media(media))

    def _parse_response(
        self,
        raw: dict[str, Any] | list[Any],
        media: list[MediaRecord],
    ) -> list[SemanticFinding]:
        if not isinstance(raw, dict):
            log.warning("sc_1_2_1.bad_response_shape", got=type(raw).__name__)
            return []
        violations = raw.get("violations")
        if not isinstance(violations, list):
            log.warning("sc_1_2_1.missing_violations_array", payload_keys=list(raw.keys()))
            return []

        out: list[SemanticFinding] = []
        seen: set[int] = set()
        for entry in violations:
            if not isinstance(entry, dict):
                continue
            try:
                idx = int(entry.get("index"))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                log.warning("sc_1_2_1.bad_index", entry=entry)
                continue
            if idx < 0 or idx >= len(media):
                log.warning("sc_1_2_1.index_out_of_range", index=idx, count=len(media))
                continue
            if idx in seen:
                continue
            seen.add(idx)

            m = media[idx]
            reason = str_or_default(entry.get("reason"), "")
            recommendation = str_or_default(entry.get("recommendation"), "")
            confidence = normalize_confidence(entry.get("confidence"))

            failure_summary = reason
            if recommendation:
                failure_summary = f"{reason} Suggested fix: {recommendation}"

            impact = {"high": "serious", "medium": "moderate", "low": "minor"}.get(
                confidence, "moderate"
            )
            out.append(
                SemanticFinding(
                    criterion_sc=self.criterion_sc,
                    wcag_level="A",
                    impact=impact,
                    help=reason or "Audio has no reachable text transcript.",
                    target_selector=m.selector,
                    failure_summary=failure_summary,
                    html_snippet=m.snippet,
                    target_hash=hash_target(
                        criterion_sc=self.criterion_sc,
                        selector=m.selector,
                        snippet=m.snippet,
                    ),
                    help_url=_HELP_URL,
                    wcag_scs="1.2.1",
                )
            )
        return out


def _format_media(media: list[MediaRecord]) -> str:
    """Render the AUDIO section of the prompt as a readable numbered list."""
    lines: list[str] = []
    for i, m in enumerate(media):
        lines.append(f"---- AUDIO {i} ----")
        lines.append(f"  src: {redact_page_link(m.src)[:_SRC_LIMIT]!r}")
        lines.append(f"  track_kinds: {list(m.track_kinds)}")
        if m.nearby_links:
            lines.append(f"  nearby_links: {list(m.nearby_links)}")
        else:
            lines.append("  nearby_links: (none)")
        if m.nearby_text:
            lines.append(f"  nearby_text: {m.nearby_text!r}")
    return "\n".join(lines)


__all__ = ["MAX_MEDIA_PER_CALL", "PROMPT_NAME", "AudioTranscriptAnalyzer"]
